# lunz-config

配置：YAML 低优先级源 + 环境变量覆盖 + 密钥非空校验

导入名：`lunz.config`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `settings.py`：`LunzSettings` 基类（环境变量 > YAML > 默认值）
- `loader.py`：配置文件路径解析（显式路径 / 环境变量 / 默认路径）
