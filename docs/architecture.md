# 维护指南

这个项目把账号配置、用量观察和界面状态分开。一次轮询产生不可变的 `Snapshot`。
终端、HTTP 和浏览器消费快照。只有明确的账号操作能更改配置。
对外行为、指标语义和验收记录见 [PLAN.md](../PLAN.md)。

## 从改动目标找入口

下表中的 Python 路径都相对 [src/cli_usage_api](../src/cli_usage_api/)。

| 要改什么 | 从这里开始 | 优先验证 |
| --- | --- | --- |
| 服务商提供哪些指标、可选凭据、轮询下限 | [core/policy.py](../src/cli_usage_api/core/policy.py) 中的 `POLICIES` | `test_architecture.py`、`test_capabilities.py`、`test_web_sync.py` |
| 指标值、精度或 JSON 格式 | [core/](../src/cli_usage_api/core/) 下的 `amounts`、`metrics`、`messages` 和 [domain.py](../src/cli_usage_api/domain.py) | `test_domain.py`、`test_api.py`、Web 的 `format.test.ts` |
| 上游接口或字段含义 | [providers/](../src/cli_usage_api/providers/) 中对应的适配器、[transport.py](../src/cli_usage_api/transport.py) | 对应服务商测试、`test_transport.py`、`test_debuglog.py` |
| 登录文件、密钥环或本地配置 | [login.py](../src/cli_usage_api/login.py)、[credentials.py](../src/cli_usage_api/credentials.py)、[storage.py](../src/cli_usage_api/storage.py)、[persistence/](../src/cli_usage_api/persistence/) | `test_credentials.py`、`test_secret_store.py`、`test_storage.py`、`test_security.py` |
| 账号新增、修改、删除或排序 | [account_input.py](../src/cli_usage_api/account_input.py)、[accounts.py](../src/cli_usage_api/accounts.py) 的 `AccountService` | `test_account_flows.py`、`test_accounts_ui.py`、`test_operations.py` |
| 轮询公平性、退避、数据过期 | [scheduler.py](../src/cli_usage_api/scheduler.py)、[polling.py](../src/cli_usage_api/polling.py)、[observations.py](../src/cli_usage_api/observations.py) | `test_scheduler.py`、`test_freshness.py` |
| 命令参数、提示或启动模式 | [cli.py](../src/cli_usage_api/cli.py)、[commands/](../src/cli_usage_api/commands/) | `test_cli.py`、`test_embedded.py` 和安装入口检查 |
| HTTP 路由、鉴权、错误码、服务生命周期 | [api.py](../src/cli_usage_api/api.py)、[http_api/](../src/cli_usage_api/http_api/) | `test_api.py`、`test_embedded.py`、`scripts/api_smoke.py` |
| HTTP 账号修改和组织选择 | [operations.py](../src/cli_usage_api/operations.py)、[management/](../src/cli_usage_api/management/) | `test_operations.py`、`test_api.py`、Web 的 `accountForm.test.ts` |
| 终端布局、选择、快捷键 | [app.py](../src/cli_usage_api/app.py)、[tui/](../src/cli_usage_api/tui/) | `test_dashboard_layout.py`、`test_tui_zh_golden.py`、`test_accounts_ui.py`、`scripts/tui_smoke.py` |
| 浏览器界面和请求 | [web/src/](../web/src/) 下的 `components`、`accounts`、`http`、`semantics.ts` | Web 的类型检查、Vitest、Lint 和生产构建 |
| 可选的登录续期 | [keepalive.py](../src/cli_usage_api/keepalive.py)、[renewal/](../src/cli_usage_api/renewal/) | `test_keepalive.py`、`test_embedded.py` |

## 运行时链路

```text
usage
 ├─ 本地命令 ──→ AccountService 或 ApiTokenStore
 ├─ 终端 ──────→ UsageApp ────────────────┐
 │                └─ --api → AppHub 镜像   │
 └─ api serve ─→ SnapshotHub ─────────────┤
                                          ├─ 演示 → DemoSource
                                          └─ 实时 → Scheduler
                                                    ├─ CredentialResolver
                                                    └─ Provider → Transport
```

[cli.py](../src/cli_usage_api/cli.py) 选择启动模式并组装依赖。`LiveFactory` 让同一进程内的账号服务和解析器共用凭据存储。
嵌入式 API 观察终端已接受的快照，整个进程只有一个轮询器。独立服务由 `SnapshotHub` 管理数据源。
演示路径只读随包发布的合成数据，终端可加载语言和主题偏好。演示 API 禁止账号写入。

模块间依赖尽量指向数据和协议。[provider_contract.py](../src/cli_usage_api/provider_contract.py) 定义轮询接口和可选的组织发现能力。
调度器只依赖协议，具体适配器由 [providers/base.py](../src/cli_usage_api/providers/base.py) 注册。
旧的 Python 导入路径继续导出原有对象，按需加载 Textual 屏幕、Uvicorn 服务和各家适配器。
单独导入一个适配器时，无需加载其余适配器、凭据解析器和系统密钥环。
[导入边界测试](../tests/test_architecture.py) 在新解释器中检查各入口实际加载的模块。

### 从读取到账号展示

