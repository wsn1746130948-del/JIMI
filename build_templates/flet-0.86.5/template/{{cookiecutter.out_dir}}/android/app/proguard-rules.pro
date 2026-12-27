# Android 混淆规则模板：按项目配置原样展开规则；原生反射和插件入口的保留规则需与实际依赖同步。

{% for rule in cookiecutter.options.android_proguard_rules %}{{ rule }}
{% endfor %}
