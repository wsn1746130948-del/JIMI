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
separately installed/pinned Flet package; Flet retains its own BSD-3-Clause license.

## Oxygen episode playback

Oxygen uses OpenAni's [MediaMP](https://github.com/open-ani/mediamp/tree/v0.1.2)
Android backend (`org.openani.mediamp:mediamp-exoplayer:0.1.2`) and AndroidX
Media3 1.5.1. Both use the Apache License, Version 2.0. The Flutter plugin
includes the license for the generated application notice bundle.
JIMI provides the activity, controls and lifecycle integration. Neither library
supplies episode rights or hosts video files.
