# Attribution and modifications

Copyright 2025 Kyant. Licensed under the Apache License, Version 2.0.

Upstream: https://github.com/Kyant0/AndroidLiquidGlass

Pinned source commit: `65ab177e90e5c1d8c62e70cf7755841982da65f6`.

Flutter compatibility renderer, ported sources:

- `backdrop/src/commonMain/kotlin/com/kyant/backdrop/internal/Shaders.kt`
- `backdrop/src/commonMain/kotlin/com/kyant/backdrop/effects/Lens.kt`
- the vibrancy/saturation color-filter and highlight/interaction implementations
- `app/src/commonMain/kotlin/com/kyant/backdrop/catalog/components/LiquidBottomTabs.kt`
- `app/src/commonMain/kotlin/com/kyant/backdrop/catalog/utils/DampedDragAnimation.kt`

Modifications for JIMI (2026): translated AGSL to Flutter runtime GLSL; bound
live GPU backdrop input via Impeller; converted shape uniforms to physical global
coordinates; translated Compose controls and spring descriptions into Dart;
adapted the blue icon map to three painted/clipped Flutter layers; provided Flet
Python controls and runtime capability detection. Numerical guards avoid a zero
normal vector and negative square-root roundoff. The APIs and pixels are not
represented as a binary integration of Compose or AndroidLiquidGlass.

Android Compose integration added 2026-10-17:

- `android/upstream/` vendors the original common/Android Backdrop implementation
  and the original `LiquidBottomTab`, `LiquidBottomTabs`, `DampedDragAnimation`,
  gesture, highlight and coroutine utilities from the pinned commit above.
- Algorithms in those vendored files are unchanged. Line endings and trailing
  blank lines are normalized. `PROVENANCE.json` records normalized SHA-256 values.
- The Android coroutine `actual awaitFrame` is retained under
  `android/src/androidMain/kotlin/com/kyant/backdrop/catalog/utils/Coroutines.kt`.
- New JIMI model/lifecycle/platform-view adapters are outside `android/upstream`.
  Main pages are JIMI-specific Compose layouts using the original Backdrop library;
  they are not claimed to be upstream's demo layouts.
- Build-only adaptation: Kotlin 2.2.20, Compose 1.9.0 / Material3 1.4.0,
  shapes 1.2.0, Java 17, matching the existing Flet Android host. No upstream
  multiplatform demo application, iOS source, icon fonts or unrelated samples
  are included. Android 13+ is required by JIMI's Compose capability gate.
- Secondary Flet pages and older clients still use the Flutter port described
  above. The native integration does not imply those pages have been migrated.

The upstream repository has no NOTICE file. The complete Apache-2.0 license is
retained in LICENSE. Flet's Container renderer is imported unmodified from the
separately installed/pinned Flet package; Flet 0.86.5 is distributed under the Apache License, Version 2.0.

## Oxygen episode playback

Oxygen uses OpenAni's [MediaMP](https://github.com/open-ani/mediamp/tree/v0.1.2)
Android backend (`org.openani.mediamp:mediamp-exoplayer:0.1.2`) and AndroidX
Media3 1.5.1. Both use the Apache License, Version 2.0. The Flutter plugin
includes the license for the generated application notice bundle.
JIMI provides the activity, controls and lifecycle integration. Neither library
supplies episode rights or hosts video files.

## Oxygen music

The Android library uses the [QuickJS wrapper 3.2.3](https://github.com/HarlonWang/quickjs-wrapper/tree/3.2.3)
and [OkHttp 4.12.0](https://github.com/square/okhttp/tree/parent-4.12.0) under Apache 2.0.
The [QuickJS engine](https://github.com/HarlonWang/quickjs/blob/f209a8556bc6e4e87cd0fb8c0932b47c5f3eeae5/LICENSE)
has a separate MIT notice included in the Flutter package LICENSE.
JIMI implements a subset of the public [MusicFree plugin interface](https://musicfree.catcat.work/plugin/protocol.html).
JIMI ships an independent plugin host and its own catalogue adapter. MusicFree application code and binaries are not bundled.

The [Open Lo-Fi v1.0.0](https://github.com/btahir/open-lofi/releases/tag/v1.0.0) catalogue
by btahir contains 166 AI-generated recordings released under CC0 1.0.
The unmodified tracks Last Train Home, Paper Lantern Rain and Saxophone in
the Rain are included in the extension. Other tracks load by verified byte
range. The pinned release SHA-256 is
`0040fb9c8bcc22e5f91d1dbf3fb02b6ceff97e249588369bddf9c1fb26950550`.
The asset folder contains the CC0 text and the track sizes, offsets and hashes.

The optional `jimi-duru.js` plugin indexes 26 original [DURU-AI CC0 tracks](https://github.com/uncle-sheepsky/duru-ai-cc0-bgm/tree/21f08fd3e3e63454e6993666ae48a45ab7db60cc).
Those files stream from the author's pinned repository. Some use public-domain
instrument samples. The Chinese display names and illustrated covers are local to JIMI.
These two catalogues have no affiliation with MusicFree.

The vocal catalogue contains metadata for the CC0 editions listed in
[`open-vocals.json`](src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/open-vocals.json).
The three historical recordings are [1905](https://archive.org/details/SunJuxianzhongchenbupasis1905VictorRecordC54719B10inch),
[1908](https://archive.org/details/SUNJUXIANSANNIANGJIAOZIZ1908Victor48088BG) and
[1920](https://archive.org/details/1920333851). Their line timings were prepared
against those exact editions. The ten HoliznaCC0 tracks each have an individual
Free Music Archive credit and a verified file from
[SoundSafari's pinned archive](https://github.com/SoundSafari/CC0-1.0-Music/tree/655388f987eacf6d08d73080fcc3e727f267bfde).
The three historical recordings ship with their matching LRC files. Only
catalogue metadata for the ten HoliznaCC0 tracks is included.
[nullrights](https://nullrights.com/about)
is a separate, user-opened website. Its catalogue is not bundled.

The embedded [LX adapter](src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/lx_builtin.js)
is adapted from [lyswhut/lx-music-source 1.1.2](https://github.com/lyswhut/lx-music-source/tree/55eb9881dad6ca895505352f3a0a7d1dfa3444e0).
Its MIT license and copyright notice are included in the script. JIMI uses
anonymous HTTPS lookups for supported recording identifiers. The native
Kugou catalogue search is separate from the resolver. The license for the
adapter does not grant rights to recordings or lyrics returned by a service.

The optional track and timing service is [LRCLIB](https://lrclib.net/docs).
Music search and version comparison use a compact single-character subset of
[OpenCC TSCharacters 1.4.2](https://github.com/BYVoid/OpenCC/blob/ver.1.4.2/data/dictionary/TSCharacters.txt)
under the Apache License, Version 2.0. See the source digest and conversion
rules in `lib/src/music/music_han.dart`. Original display text is preserved.
Personal music servers use the public [OpenSubsonic interface](https://opensubsonic.netlify.app/).
The optional [Audius integration](https://docs.audius.co/developers/) uses
the public catalogue and its track-specific stream and artwork metadata.
No Audius SDK binary, private credential or third-party recording from that
catalogue is bundled in the extension. Availability depends on the service
and the access settings for each recording.
