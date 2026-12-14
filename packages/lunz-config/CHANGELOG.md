# 变更记录

## 0.1.0（未发布）

- 初始化包骨架
- 新增配置中心支持（可选 extra `lunz-config[remote]`，httpx 为唯一新增依赖）：
  - `lunz.config.apollo`：Apollo 官方多语言 HTTP 协议原生客户端——带缓存拉取、
    HMAC-SHA1 访问密钥签名、notifications/v2 长轮询监听
  - `lunz.config.nacos`：Nacos OpenAPI 客户端——v2 拉取（404 自动回退 v1）、
    v3/v1 登录换 token、轮询式变更监听（v2+ HTTP 无监听端点，官方走 gRPC）
  - `lunz.config.remote`：properties/yaml/json 解析、点分键展开、深合并
  - `LunzSettings` 新增 `config_center` 引导块与 `load_remote`/`load_remote_sync`
    两阶段装载；优先级：**环境变量 > 配置中心 > YAML > 默认值**；
    定位启动期硬性配置外部化，不做热生效
