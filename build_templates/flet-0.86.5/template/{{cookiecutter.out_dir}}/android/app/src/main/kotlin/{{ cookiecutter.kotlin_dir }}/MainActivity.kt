// Android 主 Activity 只继承 Flutter 宿主；系统能力在已注册插件中实现。
// 保留模板包名占位，避免生成应用包名与清单中的启动 Activity 不一致。

package {{ cookiecutter.org_name_2 }}.{{ cookiecutter.package_name }}

import io.flutter.embedding.android.FlutterActivity

class MainActivity : FlutterActivity()
