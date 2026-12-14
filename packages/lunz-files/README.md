# lunz-files

附件管理：对象存储抽象（本地 / OSS）、上传校验、附件生命周期、文件解析

导入名：`lunz.files`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `storage/`：`ObjectStorage` 接口；`local.py`、`oss.py`（`[oss]`）、`stub.py`
- `validate.py`：扩展名白名单、按类型限大小、魔数校验（`[magic]`）、文件名清洗
- `attachments.py`：上传 → 绑定业务对象 → 撤销
- `repository.py`（`[postgres]`）+ `sql/`：`attachments`、`attachment_access_logs` DDL 模板
- `parse/`（`[parse]`）：文件 → 文本 / Markdown，MinerU 客户端
