# lunz-core

通用基础：错误契约与通用错误码、请求上下文、时间、脱敏、入参上限、UUIDv7

导入名：`lunz.core`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `errors.py`：`ApiError` 及标准子类
- `codes.py`：通用错误码注册表与码值校验工具
- `context.py`：contextvars（request_id / trace_id / staff_id / operator）
- `timeutil.py`：UTC / 上海时间
- `masking.py`：手机号、微信、密钥、错误信息脱敏
- `limits.py`：入参大小 / 深度 / 文本长度上限
- `ids.py`：UUIDv7
