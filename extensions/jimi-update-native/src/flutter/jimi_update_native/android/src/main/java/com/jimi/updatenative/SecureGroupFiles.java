package com.jimi.updatenative;

import android.app.Activity;
import android.content.*;
import android.database.Cursor;
import android.graphics.*;
import android.net.Uri;
import android.os.*;
import android.provider.OpenableColumns;
import android.util.Base64;
import android.view.*;
import android.widget.*;
import org.json.JSONObject;
import javax.crypto.Cipher;
import javax.crypto.spec.*;
import java.io.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;

/** The relay receives only authenticated ciphertext chunks. Metadata and key travel inside MLS. */
final class SecureGroupFiles {
    static final int CHUNK = 124 * 1024, LIMIT = CHUNK * 256;
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final AtomicBoolean transferring = new AtomicBoolean();
    private static Selection pending;
    private static byte[] random(int n) { byte[] bytes = new byte[n]; RANDOM.nextBytes(bytes); return bytes; }
    private static String hexId() { return UUID.randomUUID().toString().replace("-", ""); }
    private static String encode(byte[] bytes) { return Base64.encodeToString(bytes, Base64.NO_WRAP); }
    private static byte[] decode(String value) { return Base64.decode(value, Base64.DEFAULT); }

    private static final class Selection {
        final String ticket = hexId(), scope, group, blob = hexId();
        final byte[] key = random(32);
        List<byte[]> chunks;
        boolean staging;
        String name, mime;
        int size;
        Selection(String scope, String group) { this.scope = scope; this.group = group; }
        void wipe() { Arrays.fill(key, (byte)0); chunks = null; }
    }
    static synchronized boolean accepts(String ticket) { return pending != null && pending.ticket.equals(ticket); }
    static synchronized void cancel(String ticket) { if (accepts(ticket)) { pending.wipe(); pending = null; } }
    static synchronized void forget(String scope) { if (pending != null && pending.scope.equals(scope)) cancel(pending.ticket); }
    static synchronized void purge(Context context,String scope,String group) {
        if (pending != null && pending.scope.equals(scope) && pending.group.equals(group)) cancel(pending.ticket);
    }

