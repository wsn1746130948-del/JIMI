# JIMI native liquid glass

## Original Android Compose path (2026-10-17)

On Android 13+, newly packaged JIMI uses `JimiComposePrimary`: one native view
owns the wallpaper, chat/search/mine pages and original Kyant `LiquidBottomTabs`.
The glass reads native layer backdrops, not Flutter screenshots. Navigation and
drag springs execute locally; only final selections and business actions cross
the Flet bridge. `jimi_compose_ui.py` validates account/generation, bans, policy
gates and result identities before calling existing MobileUI operations.

This is a staged in-app migration, not a separate demo APK. Chat conversations,
AI results, account/appearance and other secondary screens remain Flet for now.
Their existing return animations stay mounted over the native primary view;
`SceneStack.platform_primary` disables unsupported snapshot capture of that view.
Hidden legacy primary controls retain existing callback references with tickers
disabled; they do not paint. Older APKs, desktop preview and older Android devices
retain the compatible renderer. The other three themes are unchanged.

The new Kotlin code and upstream sources must ship inside the extension wheel.
This change therefore needs one newly packaged APK before Python/UI hot updates
can use the capability. It cannot be enabled by a Python-only hot update on an
older APK. No APK was built or installed as part of source integration.

Compile/widget/offline tests do not establish a device's frame rate. Verify
navigation, keyboard, rotation, background/resume, return animations and rapid
interruption on the target phone after the user builds it. OS refresh caps and
platform-view composition still apply; 120 fps is not guaranteed.

### Flutter 3.44 Kotlin build compatibility

The entry `android/build.gradle` loads `compose-android.gradle`. Keep Android,
Kotlin Multiplatform and Compose plugin application together in that applied
script. Flutter 3.44's Kotlin migration scans only the entry build file: an inline
Android-library declaration without Kotlin Android causes it to inject Kotlin
Android before KMP, failing with duplicate `generatePgpKeys`. The subsequent
missing `compileSdk`/null errors are consequences, not missing SDK configuration.
Both scripts are explicitly included in the extension wheel. Upstream source
files, dependency versions, the installed Flutter SDK and app template are unchanged.

Regression tests: `python -m unittest discover -s tests -p test_compose_build_config.py`.
Also verify in the **real generated Flutter host**, not only a standalone library:
set `SERIOUS_PYTHON_SITE_PACKAGES` to the existing `build/site-packages` directory,
`SERIOUS_PYTHON_APP` to `build/python-app`, then run its Gradle wrapper with
`-I <repo>/tests/gradle/verify_compose.init.gradle` and the tasks
`:jimi_liquid_glass:verifyJimiComposeConfiguration`,
`:jimi_liquid_glass:compileReleaseKotlinAndroid` and
`:jimi_liquid_glass:compileReleaseJavaWithJavac`. The init script points only this
plugin at the checked-out sources; it does not edit generated files. These tasks
do not package or install an APK. Normal Flet builds copy the fixed scripts from
the local extension automatically; no Flutter-wide cleanup is required.

### Native startup lifecycle regression

The 0.6.3 startup crash captured on the phone was
`ViewTreeLifecycleOwner not found from io.flutter.embedding.android.FlutterView`.
Installing owners only on the inner ComposeView is insufficient: the default
window recomposer looks for an owner at the Flutter window root. The native host
now installs its own lifecycle-aware parent recomposer before either attachment
or measurement, without tagging Flutter's shared root. Detached compositions are
disposed and their recomposer cancelled; reattachment creates a fresh parent.
Activity stop/resume pauses/resumes frames, and disposal removes the child so a
late Flutter measurement cannot recreate it.

Run `:jimi_liquid_glass:testReleaseUnitTest` with the same real-host init script
and environment above. Robolectric tests use a plain Activity with an ownerless
window root and simple text instead of shaders; they exercise attach, pre-attach
measurement, reattachment/recomposition, background/resume and disposal. Test
dependencies do not ship in the release APK. This is not a device installation
or a claim that all rendering has been verified on the phone. The fix is native
and requires rebuilding the APK; a Python-only update cannot repair the old APK.

### Flat contact selector and full-size theme edges

The friend/group selector retains the previous `NativeLiquidContactSegment`
geometry: 46dp track with 16dp corners, a 40dp selector with 13dp corners, and
matching icons. Its frosted base stays flat. Pager motion or a held drag activates
the original Backdrop lens, and the selector position follows pager progress.
The bottom navigation still uses the unchanged upstream `LiquidBottomTabs`.

New native builds advertise `compose_edge_to_edge`. Only that capability lets
Python disable the shared primary SafeArea and send explicit logical insets;
old protocol-1 APKs keep the existing SafeArea. The native wallpaper fills the
whole viewport, while the header and floating navigation each apply their own
safe inset once. List clearance is scrollable tail padding, not a permanently
empty strip below the viewport. Theme changes refresh the root background before
revealing it, including when switching through the appearance secondary page.
Clickable native cards clip their pressed indication to the same 22dp shape as
their optical shell. UID is displayed by the account page, not the mine profile.

## Flutter compatibility path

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