1. `CredentialResolver` 从同一次安全读取中提取凭据和选择信息。比如 Codex 访问令牌和选中的账号 ID 必须来自同一份文件内容。
2. `Scheduler` 处理任务生命周期、并发、同源间隔和取消。`PollState` 只计算单个账号的结果与下一次截止时间。调度使用单调时钟，观察时间用 UTC。
3. [ProviderRead](../src/cli_usage_api/providers/read.py) 校验读取绑定并统一构造失败快照。适配器按各自的接口语义解析字段。Transport 独立检查凭据、固定来源和精确的 GET 路径，限制读取时间与大小，保留 JSON 小数精度。
4. 部分成功会替换观察结果，缺失的必需行标为未知。失败时只能沿用同一连接的上次成功值。重置时间已过只影响新鲜度，界面时钟不会自动补额度。
5. `account_view` 和 `dashboard_view` 提供公开 JSON 投影。终端的 `tui/dashboard.py` 和浏览器的 `semantics.ts` 决定显示哪些指标。默认展示必需行和去重后的额外行。`PARSE_ONLY_METRIC_IDS` 内的指标保留在 API 中，排除在两端的展示和重置提示之外。

### 写入与取消

- `AccountService` 统一处理本地账号事务。`AccountStore.mutate` 在稳定的同级锁文件保护下重读、校验和原子替换。凭据存储和配置文件各自提交，写入被拒绝与替换成功但目录同步失败有不同的清理规则。
- `same_login` 判断能否沿用登录下的选择。`same_generation` 判断能否沿用观察结果。重交相同文件路径时，新内容可能属于另一个登录，必须显式失效。仅修改名称、顺序或间隔可以保留同一连接的观察结果。服务商的限流截止时间仍然生效。
- HTTP 写操作先经过路由、鉴权和写权限检查，再读有界请求体。`management/validation.py` 和 `sources.py` 校验字段与来源。`prepare` 创建的选项绑定账号、版本和登录信息，用户必须明确选择。`PrepareStore` 管理发现中的临时凭据、交付后的有效期和关闭清理。
- `AccountCommits` 把提交和通知放在同一个受保护的任务里，与终端写操作共用宿主的 `account_lock`。请求取消后，已提交的写任务仍然持有自己需要的输入。保存结果不明时，客户端应重读列表。遇到版本冲突时，用最新数据更新用户未改动的字段。
- `usage-keepalive` 和可选的内嵌续期服务只通过官方 CLI 触发续期，依据重新读取的到期时间判断进展。普通轮询不执行续期。退出时先请求停止、回收所管子进程，再释放进程锁。

## 常见改动

### 加一个指标

1. 在 `core/policy.py` 增加稳定 ID。只有每次读取都应有的行才加入对应的 `required_metrics`。
2. 在 [messages.json](../src/cli_usage_api/i18n/messages.json) 添加 `metric.<id>` 的中英文标签。适配器返回 `Msg` 或 `MsgJoin`，用 `Metric` 的额度、金额、信用点或份额字段表达含义。保留零、未知、超额和独立有效的重置时间。
3. 在对应的服务商测试中覆盖完整、缺失、无效和失败响应。涉及小数时，增加经由模拟 HTTP 传输的原始 JSON 数字用例。新服务商还要在 `POLICIES`、适配器注册表、[包导出](../src/cli_usage_api/providers/__init__.py)、Transport 和两端的显示文案中补齐支持。
4. 在仓库根目录执行下面两个生成命令，检查差异并一并提交生成文件。Web 构建可以独立运行。

```sh
uv run python scripts/sync_web_contract.py
uv run python scripts/sync_web_i18n.py
```

`sync_web_contract.py` 只导出明确列出的公开枚举、规则和限制到 [contract.ts](../web/src/generated/contract.ts)。
`sync_web_i18n.py` 同步文案、渲染向量和通过演示 API 投影生成的测试数据。两者都支持 `--check`。

### 改界面

- 终端按账号构造 `Card`，一次建立指标索引。布局宽度与时钟只需在每次刷新时统一计算。`layout.py` 决定列宽，`headers.py`、`rows.py` 和 `details.py` 负责对应内容。`UsageApp` 负责选择、过滤、快捷键和生命周期。
- Web 的 `api.ts` 保留客户端入口，`http/` 处理请求、响应校验、超时、错误与退避。`accountForm.ts` 保留表单导出，`accounts/draft.ts` 和 `requests.ts` 可脱离 React 测试。`useAccountForm` 负责发现和保存，`useAccountRecords` 管理列表，`useAccountDrag` 处理手势，`OrderQueue` 序列化排序写入。
- 切换登录来源时一并清除待提交密钥和失效选项。冲突重载时，用户明确选择的凭据类型和对应输入要一起保留，即使该类型与编辑前相同。提交时已清除的密钥需要重新输入。两端都要覆盖迟到的发现响应、取消、编辑冲突和保存期间的退出操作。

## 验证

[根目录开发命令](../README.md#development) 和 [Web 检查](../web/README.md#检查) 覆盖常规验证。
`scripts/api_smoke.py` 在隔离的临时目录启动两个安装入口，使用回环地址、临时令牌和停用的无凭据账号。
`scripts/benchmark_dashboard.py` 只测合成快照的布局、格式化和控件更新，比较时保持相同环境和终端尺寸。
离线测试验证本地契约，真实额度、操作系统密钥环和部署环境的验收分别记录在 PLAN.md。
