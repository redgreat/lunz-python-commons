# lunz-logging

日志：JSON 单行、上海时区、上下文字段注入、敏感字段过滤、可选 SLS 直传

导入名：`lunz.logging`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `setup.py`：`configure_logging()`，统一 uvicorn / access 日志
- `formatter.py`：JSON 格式化器
- `filters.py`：上下文注入与脱敏过滤器
- `sls.py`（`[sls]`）：异步批量投递 + 本地 spool 兜底
