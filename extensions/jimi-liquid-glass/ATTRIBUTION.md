# Attribution and modifications

Copyright 2025 Kyant. Licensed under the Apache License, Version 2.0.

Upstream: https://github.com/Kyant0/AndroidLiquidGlass

Pinned source commit: `65ab177e90e5c1d8c62e70cf7755841982da65f6`.

Ported sources:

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

The upstream repository has no NOTICE file. The complete Apache-2.0 license is
retained in LICENSE. Flet's Container renderer is imported unmodified from the
separately installed/pinned Flet package; Flet retains its own BSD-3-Clause license.
