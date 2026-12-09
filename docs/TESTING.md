# 测试与评估

更新时间：2026-12-09（Asia/Shanghai，当前存储与 CI 入口核对）。命令来自当前脚本、测试装饰器和 CI；列出命令不代表本次已执行。环境准备见 [DEVELOPMENT.md](DEVELOPMENT.md)。历史迁移现场见 [LOCAL_STORAGE.md](LOCAL_STORAGE.md)，各轮实际验收与跳过项见 [TASKS](../plans/TASKS.md#current-execution)。

## 分类与边界

| 类别 | 入口 | 数据/外部调用 | 能证明什么 |
| --- | --- | --- | --- |
| 后端单元与组件回归 | `tests/test_*.py`、unittest | mock LLM、临时文件与合成数据；PG/pgvector、旧库恢复分别显式 opt-in | 状态、生命周期、定价、用量、评估契约；不是完整浏览器 E2E |
| 前端单元 | `frontend/tests/*.test.ts` | Node 内置测试器、Fake fetch/ReadableStream、React服务端组件渲染，无浏览器 | SSE逐字节/取消/协议校验、请求隔离/存储失败、双语终态面板及缓存/费用；不等于真实浏览器挂载交互 |
| routing 评估 | `evaluation/cases.json` | 规则路由，无 LLM | 预期步骤匹配；不验证 LLM Planner 或回答质量 |
| controlled live | 同上，StaticVectorStore | 预设 Document；部分用例调用模型/Judge | 可控工作流和引用回归；不是真实向量检索 |
| 本地真实 PDF | manifest + `real_pdf_cases.json` | 原 PDF、生产解析/BGE-M3/pgvector，使用隔离数据库；模型需预先缓存 | 证据出处验证、实际检索或 Source 路径 |
| 付费 RAG / Judge | real-pdf 生成与 Judge | DeepSeek，参考资料会传给 Judge | 实际生成和语义评分；参考标注仍需人工复核 |
| 付费缓存探针 | `evaluation/cache_probe.py` | 同一有用 PDF 页重复 Prompt | 每次缓存字段/命中率；不保证命中、不证明回答质量 |

## 原生 PostgreSQL 运维验证（T12b）

命令统一见[本地运维入口](DEVELOPMENT.md#local-postgres-operations)。`python -B -m unittest tests.test_postgres_operations -v` 默认离线覆盖归档损坏、必需文件、重复键/非法数字、已有目标保护、失败不发布及 Docker 参数边界。完整回归仍运行下节命令。

恢复验证只在专用一次性容器和卷中运行。使用合成 PDF 建立真实 BGE-M3 向量与消息，在并发提交期间备份，再隔离恢复，对全部表摘要及 profile 核对。损坏归档应在创建实例前拒绝，profile/版本不匹配应失败且源库保持可用。状态输出不得含凭据、会话标识或正文，执行后保留归档，清理本轮一次性资源。生产恢复、调度告警和长期容量不能由本地合成验收替代。

## 迁移制品完整性与原子性（T15d1）

`python -B -m unittest tests.test_migration_snapshot tests.test_migration_integrity -v` 默认离线验证完整必需清单、重复键/非有限数字/Unicode、索引对和失败不发布。启用下文的隔离 PG 与 LEGACY_RECOVERY 后，运行 `python -B -m unittest tests.test_migration_atomicity_pg tests.test_pgvector_storage -v`，验证提交前对账失败回滚、正文与合法单位向量错配、重跑和反向恢复。只处理合成夹具，不对历史库执行这些测试。

## 默认本地检查

以下 PowerShell 命令在独立测试终端执行，设置只影响该终端。显式关闭可选集成开关，避免继承历史设置；测试后关闭此终端。占位 Key 不是网络防火墙，新测试仍须 mock 外部调用。

```powershell
$env:PDF_AGENT_RUN_LOCAL_PDF_TESTS = "0"
$env:PDF_AGENT_RUN_PAID_TESTS = "0"
$env:PDF_AGENT_RUN_CACHE_API_TESTS = "0"
$env:PDF_AGENT_RUN_POSTGRES_TESTS = "0"
$env:PDF_AGENT_RUN_LEGACY_RECOVERY_TESTS = "0"
$env:PDF_AGENT_DISABLE_LLM_API = "1"
$env:DEEPSEEK_API_KEY = "offline-test-placeholder"
$env:HF_HUB_OFFLINE = "1"
python -B -m unittest discover -s tests -t . -v
python -B -m evaluation.runner --mode routing --output evaluation-report.json
python -B -m evaluation.runner --mode live --case source-citations --output evaluation/reports/live-source.json
```

POSIX shell 可先 `export PDF_AGENT_RUN_LOCAL_PDF_TESTS=0 PDF_AGENT_RUN_PAID_TESTS=0 PDF_AGENT_RUN_CACHE_API_TESTS=0 PDF_AGENT_RUN_POSTGRES_TESTS=0 PDF_AGENT_RUN_LEGACY_RECOVERY_TESTS=0 PDF_AGENT_DISABLE_LLM_API=1 DEEPSEEK_API_KEY=offline-test-placeholder HF_HUB_OFFLINE=1`，再执行相同 Python 命令。使用`-t .`从tests包入口建立默认离线保护；单文件运行也应保留网络关闭环境变量。Source示例限定当前受控数据集和确定性路径，不可把任意live命令视为免费。

单文件回归示例：`python -B -m unittest discover -s tests -p test_observability.py -v`。用例按行为选择：

T01 输入边界回归：`python -B -m unittest discover -s tests -p 'test_input_limits*.py' -v`。默认运行合成 PDF 的字节/页/文本/Chunk、空/加密/损坏文件、HTTP 分片计量、multipart 文件关闭、并发准入、健康响应及重复取消测试；`test_input_limits_pg.py` 仅在专用本地 `TEST_DATABASE_URL` 和 `PDF_AGENT_RUN_POSTGRES_TESTS=1` 时运行。PG 用例执行真实解析、事务和 Source JSON/SSE，但替换模型为合成 Embedding，不能当作 BGE 语义质量测试。测试不会请求付费模型；完整回归仍使用上面的 unittest discover。

T03回归：`python -B -m unittest tests.test_llm_budget tests.test_cache_probe tests.test_evaluation_usage tests.test_observability -v`。全部使用Fake/Mock或SDK的httpx.MockTransport，无供应商网络。覆盖并发额度竞争、预留/实际用量隔离、费用未知、截止/取消、Memory、修订/Reviewer、错误分类与重试次数、CLI门禁及现有JSON/SSE。预算控制数据与计费usage的区别见[开发文档](DEVELOPMENT.md#llm-budgets)。

T09a回归：`python -B -m unittest tests.test_model_output_validation -v`。使用Mock/Fake覆盖Planner/Collaboration正常与畸形JSON、缺字段、严格类型/枚举、参数注入、重复键、深层/超长输入、本地格式修复、私密字段日志、T03预算拒绝及无额外修复调用；还覆盖自然语言节点不JSON化、Source零LLM、最多一次补充、HTTP JSON/SSE契约。字段约束见[开发文档](DEVELOPMENT.md#model-output-validation)。它不验证真实模型遵循率或事实/引用质量，也不等于T06终态和保存失败已完成。

| 改动 | 最少应覆盖 |
| --- | --- |
| Graph/Planner/状态 | `test_agent_fast_paths.py`、`test_model_output_validation.py`、`test_evaluation.py`、routing，以及所改分支的失败回归 |
| PostgreSQL/pgvector 生命周期 | 启用隔离 PG 后覆盖 `test_pgvector_storage.py`、`test_session_concurrency.py`、`test_memory_limits_pg.py`；旧库恢复另启 LEGACY_RECOVERY，不使用历史业务库 |
| 提示词/缓存/价格 | `test_prompt_cache.py`、`test_cache_probe.py`、`test_observability.py`、`test_pricing.py`、`test_localized_pricing.py` |
| Evaluation/Judge | `test_evaluation.py`、`test_evaluation_usage.py`、`test_real_pdf_evaluation.py`；保持参考证据隔离 |
| API/SSE/前端契约 | 前后端相关测试及构建；目前需按改动补充 HTTP/SSE/浏览器场景，不能只靠类型检查 |

前端（从根目录进入 `frontend`，依赖已安装）：

```text
cd frontend
npm test
npm run build
```

只检查应用 TypeScript 而不构建产物可用 `node node_modules/typescript/bin/tsc --project tsconfig.app.json --noEmit --incremental false`；这不能替代包含 Vite 配置检查及打包的完整 build。仓库目前没有 lint 命令或覆盖率门槛，不应虚构。

## 前端生命周期回归（T07）

`cd frontend; npm test` 使用既有TypeScript编译器的测试loader加载TSX，React DOM server渲染真实WorkflowPanel；没有新增框架或运行时依赖。覆盖旧payload未确认、失败/降级/保存失败双语显示、UTF-8/CRLF逐字节SSE、非法progress/result、EOF/截断/终态后立即释放、AbortSignal、HTTP404/500/断网分类且一次请求、陈旧请求/会话隔离和存储异常。`npm run build`包含应用及Vite配置类型检查。未运行真实浏览器端到端；现有Node/SSR测试不宣称覆盖浏览器所有卸载/挂载时序。

## 执行终态回归（T06）

`python -B -m unittest tests.test_execution_contract -v` 使用Fake/Mock覆盖JSON/SSE一致性、成功/部分失败/空输出、Planner/Reviewer降级、Graph异常/空流/截断、预算/截止/取消、保存失败只尝试一次、候选历史回滚、关闭Graph及并发状态隔离。原HTTP/SSE路由和usage回归保留；完整PG suite覆盖真实事务下的Source JSON/SSE，Embedding采用合成向量，不证明BGE或真实模型质量。契约定义见[EXECUTION.md](EXECUTION.md)。

## 匿名会话与最少披露回归（T04 / T02b）

运行 `python -B -m unittest tests.test_session_access tests.test_observability tests.test_error_privacy tests.test_evaluation_usage -v`，检验鉴权拒绝前无请求体读取、Origin、统一错误、服务端请求关联、日志及报告脱敏。按下节隔离规则启用 PG 后运行 `python -B -m unittest tests.test_pgvector_storage tests.test_input_limits_pg tests.test_session_concurrency -v`，覆盖 Cookie 与 Bearer、跨会话、凭据有效期、0003 升级、在途删除及真实事务下的 Source JSON/SSE。测试使用合成数据与假客户端。

前端运行 `npm test` 和 `npm run build`。按[本地 HTTPS 配置](DEVELOPMENT.md#运行和调试)用隔离浏览器配置检查两标签、刷新、重开、清除和删除 Cookie、旧应用键清理，并确认新的聊天和引用没有写入 Web Storage。用合成标记验证 Uvicorn 默认启动和 Vite 代理错误输出。托管边缘和生产日志需在有授权的环境单独检查。

## PostgreSQL 连接集成测试（T15a）

`test_db_config.py` 和 `test_postgres_connection.py` 中的安全入口测试默认离线运行。7 项真实 PostgreSQL 连接测试默认跳过，不计为通过。先按[开发文档](DEVELOPMENT.md#postgresql-development)配置独立测试库和 TEST_DATABASE_URL。完整集成使用 `compose.vector.yaml` 的 pgvector 库；纯 PG 的 `compose.postgres.yaml` 只适用于下列连接单项。在关闭付费开关的终端执行：

```powershell
$env:PDF_AGENT_RUN_POSTGRES_TESTS = "1"
try {
    python -B -m unittest discover -s tests -p test_postgres_connection.py -v
} finally {
    $env:PDF_AGENT_RUN_POSTGRES_TESTS = "0"
}
```

测试只接受显式 TEST_DATABASE_URL、回环地址（127.0.0.1/::1/localhost）及 `_test` 后缀库名，不读取 DATABASE_URL 作 fallback，不自动读 `.env`。启用但缺 URL、连接失败或版本不是 PG17 时直接失败；需保留这些失败为错误，不能捕获后跳过。不要通过端口转发将回环地址连接到生产库。

连接测试覆盖 UTC、commit/rollback、连接归还、池耗尽超时、线程各自持连接、pre_ping 替换失效连接、中断事务不重放和拒绝连接。该文件使用临时表，断连注入仅终止本测试打开的 backend PID，测试用户需能终止自己的连接。完整存储、Schema/CRUD/TTL、鉴权及恢复由其他 PG 测试覆盖。CI 的 `postgres-integration` 已使用独立 pgvector 服务运行全套回归和旧库恢复；实际配置见[CI 章节](#报告解释与-ci)。只运行本节单文件不能代替完整集成验收。

## 真实 PDF：不调用付费模型

参考记录中 `annotation.status` 与布尔 `human_verified` 必须一致；真正的人工确认还需 `reviewed_by`、`reviewed_on`、`review_basis`。助手可在 `evidence_review` 保存日期、出处核验和歧义，状态仍为 pending_human_review。`python -B -m unittest tests.test_reference_review tests.test_real_pdf_evaluation -v` 验证标记一致性、出处、报告模式和参考与被测 Agent 的隔离。空参考集不能被视为真值已验证。

当前七条记录仅完成助手证据核验，所有 30 条的人工真值标记仍为 false。哈希/页数/引文匹配与助手核验不等于人工语义确认；T10 人工复核和 T08 正式质量门槛继续保留。

| 风险 | 现有回归依据 | 解释边界 |
| --- | --- | --- |
| HTTP 鉴权与高成本前拒绝 | `test_session_access`、`test_input_limits_pg` | 证明请求/资源边界，不评语义正确率 |
| JSON/SSE 终态、取消、截断 | `test_execution_contract` 与前端 SSE/生命周期测试 | 证明传输和状态一致性，不代表模型事实正确 |
| 保存失败、竞争与恢复 | `test_execution_contract`、`test_session_concurrency`、`test_migration_atomicity_pg` | 验证失败回滚/可诊断，不声称生产故障演练已完成 |
| 引文出处与回答质量 | manifest、`validate_evidence`、独立 Judge 用量回归 | 引文匹配单独报告，人工/语义质量未完成仍 provisional；付费 Judge 另行授权 |

准备 [pdf_manifest.json](../evaluation/pdf_manifest.json) 指定文件：`language-models.pdf`、`N19-1423.pdf`、`NIPS-2017-attention-is-all-you-need-Paper.pdf`。文件名、页数与 SHA-256 必须匹配；引文页码是一基物理页，不是论文印刷页码。建议放仓库外或已忽略的 `evaluation/pdfs/`，不要提交原 PDF、提取文本或索引。

```text
python -m evaluation.runner --mode real-pdf --pdf-dir "C:/path/to/pdfs" --validate-only
python -m evaluation.runner --mode real-pdf --pdf-dir "C:/path/to/pdfs" --retrieval-only
python -m evaluation.runner --mode real-pdf --pdf-dir "C:/path/to/pdfs" --case real-source-attention --output evaluation/reports/real-source.json
```

`validate-only` 不建 Embedding；`retrieval-only` 使用 BGE-M3 与 pgvector、统一 `k=4` 做诊断，需要指向隔离测试库的 `DATABASE_URL`。它不等同于各 Specialist 的检索策略，也不执行生成。Source 示例运行真实工作流但无 LLM；不代表生成式 RAG 全部通过。离线运行需先缓存模型，再设 `HF_HUB_OFFLINE=1`。离线恢复测试另安装 `requirements.migration.txt` 并设置 `PDF_AGENT_RUN_LEGACY_RECOVERY_TESTS=1`。

本地集成测试（在默认测试终端、其余付费开关仍为 0）：

```powershell
$env:PDF_AGENT_EVAL_PDF_DIR = "C:/path/to/pdfs"
$env:PDF_AGENT_RUN_LOCAL_PDF_TESTS = "1"
try {
    python -m unittest discover -s tests -p test_real_pdf_evaluation.py -v
} finally {
    $env:PDF_AGENT_RUN_LOCAL_PDF_TESTS = "0"
}
```

## 付费测试：获得具体授权后单独执行

在另一个终端设置有效的后端Key，并明确测试数据、用例、调用数量/预算和报告路径。取得具体授权后才将`PDF_AGENT_DISABLE_LLM_API`设为`0`；CI保持`1`，不得为付费验证清除CI保护。不要把付费命令接到普通检查脚本。

```text
python -m evaluation.runner --mode real-pdf --pdf-dir "C:/path/to/pdfs" --case real-qa-attention-scaling --allow-paid-api --llm-judge --output evaluation/reports/paid-rag.json
python -m evaluation.runner --mode live --case compare-reports --allow-paid-api --llm-judge --output evaluation/reports/paid-controlled.json
python -m evaluation.cache_probe --pdf-path "C:/path/to/pdfs/N19-1423.pdf" --page 3 --attempts 3 --allow-paid-api --output evaluation/reports/cache-probe.json
```

前一命令含 Agent 与 Judge，调用数随路由/协作而变化，并非一次。缓存探针最多三次（此示例），失败会提前停止；每次输出 hit/miss/input Token 和命中率。模型服务异步缓存不保证正命中率。

若需要执行 unittest 包装的真实 API 测试，分别设置以下开关，执行后立即恢复为 0；开关相互独立：

```powershell
$env:PDF_AGENT_EVAL_PDF_DIR = "C:/path/to/pdfs"
$env:PDF_AGENT_RUN_PAID_TESTS = "1"
$env:PDF_AGENT_DISABLE_LLM_API = "0"
try {
    python -m unittest discover -s tests -p test_real_pdf_evaluation.py -v
} finally {
    $env:PDF_AGENT_RUN_PAID_TESTS = "0"
    $env:PDF_AGENT_DISABLE_LLM_API = "1"
}

$env:PDF_AGENT_CACHE_PDF_PATH = "C:/path/to/pdfs/N19-1423.pdf"
$env:PDF_AGENT_RUN_CACHE_API_TESTS = "1"
$env:PDF_AGENT_DISABLE_LLM_API = "0"
try {
    python -m unittest discover -s tests -p test_cache_probe.py -v
} finally {
    $env:PDF_AGENT_RUN_CACHE_API_TESTS = "0"
    $env:PDF_AGENT_DISABLE_LLM_API = "1"
}
```

真实 RAG unittest 的报告位于临时目录并在结束后清理；需要留存报告时使用上面的 CLI。缓存 unittest 默认保存到 `evaluation/reports/cache-probe.json`。

**门禁：** live/real-pdf生成、Judge与缓存探针均要求`--allow-paid-api`；存在Key或测试opt-in不替代CLI授权。routing不调用LLM，免费Source上下文也禁止模型派发；新自定义歧义routing用例会失败而非付费回退。网络关闭变量独立生效，即使传入付费开关也不能绕过。

## 报告解释与 CI

- controlled 与 real-pdf 数据集分离；默认真实报告写入已忽略的 `evaluation/reports/`，可用 `--output` 指定。自定义路径应检查忽略规则与隐私。
- 每 Case 与 summary 有 `agent_usage`、`judge_usage`、`total_usage`，保留兼容 `usage` 及 by_model/by_operation。Judge 失败保留状态和已记录用量；未知成本不等于免费。
- 每Case另有独立的`agent_budget`、`judge_budget`，缓存探针有`budget`；其中committed_or_reserved是保守控制额度，不可加入usage或当账单相加。Agent/Judge各有独立请求预算，不代表整批评估的统一账单上限。
- validation/retrieval 报告 `passed: null`、质量未评估；普通无 Judge 的报告只有结构指标。引用 precision/recall 基于集合匹配，不能推导语义正确。
- 真实 PDF 的 30 条参考用例含事实、引文与禁用主张，`human_verified` 当前为 false。程序核对原文不替代人工语义复核；Judge 通过也不自动把参考升级为 Ground Truth。
- CLI 非零退出可能是阈值未达标或配置/执行错误，需查看报告；跳过不能算通过。

[CI](../.github/workflows/ci.yml) 在 main push/PR 和手动触发时有四个 job，包括 Python 3.11 默认 unittest/routing、独立 PG/pgvector 与离线恢复集成、Node 22 build/test，以及 Docker 构建和同容器运行验收。Docker 构建使用 `push: false`、`load: true`，随后验证健康、认证、合成上传、BGE-M3、JSON/SSE、备份恢复和受限权限重建。全局关闭真实 LLM 请求，测试从 tests 包入口运行。默认不运行真实 PDF 或付费测试，评估报告未上传为 CI artifact。

<a id="embedded-postgres-validation"></a>
### 同容器发布验收

```bash
docker build -t pdf-agent:embedded-validation .
python scripts/check_embedded_container.py pdf-agent:embedded-validation
```

脚本只用新建的测试卷和 Docker `--network none`，不接触本地历史目录或线上资源。限制为 1 CPU、2 GiB 且禁用 swap。验收启动门禁、非默认 `PORT`、Cookie/Bearer、Origin、BGE-M3、PDF、JSON/SSE、进程故障联动、干净停止、容器重建后会话与向量持久性，以及合成库的 PostgreSQL 原生备份恢复。重建时移除 `DAC_OVERRIDE` 和 `DAC_READ_SEARCH`，覆盖启动器读取数据库私有目录的权限边界。CI 在构建并加载镜像后执行相同脚本。输出容量峰值和耗时，测试制品运行后清理。手动上线再通过 Render HTTP 与日志验证同一提交、无新增资源、重启持久化及生产磁盘余量。

脚本还覆盖默认 8000 与配置端口 10000、缺外接数据库、缺离线模型、错误 Schema 与缺 pgvector。新建隔离库用于扩展故障；Schema 故障只修改本轮合成库，恢复后继续检验。`test_startup_readiness.py` 检查数据库→模型→接受流量的顺序、失败时释放 engine 和外接开发的延迟加载兼容。存活响应与私有就绪检查分别验证，所有场景禁止真实模型供应商请求。

历史验证证据：2026-11-16 上一阶段只读审计在 `4d4e55b` 上记录后端 69 项（66 通过、3 个 opt-in 跳过），前端 6 项通过、应用 TS noEmit 通过、routing 9/9 且零 LLM 调用。这不是本次文档变更的重新执行结果，也不包含前端完整 build、真实 PDF 生成、付费 API、Docker 运行或线上负载验证。本阶段纯文档验收只检查内容、链接、命令与改动范围。


## 时间、在途及SQL集成（T05a）

在上述独立TEST_DATABASE_URL安全规则下设置PDF_AGENT_RUN_POSTGRES_TESTS=1，运行`python -B -m unittest tests.test_session_concurrency tests.test_db_config -v`。8项PG场景覆盖屏障控制锁后时间/不倒退、跨TTL/释放/崩溃过期、主动删除/无复活、取消关闭租约归还、关闭TTL仅清理操作租约、lock/statement timeout回滚与池复用，以及T03剩余截止和SET LOCAL不泄漏；配置回归拒绝零/非法超时。迁移回归升级非空旧Schema后核对原会话元数据与新revision，不执行历史库降级。无生产数据库与真实LLM依赖。


## Memory 回归（T09b）

默认离线`python -B -m unittest tests.test_memory_limits tests.test_llm_budget tests.test_prompt_cache -v`：Mock/Fake覆盖相同文本跨会话隔离、未知会话不全局复用、慢摘要不阻塞其他会话、并发合并且只计发起者usage、等待截止/发起者取消、LRU/TTL、容量耗尽、在途失效、版本/文件上下文变更、长历史UTF-8字节界限、非法配置、失败历史排除及Memory失败整体degraded/未知费用不归零。

独立测试库并打开PDF_AGENT_RUN_POSTGRES_TESTS后运行`python -B -m unittest tests.test_memory_limits_pg -v`；验证历史LIMIT窗口与完整DB记录并存、公开message_count不变、并发窗口追加/幂等、删除及TTL使缓存失效。全部数据为合成记录，不使用用户历史库。完整回归仍按本文件unittest discover执行。没有真实模型的长对话语义质量/E2E保证。
