# 变更记录

## 0.1.0（未发布）

- 存储抽象 `Storage`：`LocalStorage`（原子写、目录穿越防护）、`AliyunOssStorage`（签名 URL、惰性构造）
- `StsOssStorage`：STS 临时凭证模式 OSS（公司 sre-open-api 流程：identity token → buckets/sts → oss2.StsAuth），token/STS 缓存自动刷新
- 上传校验 `validate_upload` / `UploadPolicy`：大小、扩展名白名单、MIME 一致性、魔数校验
- 附件生命周期 `FileService`：上传（未绑定）→ bind/unbind → 读取 / 签名 URL / 删除；`purge_unbound` 清理孤儿附件
- 元数据存储 `MetadataStore` 协议 + 内存实现；访问日志 `AccessLogger` 钩子
- `decode_data_url` / `object_key` / `content_digest` 工具
