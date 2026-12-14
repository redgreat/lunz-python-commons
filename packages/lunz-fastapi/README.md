# lunz-fastapi

FastAPI 助手：错误处理、请求 ID、请求日志、健康检查、分页模型、下载与 CSV 导出

导入名：`lunz.fastapi`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `errors.py`：`ApiError` 全局处理器
- `middleware.py`：请求 ID、请求日志（替代 Java `@RequestLog`）
- `health.py`：`/health` `/ready` 路由工厂（注册依赖检查，失败不降级）
- `paging.py`：分页请求 / 响应模型
- `download.py`：文件下载响应（RFC 5987 文件名）、CSV 流式导出（BOM）
