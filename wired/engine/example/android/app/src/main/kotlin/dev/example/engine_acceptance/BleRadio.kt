package dev.example.engine_acceptance

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattConnectionSettings
import android.bluetooth.BluetoothGattServer
import android.bluetooth.BluetoothGattServerCallback
import android.bluetooth.BluetoothGattService
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.bluetooth.le.BluetoothLeAdvertiser
import android.bluetooth.le.BluetoothLeScanner
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.ParcelUuid
import android.os.SystemClock
import java.util.UUID

/**
 * One foreground session per worker. BLE binder calls can block, particularly while
 * registering scanners and opening servers. Do not run them on Flutter's UI thread.
 * InteropBridge checks permissions before construction. Revocation ends the session.
 */
@SuppressLint("MissingPermission")
internal class BleRadio(
    private val context: Context,
    private val token: String,
    private val capabilities: Int,
    private val receive: (InteropWire.Signal, (Boolean) -> Unit) -> Unit,
    private val emit: (String, Map<String, Any>) -> Unit
) {
    private val thread = HandlerThread("interop-ble").apply { start() }
    private val worker = Handler(thread.looper)
    private val peers = PeerTable<BluetoothDevice>(token, capabilities)
    private val startedAt = SystemClock.elapsedRealtimeNanos()
    private var scanner: BluetoothLeScanner? = null
    private var advertiser: BluetoothLeAdvertiser? = null
    private var server: BluetoothGattServer? = null
    private var listening = false
    private var active = false
    @Volatile private var ended = false
    private val awaiting = mutableSetOf<Receipt>()
    private var pending: Write? = null
    private var sequence = 0
    private val startupLimit = Runnable { if (!active) finish("failed") }

    private fun dispatch(action: () -> Unit) {
        if (ended) return
        worker.post {
            if (!ended) try {
                action()
            } catch (_: SecurityException) {
                finish("denied")
            } catch (_: RuntimeException) {
                finish("failed")
            }
        }
    }

    private val power = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == BluetoothAdapter.ACTION_STATE_CHANGED &&
                intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, -1) != BluetoothAdapter.STATE_ON) {
                dispatch { finish("bluetoothOff") }
            }
        }
    }

    fun open() = dispatch {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return@dispatch finish("unsupported")
        val manager = context.getSystemService(BluetoothManager::class.java)
            ?: return@dispatch finish("unsupported")
        val adapter = manager.adapter ?: return@dispatch finish("unsupported")
        // Bluetooth broadcasts may originate in a privileged, non-system UID.
        val filter = IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.registerReceiver(power, filter, null, worker, Context.RECEIVER_EXPORTED)
        } else {
            context.registerReceiver(power, filter, null, worker)
        }
        listening = true
        if (!adapter.isEnabled) return@dispatch finish("bluetoothOff")
        scanner = adapter.bluetoothLeScanner ?: return@dispatch finish("unsupported")
        advertiser = adapter.bluetoothLeAdvertiser ?: return@dispatch finish("unsupported")
        worker.postDelayed(startupLimit, 15000)
        server = manager.openGattServer(context, endpoint) ?: return@dispatch finish("failed")
        val service = BluetoothGattService(serviceId.uuid, BluetoothGattService.SERVICE_TYPE_PRIMARY)
        service.addCharacteristic(BluetoothGattCharacteristic(
            writeId, BluetoothGattCharacteristic.PROPERTY_WRITE, BluetoothGattCharacteristic.PERMISSION_WRITE
        ))
        if (server?.addService(service) != true) finish("failed")
    }

    private val endpoint = object : BluetoothGattServerCallback() {
        override fun onServiceAdded(status: Int, service: BluetoothGattService) = dispatch {
            if (status != BluetoothGatt.GATT_SUCCESS || service.uuid != serviceId.uuid) {
                return@dispatch finish("failed")
            }
            val data = AdvertiseData.Builder()
                .addServiceData(serviceId, InteropWire.advertise(token, capabilities))
                .setIncludeDeviceName(false).setIncludeTxPowerLevel(false).build()
            val settings = AdvertiseSettings.Builder()
                .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_BALANCED)
                .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_LOW)
                .setConnectable(true).build()
            advertiser?.startAdvertising(settings, data, beacon)
        }

        override fun onCharacteristicWriteRequest(
            device: BluetoothDevice, requestId: Int, characteristic: BluetoothGattCharacteristic,
            preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray
        ) = dispatch {
            if (!responseNeeded) return@dispatch
            val signal = if (active && awaiting.size < 8 && !preparedWrite &&
                offset == 0 && characteristic.uuid == writeId)
                peers.receive(value, SystemClock.elapsedRealtime()) else null
            if (signal == null) {
                server?.sendResponse(device, requestId, BluetoothGatt.GATT_WRITE_NOT_PERMITTED, 0, null)
                return@dispatch
            }
            // Local discovery can lag behind the sender. Confirm only after Dart
            // accepts this peer into its live channel, never as proof of user consent.
            val receipt = Receipt(device, requestId)
            awaiting.add(receipt)
            worker.postDelayed(receipt, 2500)
            receive(signal) { accepted -> dispatch { receipt.complete(accepted) } }
        }

        override fun onExecuteWrite(device: BluetoothDevice, requestId: Int, execute: Boolean) = dispatch {
            server?.sendResponse(device, requestId, BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED, 0, null)
        }
    }

    private inner class Receipt(
        private val device: BluetoothDevice, private val requestId: Int
    ) : Runnable {
        override fun run() = complete(false)
        fun complete(accepted: Boolean) {
            if (!awaiting.remove(this)) return
            worker.removeCallbacks(this)
            val status = if (accepted) BluetoothGatt.GATT_SUCCESS else BluetoothGatt.GATT_WRITE_NOT_PERMITTED
            runCatching { server?.sendResponse(device, requestId, status, 0, null) }
        }
    }

    private val beacon = object : AdvertiseCallback() {
        override fun onStartSuccess(settingsInEffect: AdvertiseSettings) = dispatch {
            val filter = ScanFilter.Builder().setServiceData(serviceId, byteArrayOf()).build()
            val settings = ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_BALANCED).build()
            scanner?.startScan(listOf(filter), settings, scan)
            worker.removeCallbacks(startupLimit)
            active = true
            worker.postDelayed({ finish("stopped") }, 600000)
            emit("active", emptyMap())
        }

        override fun onStartFailure(errorCode: Int) = dispatch {
            finish(if (errorCode == ADVERTISE_FAILED_FEATURE_UNSUPPORTED) "unsupported" else "failed")
        }
    }

    private val scan = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) = dispatch {
            if (!active || !result.isConnectable || result.timestampNanos < startedAt) return@dispatch
            val data = result.scanRecord?.getServiceData(serviceId) ?: return@dispatch
            val now = SystemClock.elapsedRealtime()
            val at = result.timestampNanos / 1_000_000L
            if (now - at !in 0L..3000L) return@dispatch
            val seen = peers.observe(data, result.device, at) ?: return@dispatch
            emit("seen", mapOf("peer" to seen.peer, "capabilities" to seen.capabilities))
        }

        override fun onScanFailed(errorCode: Int) = dispatch {
            finish(if (errorCode == SCAN_FAILED_FEATURE_UNSUPPORTED) "unsupported" else "failed")
        }
    }

    fun send(peer: String, capability: Int, opcode: Int, reply: (Boolean) -> Unit) {
        val queued = worker.post {
            val device = peers.lookup(peer, capability, SystemClock.elapsedRealtime())
            if (!active || device == null || pending != null || sequence >= 65535) {
                reply(false)
                return@post
            }
            val write = Write(InteropWire.write(token, peer, capability, opcode, ++sequence), reply)
            pending = write
            try {
                write.connect(device)
            } catch (_: SecurityException) {
                finish("denied")
            } catch (_: RuntimeException) {
                write.complete(false)
            }
        }
        if (!queued) reply(false)
    }

    /** Exactly one acknowledged write per short-lived connection, no retries/autoconnect. */
    private inner class Write(private val bytes: ByteArray, private val reply: (Boolean) -> Unit) :
        BluetoothGattCallback() {
        private var connection: BluetoothGatt? = null
        private val limit = Runnable { complete(false) }

        @Suppress("DEPRECATION")
        fun connect(device: BluetoothDevice) {
            worker.postDelayed(limit, 10000)
            connection = if (Build.VERSION.SDK_INT >= 37) {
                val settings = BluetoothGattConnectionSettings.Builder()
                    .setTransport(BluetoothDevice.TRANSPORT_LE).setAutoConnectEnabled(false).build()
                device.connectGatt(settings, { worker.post(it) }, this)
            } else {
                device.connectGatt(context, false, this, BluetoothDevice.TRANSPORT_LE)
            }
            if (connection == null) complete(false)
        }

        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) = dispatch {
            if (pending !== this) return@dispatch
            if (status != BluetoothGatt.GATT_SUCCESS || newState == BluetoothProfile.STATE_DISCONNECTED) {
                complete(false)
            } else if (newState == BluetoothProfile.STATE_CONNECTED && !gatt.discoverServices()) {
                complete(false)
            }
        }

        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) = dispatch {
            if (pending !== this) return@dispatch
            val characteristic = gatt.getService(serviceId.uuid)?.getCharacteristic(writeId)
            if (status != BluetoothGatt.GATT_SUCCESS || characteristic == null ||
                !writeSignal(gatt, characteristic)) complete(false)
        }

        @Suppress("DEPRECATION")
        private fun writeSignal(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic): Boolean {
            val type = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                return gatt.writeCharacteristic(characteristic, bytes, type) == BluetoothStatusCodes.SUCCESS
            }
            // API 31–32 read the value from the characteristic. This connection
            // owns a single write and never modifies the buffer after dispatch.
            characteristic.writeType = type
            return characteristic.setValue(bytes) && gatt.writeCharacteristic(characteristic)
        }

        override fun onCharacteristicWrite(
            gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int
        ) = dispatch {
            complete(status == BluetoothGatt.GATT_SUCCESS && characteristic.uuid == writeId)
        }

        fun complete(success: Boolean) {
            if (pending !== this) return
            pending = null
            worker.removeCallbacks(limit)
            runCatching { connection?.disconnect() }
            runCatching { connection?.close() }
            connection = null
            reply(success)
        }
    }

    fun close() { worker.post { finish("stopped") } }

    private fun finish(reason: String) {
        if (ended) return
        ended = true
        active = false
        pending?.complete(false)
        awaiting.toList().forEach { it.complete(false) }
        peers.clear()
        runCatching { scanner?.stopScan(scan) }
        runCatching { advertiser?.stopAdvertising(beacon) }
        runCatching { server?.close() }
        if (listening) runCatching { context.unregisterReceiver(power) }
        emit("ended", mapOf("reason" to reason))
        thread.quitSafely()
    }

    companion object {
        private val serviceId = ParcelUuid.fromString("d6f8cf9b-ed59-4c5b-86fa-e83b12906d01")
        private val writeId = UUID.fromString("d6f8cf9b-ed59-4c5b-86fa-e83b12906d02")
    }
}
