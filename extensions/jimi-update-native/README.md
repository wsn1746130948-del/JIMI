# JIMI native update service

Local Flet 0.86.5 / Flutter 3.44.8 extension. Python uses `UpdateNative(ft.Service)`
with `installed_package()`, `install_apk(path, expected_sha256)` and
`install_status()`. The client service is registered as `JimiUpdateNative`.

`installed_package` returns the actual Android application's `sourceDir`, package
name, version name/code and `SUPPORTED_ABIS`. Other clients return
`{"available": false, "reason": "android_only"}`. No desktop package identity is invented.

Installation accepts only a canonical regular `.apk` beneath this app's dataDir,
under a complete `jimi_updates/apk` path segment (for example
`files/jimi_updates/apk/update.apk` or `app_flutter/jimi_updates/apk/update.apk`).
It rejects traversal, symlinks, empty files and files over 512 MiB. A worker copies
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
Tests operate offline on synthetic bytes and build no installable APK.

Android API references: [PackageInstaller sessions](https://developer.android.com/reference/android/content/pm/PackageInstaller.Session),
[required user action](https://developer.android.com/reference/android/content/pm/PackageInstaller.SessionParams#setRequireUserAction(int)),
and [signing history](https://developer.android.com/reference/android/content/pm/SigningInfo).
