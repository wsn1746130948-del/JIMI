/// Shared glass controls and live Flutter backdrop for embedding hosts.
///
/// Install [GlassScene] around the visible backdrop and the controls that use
/// it. This entry point can be used without starting an EngineCore instance.
library;

export 'src/glass_scene.dart'
    show GlassScene, GlassSceneSource, GlassControlTheme;
export 'src/glass_controls.dart'
    show GlassButton, GlassIconButton, GlassChoice, GlassControl;
export 'src/glass_renderer.dart' show GlassControlSurface, GlassFusionShape;
export 'src/glass_dock.dart' show GlassDock;
export 'src/glass_fusion.dart'
    show GlassFusionAction, GlassFusionGroup, GlassFusionSurface;
export 'src/glass_bottom_tabs.dart' show GlassBottomTabs, GlassTabItem;

export 'src/wired_style.dart';
export 'src/wired_motion.dart' show WiredMotion;
