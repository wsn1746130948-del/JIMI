# Windows Animeko companion

The Windows edition runs Animeko as an independent player window installed beside JIMI. Compose and native video libraries belong to Animeko. The JIMI Windows client opens the selected Bangumi work or episode via `jimi_desktop_anime.launch_animeko`.

Use the pinned clean Animeko 6.4.1 source. The preparation tool creates a new, disposable copy of its committed files and applies the Windows bridge. It keeps the original checkout unchanged.

```powershell
python tools/animeko_desktop/prepare.py --upstream 'D:\path\to\animeko' --work 'D:\jimi-animeko-desktop-source'
```

To generate the application image, use a Windows JetBrains Runtime SDK 21 that contains `jcef.jmod` and the upstream Windows native build toolchain. Upstream configures x64 builds with MSVC, CMake and vcpkg dependencies such as Boost. Supply local Gradle arguments as needed.

```powershell
python tools/animeko_desktop/prepare.py --upstream 'D:\path\to\animeko' --work 'D:\jimi-animeko-desktop-release' --jdk 'D:\path\to\jbrsdk_jcef-21' --output 'D:\jimi-desktop-distribution\Animeko'
```

Keep the complete `Animeko` output folder alongside the JIMI executable in the Windows installer. The launcher accepts a development override through `JIMI_ANIMEKO_DESKTOP_DIR` and verifies the bridge marker before use. Release bundles should retain `LICENSE-Animeko.txt` and make the staged, modified Animeko source and these preparation files available with the distribution.

The local handoff writes only a short-lived timestamp and numeric Bangumi IDs below the current Windows user's LocalAppData. The existing Animeko application instance takes the latest selection, restores its window, and navigates through its normal episode guard. Animeko retains separate app data and a separate mutex so an original standalone installation can coexist. The Windows companion is updated through JIMI's Windows distribution.
