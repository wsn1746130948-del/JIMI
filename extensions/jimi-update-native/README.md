# JIMI native update service

Local Flet 0.86.5 / Flutter 3.44.8 extension. Python uses `UpdateNative(ft.Service)`
with `installed_package()`, `install_apk(path, expected_sha256)` and
`install_status()`. The client service is registered as `JimiUpdateNative`.

## Android assistant audio

`assistant_audio(path, action)` plays an existing audio file in the app's
private chat media directory. It forwards only the clip path and one of
`open`, `pause`, `play`, `state` or `stop` to Android. The assistant and
chat voice messages use independent players. Speech recognition continues
to use `voice_prepare_model` and `voice_transcribe`.

Android builds omit the old Qwen3-TTS weights and synthesizer. At startup
`LegacySpeechFiles` uses the cache worker to remove the previous model,
`weights.partial` and `extract.lock` from `no_backup/qwen3-tts`. It skips
symlinks and unrelated files. A later startup retries inaccessible files.

## Read-only Android cache inspection

`cache_storage_info()` inspects only `Context.getCacheDir()` and
`getExternalCacheDirs()` on a separate worker queue. The successful result is
`{available: true, cache_roots: [...], total_bytes: int, failed_files: int}`.
The result has 1–32 canonical absolute directory paths, deduplicated; traversal below
them rejects symbolic links and overlapping roots are not counted twice.
Only directory entries and file lengths are read. No file contents are opened
and no files are deleted. Application data/files and `codeCacheDir` are not
queried. `total_bytes` is a changing size snapshot, not reclaimed space.
Scanning is bounded to 100000 metadata entries or five seconds; a partial
snapshot increments `failed_files` instead of claiming a complete result.
Python and Dart validate the result and degrade gracefully when an older APK
does not support the method. `CacheStorageInfoTest.java` uses synthetic roots.

## Selectable Android launcher icons

The same bridge exposes `launcher_icon_state()` and
`set_launcher_icon("classic" | "cat")`. Android's persisted component state is
the source of truth; the UI does not assume a requested change succeeded. A
successful result contains `available: true`, `icon`, and `consistent` (exactly
one alias enabled). The setter also returns `changed` and
`launcher_refresh_pending`; launchers may refresh their icon cache asynchronously.
Other platforms and older APKs without aliases return a structured unavailable
result. No launcher broadcasts, activity restart or process termination are used.
Launcher requests use their own serial background worker, so large update APK
copies cannot delay icon reads or selection. Both workers stop on engine detach.

The native bridge also synchronizes Android 12+'s persisted splash theme on the
main thread, after a confirmed alias read/change and on activity attachment.
`SplashScreen.setSplashScreenTheme` stores the resource name in Android, so the
next cold-start icon is selected before `Activity.onCreate`, rather than trying
to change an already visible splash. Stable host resource names are
`JimiClassicSplashTheme` and `JimiCatSplashTheme`. The launcher result additionally
reports `splash_icon_synced`; missing host resources, a detached activity, older
Android or a theme persistence failure cannot undo a successful launcher change.
Android 7-11 use a neutral startup background, with no fixed classic bitmap.
This requires a newly built APK; a Python-only patch cannot add these resources.
All existing startup/transition animation timings and listeners are unchanged.

The HOST manifest must declare `.MainActivity` first, without its MAIN/LAUNCHER
filter, then two exported launcher aliases targeting that still-enabled activity:
`${applicationId}.JimiClassicIcon` (default enabled, `@mipmap/ic_launcher`) and
`${applicationId}.JimiCatIcon` (default disabled, `@mipmap/jimi_cat_launcher`).
Keep these component names and resources stable in future APKs so Android can
retain the selection. The aliases cannot be safely declared by a lower-priority
library manifest before the host activity. Both aliases use MAIN/LAUNCHER intent
filters and the app label. The template performs this host integration.

Android 13+ changes both aliases atomically with `DONT_KILL_APP`; Android 7–12
enables the selected alias first, then disables the other, restoring the previous
visible entries if the second operation fails. The real activity is never
disabled. The original provided PNG is included unchanged in drawable-nodpi,
with an adaptive-icon foreground inset to preserve the ears/tail under masks and
a bitmap fallback for Android 7. This requires a new APK once; Python-only updates
cannot add launcher aliases or Android drawable resources.

`installed_package` returns the actual Android application's `sourceDir`, package
name, version name/code and `SUPPORTED_ABIS`. Other clients return
`{"available": false, "reason": "android_only"}`. No desktop package identity is invented.

Installation accepts only a canonical regular `.apk` beneath this app's dataDir,
under a complete `jimi_updates/apk` path segment (for example
`files/jimi_updates/apk/update.apk` or `app_flutter/jimi_updates/apk/update.apk`).
It rejects traversal, symlinks, empty files and files over 1 GiB, matching the server's APK limit. A worker copies
and verifies SHA-256 into a private temporary snapshot, checks the APK package
name and compatible signing history, then streams and verifies it into a
`PackageInstaller` session, calls `fsync`, and commits. Android performs final
package/signature checks. Temporary snapshots are removed after each attempt.

If Android 8+ disallows installs from this app, the service opens only this app's
unknown-sources authorization page and returns `permission_required`. The caller
can retry after the user returns. On Android 12+, the session explicitly requires
user action. An explicit, non-exported receiver handles the mutable install-result
PendingIntent and opens Android's installation confirmation when requested.
No browser, root, accessibility service, silent-install permission or global
settings changes are used.

`install_apk` returns only `submitted`, `permission_required`, or `unsupported`
with a reason. `submitted` is never installation success. `install_status` exposes
the last persisted session as `none`, `submitted`, `pending_user_action`, `success`
or `failure`, with session ID, target hash, package/version, timestamp and installer
status when present. The caller must reconcile this result after reopening with
the actual installed package/source hash. Success comes from the system callback,
not from creating or committing a session.

Python wheel package data includes the Dart library, Android Java sources,
manifest and Gradle file, so Flet can discover and package this local extension.
There are no cryptography package dependencies.

Tests: `test/test_service.py`, Flutter mock-channel/service tests in
`src/flutter/jimi_update_native/test/update_native_test.dart`, and standalone Java
file/hash policy tests in `src/flutter/jimi_update_native/test/java/UpdateFilesTest.java`.
`LauncherIconChoiceTest.java` covers launcher ordering, persistence and recovery.
`LauncherSplashTest.java` uses only the separate `test/launcher-stubs` framework
spies to check API gates, both persisted theme names, missing resources and
recoverable system errors; production sources are also compiled against the
real Android SDK. The stubs are never part of the library's Android sources.
Tests operate offline on synthetic bytes and build no installable APK.

Android API references: [PackageInstaller sessions](https://developer.android.com/reference/android/content/pm/PackageInstaller.Session),
[required user action](https://developer.android.com/reference/android/content/pm/PackageInstaller.SessionParams#setRequireUserAction(int)),
and [signing history](https://developer.android.com/reference/android/content/pm/SigningInfo).
Launcher references: [activity aliases](https://developer.android.com/guide/topics/manifest/activity-alias-element)
and [atomic component settings](https://developer.android.com/reference/android/content/pm/PackageManager#setComponentEnabledSettings(java.util.List)).
Splash theme persistence: [SplashScreen.setSplashScreenTheme](https://developer.android.com/reference/android/window/SplashScreen#setSplashScreenTheme(int)).