    private static void notice(Activity host, String text) {
        Toast.makeText(host, text, Toast.LENGTH_SHORT).show();
    }
    static synchronized void attach(Activity host, String group, SecureGroupWire wire, Consumer<JSONObject> send) {
        if (!wire.valid() || transferring.get()) return;
        if (pending == null || !pending.scope.equals(wire.archiveScope()) || !pending.group.equals(group) || pending.chunks == null) {
            if (pending != null) cancel(pending.ticket);
            Selection selection = pending = new Selection(wire.archiveScope(), group);
            MAIN.postDelayed(() -> cancel(selection.ticket), 300_000);
            try {
                host.startActivity(new Intent(host, SecureGroupFilePicker.class).putExtra("ticket", selection.ticket));
            } catch (RuntimeException unavailable) { cancel(selection.ticket); notice(host, "无法打开文件选择器"); }
            return;
        }
        Selection s = pending;
        List<byte[]> chunks = s.chunks;
        transferring.set(true);
        new Thread(() -> {
            try {
                for (int i = 0; i < chunks.size(); i++) {
                    if (!accepts(s.ticket) || !wire.valid()) throw new IOException();
                    wire.request("put-chunk", new JSONObject().put("group", group).put("blob", s.blob)
                            .put("part", i).put("parts", chunks.size()).put("cipher", encode(chunks.get(i))));
                }
                synchronized (SecureGroupFiles.class) {
                    if (!accepts(s.ticket)) throw new IOException();
                    JSONObject manifest = new JSONObject().put("blob", s.blob).put("key", encode(s.key))
                            .put("bytes", s.size).put("parts", chunks.size()).put("name", s.name).put("mime", s.mime);
                    MAIN.post(() -> {
                        if (wire.valid() && !host.isFinishing() && accepts(s.ticket)) {
                            send.accept(manifest); cancel(s.ticket);
                        }
                    });
                }
            } catch (Exception error) { MAIN.post(() -> { if (wire.valid()) notice(host,"附件发送中断，请重试"); }); }
            finally { MAIN.post(() -> transferring.set(false)); }
        }, "vault-file-upload").start();
    }
    static boolean stage(Context app, String ticket, Uri uri) {
        final Selection s;
        synchronized (SecureGroupFiles.class) {
            if (!accepts(ticket) || pending.staging) return false;
            s = pending;
            s.staging = true;
        }
        byte[] key = s.key.clone();
        try {
            if (!"content".equals(uri.getScheme())) throw new IOException();
            String name = "附件", mime = app.getContentResolver().getType(uri);
            long size = -1;
            try (Cursor c = app.getContentResolver().query(uri,
                    new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE},null,null,null)) {
                if (c != null && c.moveToFirst()) {
                    if (!c.isNull(0)) name = c.getString(0);
                    if (!c.isNull(1)) size = c.getLong(1);
                }
            }
            if (size < 0) try (InputStream in = app.getContentResolver().openInputStream(uri)) {
                if (in == null) throw new IOException();
                byte[] scratch = new byte[8192]; int read; size = 0;
                try { while ((read = in.read(scratch)) != -1) if ((size += read) > LIMIT || !accepts(ticket)) throw new IOException(); }
                finally { Arrays.fill(scratch,(byte)0); }
            }
            if (size < 0 || size > LIMIT) throw new IOException();
            int parts = Math.max(1, (int)((size + CHUNK - 1)/CHUNK));
            List<byte[]> chunks = new ArrayList<>();
            try (InputStream raw = app.getContentResolver().openInputStream(uri)) {
                if (raw == null) throw new IOException();
                DataInputStream in = new DataInputStream(raw);
                for (int i = 0; i < parts; i++) {
                    if (!accepts(ticket)) throw new IOException();
                    byte[] plain = new byte[(int)Math.min(CHUNK, size - (long)i*CHUNK)];
                    try {
                        in.readFully(plain);
                        chunks.add(crypt(Cipher.ENCRYPT_MODE,key,s.group,s.blob,i,parts,plain));
                    } finally { Arrays.fill(plain,(byte)0); }
                }
                if (in.read() != -1) throw new IOException();
            }
            synchronized (SecureGroupFiles.class) {
                if (!accepts(ticket) || s.chunks != null) return false;
                s.name = name.substring(0, Math.min(200, name.length()));
                s.mime = mime == null ? "application/octet-stream" : mime;
                s.size = (int)size; s.chunks = chunks;
            }
            return true;
        } catch (Exception invalid) { cancel(ticket); return false; }
        finally { Arrays.fill(key,(byte)0); }
    }
    static byte[] crypt(int mode, byte[] key, String group, String blob, int part, int parts, byte[] data) throws Exception {
        // A fresh random 256-bit key per blob. Never encrypt a new revision under the same key.
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(mode, new SecretKeySpec(key,"AES"), new GCMParameterSpec(128, ByteBuffer.allocate(12).putLong(0).putInt(part).array()));
        cipher.updateAAD(("JIMI secure file v1|" + group + "|" + blob + "|" + part + "|" + parts).getBytes(StandardCharsets.UTF_8));
        return cipher.doFinal(data);
    }

    static void preview(Activity host, String group, SecureGroupWire wire, JSONObject manifest,
                        BooleanSupplier samePage) {
        if (!samePage.getAsBoolean() || !wire.valid() || !transferring.compareAndSet(false, true)) return;
        new Thread(() -> {
            byte[] payload = null, key = null;
            try {
                String blob = manifest.getString("blob");
                int size = manifest.getInt("bytes"), parts = manifest.getInt("parts");
                key = decode(manifest.getString("key"));
                if (!blob.matches("[0-9a-f]{32}") || key.length != 32 || size < 0 || size > LIMIT ||
                        parts != Math.max(1,(size + CHUNK - 1)/CHUNK)) throw new IOException();
                payload = new byte[size];
                for (int i=0; i<parts; i++) {
                    if (!samePage.getAsBoolean() || !wire.valid()) throw new IOException();
                    JSONObject chunk = wire.request("get-chunk",new JSONObject().put("group",group).put("blob",blob).put("part",i));
                    if (chunk.getInt("part") != i || chunk.getInt("parts") != parts) throw new IOException();
                    byte[] plain = crypt(Cipher.DECRYPT_MODE,key,group,blob,i,parts,decode(chunk.getString("cipher")));
                    try {
                        if (plain.length != Math.min(CHUNK,size-i*CHUNK)) throw new IOException();
                        System.arraycopy(plain,0,payload,i*CHUNK,plain.length);
                    } finally { Arrays.fill(plain,(byte)0); }
                }
                byte[] owned = payload; payload = null;
                MAIN.post(() -> SecureGroupPreview.show(host, manifest, owned,
                        () -> samePage.getAsBoolean() && wire.valid()));
            } catch (Exception error) {
                MAIN.post(() -> { if (samePage.getAsBoolean() && wire.valid()) notice(host,"无法验证或读取附件"); });
            }
            finally {
                if (key != null) Arrays.fill(key,(byte)0);
                if (payload != null) Arrays.fill(payload,(byte)0);
                transferring.set(false);
            }
        },"vault-file-preview").start();
    }
}