The bottom tabs restore the JIMI 0.5.8 presentation: neutral-icon glass base,
lens-clipped active-icon map, and moving refractive selection lens. The base and
active map share their original source input; the final lens samples the
composed navigation separately. Press starts the original 78/56 expansion
springs immediately, dragging uses the original damped chase, and release
waits for the selection to approach its target before shrinking back.
The `advancedMaterial` navigation argument remains API-compatible but does not
replace this restored navigation style; advanced pages, contacts and dialogs
retain their current behavior. The source baseline is Git `9ba1507`, verified
against the `liquid_tabs.dart` SHA-256 in the supplied JIMI0.5.8.apk's embedded
package RECORD, not inferred just from a file name or timestamp. This is a
Flutter adaptation of the pinned source's optics and spring parameters.
Flutter and Compose rasterizers are not claimed to produce bit-identical pixels.

The navigation alone uses a gentler, alpha-composited edge reflection, avoiding
additive highlights saturating into a hard white stripe over bright photos.
Other ordinary glass surfaces retain their original additive highlight.
Navigation spring repaints are isolated at the native track's repaint boundary,
so a local tap or finger-chasing drag does not repaint the entire Flet page.
The three GPU backdrop layers remain live; this boundary retains display lists,
not a screenshot, and changed background pixels still pass through the lenses.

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

## Frame-budget optimization and device validation

The selector motion retains its three surface widgets and delegates geometry,
clipping, glyph scale and optical uniforms to render-only updates. A pointer or
spring frame must not rebuild the glass subtree or relayout the navigation Stack.
External route transforms share one native frame clock across mounted surfaces;
it stops when the last tracked surface settles or unmounts. These changes retain
the analytic chasing springs and the actual live backdrop, not a frozen image.
Native primary tracks already provide that signal, so their motion scopes do
not also run a redundant fallback clock. Re-enabled retained surfaces invalidate
their global shader geometry before the first visible frame, not one tick later.
Live backdrop output uses source-over composition so transparent filter-input
edges cannot replace an opaque viewport with a dark/transparent strip. Pixel
tests compare moving light/dark surfaces and patterned backdrops at DPR 1/3,
including retained-page re-entry and opacity-group composition.
Initial liquid chat construction normalizes the complete mounted message tree
once, rather than separately normalizing each bubble and then the whole history.
Incremental messages still normalize independently and reuse unchanged rows.
Nonpositive lens height or lens amount is an identity lens: use the existing live
blur/vibrancy filter directly rather than an extra identity runtime shader.
Positive lenses still use the original refractive shader and dispersion samples.

`LiquidGlass.backdrop_grouped=True` is deliberately opt-in. It is used only on
spaced contact-list leaf cards, with a distinct native BackdropGroup for each
friend/group page. It shares the original GPU backdrop texture, **not** another
card's refracted result or its geometry uniforms. Overlapping, nested, dialog,
message and photo surfaces must not opt in. Different lenses can still require
separate filter passes; grouping does not mean one blur computes an entire page.

120 Hz allows 8.33 ms per frame, and a refresh-rate preference is not proof that
the renderer meets that deadline. Profile the rebuilt native client on the actual
device, with the same photos, lists and theme as the reported slow screen. Use
profile/release mode, warm the shaders, and test tap selection, repeated distant
tab changes, held dragging, list scrolling and entry/return separately. Repeat
after the phone warms up; OEM battery/thermal policies can lower the refresh rate.

For an explicit developer diagnostic callback inside the running JIMI UI:

```python
# Use the service already mounted by the successful native capability handshake.
service = ui._liquid_capability_service
await service.start_frame_metrics(target_hz=120, max_samples=600)
# Perform the interaction on the device, then explicitly read/stop the recorder.
report = await service.frame_metrics()  # stop=True by default
```

The opt-in recorder has no startup sampling, per-frame Python event, file write
or network upload. It keeps at most 600 recent Flutter FrameTiming records
(240 by default). Starting resets the recording; stopping, backgrounding or
disposing unregisters the native timing callback. `frame_metrics(stop=False)`
reads an ongoing recording without stopping it. `sample_count=0` is unmeasured.

The report includes `display_refresh_hz`, `target_hz`, `frame_budget_ms`, sample
counts, and separate `ui`/`raster` p50/p90/p95/p99/max costs and over-budget
counts/percentages. UI and raster run as pipeline stages: do not sum their
percentiles or relabel them as measured FPS. Android frame presentation/Perfetto
traces are still needed to verify missed deadlines and stable delivered cadence.
Synthetic widget tests validate correctness and avoided work, not physical
120-fps performance. An older APK cannot validate these native optimizations.

Full-page entry/return now uses `JimiLiquidPageFrame` when the client advertises
`native_page_motion`. Its render object lays out a full-size page, then drives
only clipping and transform layers with one reversible native spring. Descendant
glass listens to that motion directly; it keeps live optical sampling without a
Python frame loop or animated layout constraints. Native completion events own
the final pop, replacing wall-clock sleeps. A low-latency Dart performance lease
is active during motion, alongside the existing Android high-refresh preference.
Old clients retain the compatible transition path until their APK is rebuilt.
The page-motion tests cover 120-Hz time steps with no additional page layouts,
live filters, reversals, disposal, resizing, reduced motion and the Flet event
bridge; they do not establish device frame rate.

License and upstream attribution: [ATTRIBUTION.md](ATTRIBUTION.md), [LICENSE](LICENSE).
