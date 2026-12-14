# lunz-python-commons

公司 Python 公共包 monorepo（uv workspace）。一期不发布制品库，使用方按 Git 标签或本地路径引用。

| 包 | 导入名 | 说明 | 状态 |
| --- | --- | --- | --- |
| `lunz-core` | `lunz.core` | 错误契约与通用错误码、上下文、时间、脱敏、入参上限、UUIDv7 | ✅ 已实现 |
| `lunz-config` | `lunz.config` | 配置：环境变量 > 配置中心(Apollo/Nacos，可选) > YAML > 默认值 | ✅ 已实现 |
| `lunz-logging` | `lunz.logging` | JSON 日志、脱敏、可选 SLS 直传 | ✅ 已实现 |
| `lunz-http` | `lunz.http` | httpx 工厂、SSRF 守卫、重试、外部错误转换 | ✅ 已实现 |
| `lunz-ucs` | `lunz.ucs` | 用户中心：登录刷新、JWT（异步 JWKS）、菜单与按钮权限 | ✅ 已实现 |
| `lunz-signing` | `lunz.signing` | 服务间 HMAC 签名（兼容 Java `AiHmacSigner`）、nonce 防重放 | ✅ 已实现 |
| `lunz-db` | `lunz.db` | 连接池、Alembic 启动自动迁移、分页、procrastinate 集成；方言层——PG 一等公民、MySQL 覆盖连接池/迁移/乐观锁/upsert（真实库端到端验证） | ✅ 已实现 |
| `lunz-fastapi` | `lunz.fastapi` | 错误处理、请求 ID / 日志中间件、健康检查、下载导出 | ✅ 已实现 |
| `lunz-files` | `lunz.files` | 附件管理：本地/OSS 存储、上传校验（魔数）、绑定生命周期 | ✅ 已实现 |

测试 110+ 全绿；ruff / mypy --strict 全净。文件解析（parse extra）与 SLS 直传为占位待补。

设计、选型与约定：`../ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 本地开发

```bash
uv sync --all-packages
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy packages
```

## 引用方式（一期）

```toml
# 使用方 pyproject.toml：同机联调
[tool.uv.sources]
lunz-core = { path = "../lunz-python-commons/packages/lunz-core", editable = true }

# 打镜像：Git 标签（间接依赖的 lunz-* 也要逐个写明）
lunz-core = { git = "https://<git 地址>/lunz-python-commons.git", tag = "lunz-core-v0.1.0", subdirectory = "packages/lunz-core" }
```
