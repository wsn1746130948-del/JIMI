# 打包模板读取器：把 pyproject 配置按点分隔路径提供给 Jinja，不直接读取运行时用户数据。
# 平台专用配置与默认配置的优先级由调用模板决定；本函数只查找键，缺失时返回 None。

from jinja2 import pass_context
from jinja2.ext import Extension


class FletExtension(Extension):
    def __init__(self, environment):
        # 只注册模板函数，不在导入时运行打包或加载账号配置。
        super(FletExtension, self).__init__(environment)
        environment.globals["get_pyproject"] = self.get_pyproject

    @pass_context
    def get_pyproject(self, context, setting):
        # 空路径返回整棵配置；逐段查找时遇缺项即终止，供模板决定采用默认值。
        pyproject = context.get("cookiecutter", {}).get("pyproject", {})

        if not setting:
            return pyproject

        d = pyproject
        for k in setting.split("."):
            d = d.get(k)
            if d is None:
                return None
        return d
