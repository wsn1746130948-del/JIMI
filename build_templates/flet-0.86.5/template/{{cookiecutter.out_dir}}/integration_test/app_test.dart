// 构建模板中的最小集成测试入口；业务与设备生命周期测试另在项目 tests 和扩展 test 中。
// 该入口不能代表 Android 实机通知、键盘或 GPU 流畅度验收。

{% if cookiecutter.test_mode %}import 'package:flet_integration_test/flet_integration_test.dart';
import 'package:{{ cookiecutter.project_name }}/main.dart' as app;

// Device-mode integration test entry point. The app under test runs on-device
// with embedded Python over dart_bridge; a RemoteWidgetTester drives it over a
// raw socket connected to the pytest RemoteTester server (FLET_TEST_SERVER_URL).
void main() => runFletDeviceTest(appMain: app.main);
{% endif %}
