package dev.example.engine_acceptance

import dev.wired.vault.VaultBridge

import android.content.ActivityNotFoundException
import android.content.Intent
import android.os.Build
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.embedding.engine.FlutterShellArgs
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.StandardMethodCodec

class MainActivity : FlutterActivity() {
    private var usageChannel: MethodChannel? = null
    private var vault: VaultBridge? = null
    private var interop: InteropBridge? = null
    private var gpu: WiredGpu? = null

    override fun getFlutterShellArgs(): FlutterShellArgs {
        val args = super.getFlutterShellArgs()
        // Acceptance host only: the x86_64 AVD graphics stack can crash under
        // Impeller. Keep Flutter's device default and explicit launch choices elsewhere.
        val x86Avd = Build.SUPPORTED_ABIS.firstOrNull() == "x86_64" &&
            (Build.HARDWARE == "ranchu" || Build.HARDWARE == "goldfish")
        if (x86Avd && !intent.hasExtra(FlutterShellArgs.ARG_KEY_TOGGLE_IMPELLER)) {
            args.add(FlutterShellArgs.ARG_DISABLE_IMPELLER)
        }
        return args
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val reader = LocalUsageReader(applicationContext)
        val messenger = flutterEngine.dartExecutor.binaryMessenger
        gpu = WiredGpu(messenger, flutterEngine.renderer)
        interop = InteropBridge(this, messenger)
        vault = VaultBridge(this, messenger)
        usageChannel = MethodChannel(
            messenger, "dev.example.engine_acceptance/usage",
            StandardMethodCodec.INSTANCE, messenger.makeBackgroundTaskQueue()
        ).also { channel ->
            channel.setMethodCallHandler { call, result ->
                when (call.method) {
                    "hasUsageAccess" -> result.success(reader.hasAccess())
                    "queryRecentUsage" -> result.success(reader.query())
                    "openUsageSettings" -> runOnUiThread {
                        val opened = if (isFinishing || isDestroyed) false else try {
                            startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS))
                            true
                        } catch (_: ActivityNotFoundException) {
                            false
                        } catch (_: SecurityException) {
                            false
                        }
                        result.success(opened)
                    }
                    else -> result.notImplemented()
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        vault?.onResume()
        gpu?.onResume()
    }

    override fun onPause() {
        gpu?.onPause()
        vault?.onPause()
        super.onPause()
    }

    override fun onStart() {
        super.onStart()
        interop?.onStart()
    }

    override fun onStop() {
        interop?.onStop()
        super.onStop()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int, permissions: Array<out String>, grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        interop?.onPermissionResult(requestCode)
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        gpu?.close()
        gpu = null
        vault?.close()
        vault = null
        interop?.dispose()
        interop = null
        usageChannel?.setMethodCallHandler(null)
        usageChannel = null
        super.cleanUpFlutterEngine(flutterEngine)
    }
}
