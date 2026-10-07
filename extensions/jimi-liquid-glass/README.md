# JIMI native liquid glass

Project-local Flet 0.86.5 extension for Flutter 3.44.8 or later. It ports Kyant
Backdrop's rounded-rectangle lens, seven-sample chromatic dispersion, vibrancy,
directional clipped/blurred highlight and native press/drag spring parameters.

The Flutter engine supplies the current GPU backdrop texture to
`ImageFilter.shader`; no wallpaper crops, screenshots, WebView renderer, Python
animation frames or Gaussian-blur replacement are used for refraction. Each
surface has its own shader uniforms. Its physical global origin and the exact
2x2 local-to-global basis are recomputed during native paint. The shader uses the
inverse basis for SDF/lens geometry and the forward basis for sampling displacement,
including DPR, scrolling, rotation and nonuniform scale without stretching the backdrop.

Call `await LiquidCapability().capabilities()` before creating either visual
control. A successful probe loads both packaged shaders and renders a small GPU
sample. Unsupported clients return `available=False` and a reason. Standard
precompiled `flet run` clients do not contain this extension; retain the existing
theme if the capability probe fails. Never relabel a blur fallback as this mode.

`LiquidGlass` subclasses `ft.Container`, retaining its content, padding,
alignment, ink, styling and event handling through the pinned native Flet
Container renderer. `LiquidTabs` sends only the final changed index to Python;
pointer positions, continuously retargeted springs and capsule deformation stay
inside Flutter. Pointer samples accumulate immediately, and the latest target
retargets the analytic chase spring once per display frame after the previous
simulation advances. This avoids repeatedly restarting its clock at time zero
under continuous input; release uses every sample even before the next frame.
Transition copies disable interactions and freeze tab springs.
`LiquidContacts` owns a two-page native controller while projecting the existing
Flet friend/group list hosts. Its frosted base has no lens; the movable selector
has real refractive optics. Tap, horizontal drag, long-press drag and body swipes
share continuous page progress. A held finger never starts ballistic page snapping,
and only a settled integer page emits `change`. Keep-alive retains each list's
vertical scroll position. `LiquidMotionScope` repaints retained cards when an
ancestor PageView moves, so backdrop coordinates remain current without Python frames.
Set `track_transform=True` only during an externally animated ancestor transform;
disable it when settled so retained transition copies do not keep a frame ticker.
`glass_enabled=False` explicitly renders the ordinary Container for another theme;
it is not an unsupported-renderer fallback.

Glyphs and delegated Flet content keep repaint-isolated display lists throughout
pointer motion. Immutable vibrancy/blur filters and unchanged lens snapshots are
retained, but never the sampled background image. Motion holds a bounded Flutter
low-latency scheduling request and releases it when settled. The Android plugin
requests the highest supported refresh rate at the current resolution for this
window while glass surfaces are mounted, restores the prior preference on exit,
and obeys the OS/OEM battery and thermal policy. It adds no permission or wake lock.
`test/` exercises the actual renderer, stable glyphs/content, filter invalidation,
live background updates, continuous chase movement, burst coalescing, final
callbacks, queued-frame cancellation, idle tickers and refresh request lifetime.
The local inner-shadow path is retained while press, size and corner radii stay
unchanged, including across drag translation and deformation.

The tabs compose three live GPU layers: glass base and neutral labels, a blue
icon/label glass map (vibrancy, blur8, lens24*p/24*p and tint0.4) clipped to the moving capsule, then a refractive capsule sampling
their combined painted backdrop. This replaces Compose's hidden layerBackdrop
with Flutter's painted/clipped layer composition while preserving real sampling.
Optical formulas and spring parameters follow the pinned source; independent
Compose layerBackdrop selection is represented by explicit Flutter paint order.
Flutter and Compose rasterizers are not claimed to produce bit-identical pixels.

Root `pyproject.toml` must list `jimi-liquid-glass` as a dependency and map it in
`[tool.flet.dev_packages]` to `extensions/jimi-liquid-glass`. Future ordinary
`flet build` packaging then bundles the Python module, Dart extension and shaders
automatically. No global Flet/Flutter source patch is required.

Offline native verification runs `flutter test --enable-impeller --no-pub` with
the extension test's absolute path from a dependent Flutter host package. The
host is needed to bundle shader assets under their `packages/jimi_liquid_glass/`
names; running the extension package as the host does not exercise those assets.
Tests assert that the packaged shader capability probe succeeds. For a custom
Windows native executable, `--enable-impeller=true` is an engine launch argument;
it is not a `flet build windows` build flag. Android is tested separately only
when an APK build is explicitly authorized.

Passive `LiquidGlass` containers do not react to presses. `interactive=True`
opts in when an outer application gesture owns the click; direct click/long-press
handlers also enable native feedback. Disabled, detached transition copies and
non-glass surfaces reset held-pointer lighting rather than retaining a half-press.

`LiquidDialog` retains Flet AlertDialog title/content/actions and dismissal
semantics, but paints one real native shell rather than a translucent Material
dialog. Its scrim may fade; the optical shell never goes through a fractional
opacity buffer. Liquid primary pages use matched horizontal slides; secondary
pages shrink their full canvas back into the origin without the legacy frost
overlay. Other presentations retain their existing motion and dialog styling.

These renderer changes require a rebuilt APK containing the Flutter extension;
Python-only hot updates cannot replace native Dart code. Widget/Impeller tests
verify movement, live pixels, retained input state and cleanup, not phone FPS.

License and upstream attribution: [ATTRIBUTION.md](ATTRIBUTION.md), [LICENSE](LICENSE).
