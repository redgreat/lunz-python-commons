# lunz-python-commons 智能体实施入口

公司 Python 公共包 monorepo。规划与约定见 `../ai-gateway-api/docs/Python公共包与SDK规划.md`（必读 §2、§2.5、§4、§6）。

## 规则

- 每个包独立：`packages/<包名>/{pyproject.toml, src/lunz/<名>/, tests/, README.md, CHANGELOG.md}`；导入名 `lunz.<名>`，**不得**创建 `src/lunz/__init__.py`（PEP 420 命名空间包）。
- 包间依赖单向：`lunz-core` 不依赖任何 lunz 包；禁止循环依赖。
- 不放任何业务代码、业务表、公司内部地址或密钥默认值。
- 第三方依赖只写有上界区间；可选能力放 extras；新依赖选发布满 7 天的版本。
- 公开 API 只从包顶层 `__init__.py` 导出；`mypy --strict`、`ruff`、`pytest` 通过再提交；改公开 API 必须更新包 `CHANGELOG.md`。
- 错误码按 §2.5：`UPPER_SNAKE_CASE`，通用码只在 `lunz-core` 定义，发布后不改含义、不复用。
- 标签 `<包名>-v<版本>`，禁止移动或删除已推送标签。
- 提交说明中文：`feat|fix|docs|refactor|chore(<包名>): 摘要`。
