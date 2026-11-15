// Web Flutter 引擎引导模板：由 Flutter 注入构建配置后启动入口。
// 修改应保留模板标记；此文件的加载顺序影响 Python 桥和首屏启动。

{{ '{{flutter_js}}' }}
{{ '{{flutter_build_config}}' }}

var flutterConfig = {
    multiViewEnabled: flet.multiView,
    assetBase: flet.assetBase
};
if (flet.webRenderer != "auto") {
    flutterConfig.renderer = flet.webRenderer;
}
if (flet.noCdn) {
    flutterConfig.canvasKitBaseUrl = flet.canvasKitBaseUrl;
    flutterConfig.fontFallbackBaseUrl = flet.fontFallbackBaseUrl;
}

_flutter.loader.load({
    config: flutterConfig,
    serviceWorkerSettings: {
        serviceWorkerVersion: {{ '{{flutter_service_worker_version}}' }},
    },
    onEntrypointLoaded: async function (engineInitializer) {
        const engine = await engineInitializer.initializeEngine(flutterConfig);
        flet.flutterApp = await engine.runApp();
        flet.flutterAppResolve(flet.flutterApp);
    }
});
