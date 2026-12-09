# 本地开发

更新时间：2026-12-09（Asia/Shanghai，现行开发入口与历史现场分离）。以下从仓库根目录执行，除非注明进入 `frontend`。架构边界见 [ARCHITECTURE.md](ARCHITECTURE.md)，验证命令集中在 [TESTING.md](TESTING.md)。历史迁移现场见 [LOCAL_STORAGE.md](LOCAL_STORAGE.md)。

## 环境准备

对齐 CI：Python 3.11、Node.js 22（支持 `--experimental-strip-types` 的版本）、npm；Docker 为可选。首次安装依赖和 Embedding 模型需要网络。`requirements.api.txt` 描述直接依赖范围，`requirements.api.lock.txt` 固定已验收 Linux CPython 3.11 CPU 运行环境的直接与传递依赖。CI 和 Docker 使用同一约束，迁移工具额外安装独立 requirements。

```text
python -m venv .venv
```

激活虚拟环境：PowerShell 用 `.\.venv\Scripts\Activate.ps1`，POSIX shell 用 `source .venv/bin/activate`。若本机策略禁止激活，可直接用 `.\.venv\Scripts\python.exe` 替代后续 `python`，无需更改系统执行策略。

```text
python -m pip install torch==2.7.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.api.txt -c requirements.api.lock.txt
```

这是当前 CI/Docker 的 CPU 路线，不是跨所有操作系统的安装保证；安装失败先检查 Python、平台及 wheel 支持。`requirements.txt` 保留为引用 `requirements.api.txt` 的兼容安装入口，不再安装 Streamlit。

更新运行依赖时在独立 Linux 环境修改直接依赖、安装并运行 `pip check`，通过测试后从该环境重新导出完整约束。保留 CPU PyTorch、BGE-M3 revision、pypdf 和数据库依赖之间的一致性。Docker 基础镜像使用不可变 digest，PostgreSQL/pgvector 等直接系统包固定版本。基础镜像、系统包和 Python 依赖的更新都需按测试文档重新构建与验收；旧版本若从仓库撤下，应显式更新并验证。未执行漏洞扫描时不作无漏洞声明，版本锁定也不保证镜像字节级一致。[pip 约束文件](https://pip.pypa.io/en/stable/user_guide/#constraints-files) · [Docker 基础镜像固定](https://docs.docker.com/build/building/best-practices/#pin-base-image-versions)

在本地从 [.env.example](../.env.example) 创建 `.env`，已有文件时只补缺失项，不覆盖。只有实际模型生成才需要有效 `DEEPSEEK_API_KEY`；普通离线测试见测试文档。不要把密钥放进前端变量或终端共享记录。模型默认值、价格覆盖说明以该示例和 [llm_client.py](../utils/llm_client.py)、[pricing.py](../utils/pricing.py) 为准。

主机首次使用真实 BGE-M3 前需下载固定 revision，Docker 构建已执行该步骤。主机环境可在允许下载模型时运行下列命令，完成后再启用 `HF_HUB_OFFLINE=1`。此命令访问模型仓库，不调用 LLM 供应商 API。

```text
python -c "from utils.embeddings import create_bge_embeddings; create_bge_embeddings(local_files_only=False)"
```

<a id="input-limits"></a>
## 输入与资源限制（T01，2026-11-24）

本节描述主机和外接数据库模式的默认值；同容器模式的受限配置见[部署说明](#render-embedded-postgres)。

保护阈值由 [`.env.example`](../.env.example) 的 `PDF_AGENT_MAX_*` 配置，均须为正整数，API 重启后生效。默认：问题去首尾空白后最多 8000 字符；每批最多 5 个 PDF、累计 40 MiB，每文件最多 20 MiB、200 页、100 万提取字符和 2000 Chunk；文件名最多 255 字符。上传/索引每进程最多 1 个请求，普通问答和 SSE 共用每进程 2 个请求额度。超额立即返回 429（含 `Retry-After`），不在应用层排队。容器须显式传入这些环境变量，例如使用本地 Compose override 的 `environment`；仅编辑宿主 `.env` 不保证未声明的变量被 Compose 转发。

请求体在 JSON 缓冲或 multipart 暂存前计量：上传为累计字节限额加 64 KiB multipart 余量；问答为字符限额 × 12 加 4096 字节 JSON 余量，兼容非 BMP 字符的 JSON 代理对转义。即使省略或伪报 Content-Length，实际接收字节仍受限。读取请求体默认连续空闲最多 15 秒、累计最多 120 秒，超时返回 408 并释放准入额度；这不是解析/生成总超时。问题校验失败返回 422，字节/文件数/页/文本/Chunk 超限返回 413；空白文本 PDF、损坏/加密/空文件返回安全的 400。

所有文件的名称及字节数先预检，失败不写入文档或向量（会话读取仍可能刷新活动时间）。之后仍逐文件解析、编码和原子提交；第二份 PDF 解析失败时，第一份成功文件保留，可读取会话确认后重传。重复文件名仍跳过。这些限制不改变响应字段或 SSE 事件。

阈值是可调整的保护默认值，多进程或副本的额度相加。尚无会话累计存储配额或身份级速率限制。解析器单页解压和原生编码仍缺少硬内存/CPU 沙箱。取消会等待当前运行线程结束，并在阶段边界停止后续工作。已开始的数据库提交沿用原子事务语义。问答终态与断线处理见[执行契约](EXECUTION.md)。可信本地评估绕过 HTTP 上传限额，只使用受控数据。

<a id="llm-budgets"></a>
## LLM 预算、重试与离线门禁（T03，2026-11-24）

价格与日历于 2026-12-09 依 [USD 官方价目](https://api-docs.deepseek.com/quick_start/pricing/)、[CNY 官方价目](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)独立核对，数值保持不变。2027 放假日期来自[国务院通知的国家林草局官方转载](https://www.forestry.gov.cn/lyj/1/szxx/20261105/695102.html)，来源与核实日期保存在 `utils/china_holidays.json`。调休的周末仍按供应商周末空闲规则计算；未知年份的潜在高峰时间继续 unavailable，不推算假期。

`deepseek-v4-flash` 和 `deepseek-v4-flash-vision-exp` 继续按官方兼容别名计价。`deepseek-chat` / `deepseek-reasoner` 按[官方退役公告](https://api-docs.deepseek.com/news/news260424/)不再作为有效现价别名，返回费用不可用，启用费用预算时拒绝新派发。既有报告已记录的金额不重写；当前默认模型、USD 覆盖变量和独立 CNY 定价保持不变。

配置入口为 [`.env.example`](../.env.example) 的 `LLM_*` 项，按请求加载。默认每请求最多12次SDK尝试（包括应用重试）、12万预留/已结算输入Token、2.4万输出Token；单调用输出最多4096。默认USD费用预估额度0.50，使用已有定价模块按调用开始时间、Cache Hit/Miss较高的输入单价预留，USD/CNY展示仍独立计算。未知模型/价格或日历时，启用的费用额度会在派发前拒绝调用；仅将费用额度设为空字符串可显式关闭该项，其他上限仍有效。无效配置不会静默禁用保护。

Planner、Memory摘要、所有Specialist、Collaboration、最多一次补充步骤及Reviewer共用绑定到UsageTracker的线程安全预算。调用前按UTF-8字节启发式和输出上限预留，并行竞争也不能绕过预留；输入估算不是供应商Tokenizer。返回后根据有效Token/价格结算，缺缓存分项时可结算已知Token而费用仍未知；缺准确用量的部分继续保留预留。原usage/by_model/by_operation仅累计实际SDK尝试返回的用量，不加入预留数、不重复记费。日志和评估报告的budget字段是控制数据，不能当作实际账单；供应商计数超出预留时保留真实计数并停止后续调用，不裁剪成“通过”。

请求LLM截止默认180秒，单次SDK超时最多60秒并裁剪到剩余时间。截止覆盖新调用、重试、Memory锁等待及节点推进；SDK超时是传输I/O超时，不是整个进程/Graph的硬墙钟保证。原生检索、SDK在途I/O和数据库保存可能超过截止，无法安全强杀线程或撤销已经发送的供应商请求；迟到响应仍记录用量，但不作为正常成功继续。它不是账户级账单或跨请求配额。

SDK自动重试固定为0。应用默认也不重试，可配置0–2次，仅连接/超时、HTTP408/409/429/5xx可重试；认证/参数错误、畸形回答不重试。每次重试重新竞争共享额度，等待计入截止，指数退避并受最大等待限制；过长的数字Retry-After不重试。失败且无用量仍为未知费用，不能当作免费。HTTP断连和生成器关闭会取消同一预算，阻止后续新调用/重试；在途请求不保证立即终止。T06/T07 的终态、保存失败和客户端恢复语义见[执行契约](EXECUTION.md)。

`llm_budget_reserved/settled/exhausted/cancelled/finished`、`llm_call_failed` 与重试事件只记录受控诊断和用量。预算耗尽进入安全的失败或降级结果，由 JSON 和 SSE 共同使用的 `execution` 字段说明生成与保存状态。事件和状态定义见[执行契约](EXECUTION.md)。

`PDF_AGENT_DISABLE_LLM_API=1`在真实客户端工厂阻止网络访问（即使已有客户端/Key），CI固定开启。仅`0`或`false`允许客户端访问，空值或无效值同样关闭。标准unittest包入口默认也开启，只有显式的付费测试opt-in才不强制该值；不在CI清除此保护。CLI的routing完全不用模型，歧义用例记失败；live/real-pdf生成及Judge统一要求`--allow-paid-api`，免费Source也在禁止LLM的上下文执行。缓存探针保留64输出Token/次、2–5次、零重试的原限制，同时使用统一预算与用量网关。运行命令见[测试文档](TESTING.md)，代码中的付费开关不是替代任务授权。

<a id="model-output-validation"></a>
## 模型控制输出校验（T09a，2026-11-24）

运行时Schema位于[agent/output_schemas.py](../agent/output_schemas.py)，复用现有Pydantic；合法步骤名来自[agent/state.py](../agent/state.py)的SpecialistStep。没有新增依赖或改变API、SSE字段及Graph拓扑。

| 调用路径 | 模型响应契约 | 本轮边界 |
| --- | --- | --- |
| Planner模型分支 | JSON步骤名数组 | qa/source/summary/keyword/compare；原始数组1–5项，禁止任务对象、执行参数及未知值；规则快路径不调用模型/解码器 |
| Collaboration | 七字段JSON对象 | answer、issues、missing_information、recommendations、needs_revision、next_steps全部必填；额外字段拒绝，不默认伪造模型判断 |
| QA/Summary/Keyword/Compare、Reviewer、Memory | 自然语言 | 保留原字符串契约，不强制JSON；各Agent外层字典由代码构造，非模型控制JSON；Source无LLM |
| Evaluation Judge | 独立评分JSON | 保留其现有整数评分/列表检查，不在T09a重构 |

控制JSON在解析前限制原始响应字符数：Planner 2048、Collaboration 32768。协作answer去首尾空白后为1–16000字符；三类诊断列表各至多20条，每条去首尾空白后为1–2048字符。needs_revision必须是真正布尔值，next_steps必须是最多五项的合法步骤数组；请求修订须有新步骤，不修订则数组必须为空，任何已执行步骤或混入非法步骤都使整份响应失败。全局最多一次补充仍由既有Graph控制器限制。

安全本地修复仅包括首尾空白、开头单个BOM、完整且独占响应的json/无标签代码围栏、字符串首尾空白及步骤稳定去重。原始数组超限不会先去重来绕过限制；大小写/近形字不映射成合法Agent。重复对象键、NaN/Infinity常量、非法JSON/类型/枚举、缺字段、额外参数、空答案、异常长度或修订矛盾直接拒绝，不从说明文字中抽取子JSON，不修复尾逗号/单引号，不截短或部分保留非法计划。

失败回退沿用既有契约：Planner返回QA规则回退并明确记录来源，不声称其是校验成功的模型计划；Collaboration使用原专业结果、status=failed、needs_revision=false、next_steps=[]，不把原始非法文本注入答案。没有新增LLM修复调用；原调用和已有网络重试仍由T03预算统计，预算拒绝/取消不会触发付费修复。

model_output_repaired记录固定修复代码；model_output_validation_failed记录节点、固定原因和Pydantic错误代码，planner_fallback/collaboration_fallback记录确定性回退。日志不包含响应、问题、文档、原始ValidationError、错误位置键或输入值，避免恶意字段名也泄露内容。

这些 Schema 用于类型和执行控制。事实、引用支持度、自然语言质量及提示注入鲁棒性仍需独立评估。严格七字段和长度上限尚未做付费模型遵循率验证。节点失败、降级、断流和保存失败按[执行契约](EXECUTION.md)汇总与展示。上下文容量、摘要缓存及并发行为见 [Memory](MEMORY.md)。

## 运行和调试

终端一（已激活 Python 环境）：

```text
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --env-file .env
```

显式 `--env-file` 在导入应用前加载设置。请在仓库根目录启动，并使用已显式升级到当前 revision 的本地 PostgreSQL/pgvector。调试迁移使用独立测试数据库。

终端二（使用浏览器信任、含本地访问主机名或 IP 的开发证书）：

```powershell
cd frontend
npm ci
$env:PDF_AGENT_DEV_TLS_CERT_PEM = Get-Content -Raw -LiteralPath 'C:/local-certs/localhost.pem'
$env:PDF_AGENT_DEV_TLS_KEY_PEM = Get-Content -Raw -LiteralPath 'C:/local-certs/localhost-key.pem'
npm run dev
```

访问证书覆盖的 `https://127.0.0.1:5173` 或 `https://localhost:5173`。Vite 把 `/health` 和 `/sessions` 转发给回环后端。可通过 `PDF_AGENT_DEV_BACKEND` 更换代理上游。开发私钥置于仓库外。直接用 FastAPI 提供构建站点时，可在回环监听并提供 Uvicorn 的 `--ssl-certfile` 和 `--ssl-keyfile`。应用的 Cookie 安全属性在开发与生产一致。

- `SESSION_BROWSER_ORIGINS` 是浏览器会话允许的精确 HTTPS Origin 列表，默认为回环的 5173 和 8000。部署时配置实际公开 HTTPS 来源，保持前端和 API 同源，HTTPS 可由可信入口终止。`CORS_ORIGINS` 单独控制跨域响应，前端使用同源 Cookie 调用。
- 浏览器会话请求发送 `X-PDF-Agent-Client: browser`。创建和写操作要求允许的 Origin。脚本通过 `POST /sessions` 和 `X-Session-Mode: bearer` 创建，不带 Origin。安全保存响应中的 `session_token`，对会话 API 发送 `Authorization: Bearer <token>`。创建响应同时提供 `expires_at`，凭据绝对有效期 24 小时。
- 健康、OpenAPI 和文档可访问后端 `/health`、`/openapi.json` 和 `/docs`。历史记录及到期凭据不能仅凭 ID 恢复。数据库 TTL 仍由原保留配置控制。执行问答可能触发付费 API，须遵守 [AGENTS.md](../AGENTS.md) 的授权边界。
- 调试 Graph 看 `agent/graph_agent.py` 和 `app/services/agent_service.py`；请求日志可按 request_id 关联。浏览器 Network 中检查 `/ask/stream` 的 progress/result，不要把它当作模型逐 Token 流。
- 修改后端环境变量需重启；改进日志时只记录排障所需元数据，不输出完整提示词、PDF 或密钥。

## Web 开发容器与 Docker

旧 Streamlit 入口、专用依赖和启动方式已移除。`.devcontainer` 默认准备 Python 3.11 / Node 22 的 React + FastAPI 开发环境，安装锁定 API 依赖和前端依赖，转发 8000/5173，不自动连接数据库或启动应用。先按本页配置独立 PG/pgvector、离线模型缓存与开发证书，再按[运行和调试](#运行和调试)显式启动。容器环境默认禁止真实 LLM API，变更该开关仍遵守任务授权。旧 `.streamlit` 秘密文件的 Git/Docker 忽略规则保留，避免历史凭据误入制品。

Dev Container 内的 `127.0.0.1` 指向开发容器自身。数据库须使用该容器可达的已迁移开发实例（例如同一 Docker 网络的独立服务名），不能直接照搬宿主回环地址；自动化 PG 测试仍遵循测试文档的专用回环测试库保护，不为开发连接放宽测试规则。POSIX shell 中使用 `export VITE_DEV_TLS_CERT=/path/to/cert.pem VITE_DEV_TLS_KEY=/path/to/key.pem` 设置证书后运行前端。此次验证覆盖配置与实际 Web Docker 路径，未启动完整 VS Code Dev Container。

仅当任务授权本地容器运行时，在确认 `.env` 与宿主机端口后执行：

```text
docker compose up --build -d
docker compose ps
docker compose logs --tail 100 pdf-agent
```

默认映射 8000；不要用 `down -v` 排障，否则会删除命名卷。端口冲突优先改本地宿主机映射；容器健康检查读取 `PORT`。默认 Compose 仍用外接数据库，由部署环境显式升级 Schema。

<a id="docker-entry-points"></a>
各 Compose 入口用途如下，分别使用自己的项目或卷，不要合并文件复用历史库：

| 文件 | 用途 | 依赖与默认入口 |
| --- | --- | --- |
| `compose.embedded.yaml` | 本地同容器 HTTPS Demo | 应用、BGE-M3、PG/pgvector；先准备开发证书；回环 8443，启动器管理新库迁移，固定禁用 LLM API |
| `compose.vector.yaml` | 外接 PG/pgvector 开发与完整隔离测试 | 默认只启动 db；回环 55433；`app` profile 增加迁移服务和 HTTP API，API 回环 8001 |
| `compose.postgres.yaml` | 早期 T15a 的纯 PG 连接测试 | 回环 55432，无 pgvector；不用于完整存储测试或当前应用 |
| `compose.yaml` | 仅应用容器，连接已有 PG/pgvector | 要求容器可达且已迁移的 DATABASE_URL；宿主 8000，浏览器使用另配的同源 HTTPS 入口 |

<a id="local-embedded-https"></a>
### 本地同容器 HTTPS 部署

[`compose.embedded.yaml`](../compose.embedded.yaml) 使用独立的 `pdf-agent-embedded-local` 项目和持久卷，在一个容器内运行应用、BGE-M3、PostgreSQL 和 pgvector。默认入口为 `https://127.0.0.1:8443`，也允许 `https://localhost:8443`。发布端口只绑定回环地址，数据库只监听容器内本地地址。1 CPU、2 GiB、无额外 swap。该入口固定禁用真实 LLM API，Source 检索可用，生成型请求会返回成本保护的不可用状态。

首次构建和生成开发证书可在 PowerShell 执行以下命令。证书与私钥保存在 Git 和 Docker 构建均忽略的本地目录，证书覆盖 `localhost` 和 `127.0.0.1`。

```powershell
docker build -t pdf-agent:embedded-local .
$tlsDirectory = Join-Path (Get-Location) '.evaluation-local/docker-local-tls'
New-Item -ItemType Directory -Force -Path $tlsDirectory | Out-Null
if (!(Test-Path "$tlsDirectory/local-cert.pem") -and !(Test-Path "$tlsDirectory/local-key.pem")) {
    docker run --rm --network none --user appuser --mount "type=bind,source=$tlsDirectory,target=/tls" --entrypoint openssl pdf-agent:embedded-local req -x509 -newkey rsa:3072 -sha256 -nodes -days 365 -keyout /tls/local-key.pem -out /tls/local-cert.pem -subj '/CN=PDF Agent Local Docker' -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1' -addext 'basicConstraints=critical,CA:TRUE'
}
docker compose -f compose.embedded.yaml up -d --no-build --wait
docker compose -f compose.embedded.yaml ps
```

开发证书由本地签发。容器健康检查验证该证书，浏览器使用前需将公有证书 `local-cert.pem` 加入受信任证书，私钥只供容器读取。本流程不自动修改系统或浏览器信任库。可通过 `PDF_AGENT_LOCAL_PORT` 更换回环端口，或通过 `PDF_AGENT_LOCAL_TLS_DIR` 选用现有有效证书目录。证书文件缺失时 Compose 不自动创建空目录。

停止使用 `docker compose -f compose.embedded.yaml stop`，恢复使用 `up -d --no-build --wait`。升级镜像或使用 `--force-recreate` 会保留项目卷中的新 PostgreSQL。保持卷名稳定，避免使用 `down -v` 或删除卷。此本地入口独立于旧 Compose 和历史卷。备份恢复命令与原理见下节，备份应转出到 Git 忽略的受限本地目录并保留校验值。

<a id="render-embedded-postgres"></a>
### Render 单服务与同容器 PostgreSQL

现有 `pdf-agent` Web 服务使用 1 CPU、2 GiB 与 1 GB `/data` 盘。镜像在 Render（`RENDER=true`）默认启用内置 PostgreSQL，也可用 `PDF_AGENT_DATABASE_MODE=embedded` 显式启用。由启动器在 `/data/pdf-agent-postgres/pg17` 创建并维护新库，旧目录保持原样。本次生产切换使用空数据库，旧会话、SQLite、FAISS、PDF 和向量不导入。用户需创建新会话并重新上传。Render 的同源浏览器 Origin 默认取 `RENDER_EXTERNAL_URL`，额外自定义域名使用 `SESSION_BROWSER_ORIGINS` 配置完整 HTTPS Origin。

启动时必须检测到 `/data` 挂载且至少余 192 MiB，运行中低于 96 MiB 安全余量时停止进程，释放写入压力并保留数据。上线前盘点盘内占用，持续监测实际增长；阈值是安全余量，WAL 和库文件无固定写入上限。数据库只监听 `127.0.0.1:5432`，运维通过私有 Unix socket 的系统用户身份认证。应用和 Alembic 使用不同的数据库角色与启动时生成的 SCRAM 密码；迁移结束停用迁移角色登录。环境无需额外存储数据库连接串。

启动器等待 PostgreSQL 就绪，准备 pgvector，再通过 `alembic upgrade head` 确认 Schema 后启动 Web 应用。嵌入模式默认在应用 startup 阶段离线加载固定 BGE-M3，校验模型维度与 profile 后才接收 HTTP。模型或数据库依赖失败会阻止启动，并输出脱敏的启动事件。外接库开发模式保留延迟模型加载，可显式设置 `PDF_AGENT_PRELOAD_EMBEDDINGS=1` 预加载。迁移或子进程失败会关闭容器；接收停止信号时先停止 HTTP 应用，再干净关闭 PostgreSQL。

公开 `/health` 保留原存活响应。内部 `python -m scripts.container_health` 同时核对 HTTP 和数据库当前 Schema/pgvector；嵌入模式经系统用户身份访问 Unix socket，外接模式使用现有连接配置。它只用于运维或容器健康检查，不新增 HTTP 路由。HTTPS 模式传入 `--tls-cert /tls/local-cert.pem` 验证证书。运行中连接或 Schema 故障会使内部就绪检查失败，即使存活响应仍为 200。启动成功/失败事件为 `startup_dependencies_ready` / `startup_dependencies_failed`，成功事件包含耗时，异常遵循日志脱敏。

单 Web worker、最多 3 个活跃池连接、PostgreSQL `shared_buffers=32MB`、`work_mem=1MB`、`max_connections=12`。单线程 BGE-M3、编码批次 1、同时最多一个问答及一个上传；模型内的编码锁继续串行处理。该部署默认值同时限制问题 2,000 字符、单批最多 2 份 PDF、单文件 10 MiB、单批 20 MiB、每份 PDF 40 页、48,000 字符和 48 个 Chunk。本地外接数据库模式沿用现有输入默认值。

切换以正常推送并通过 CI 的提交为准，保持 Auto Deploy、Blueprint Auto Sync 关闭，手动部署同一服务。不改盘挂载、大小或套餐。带盘部署会短暂中断。旧部署制品与旧数据目录保留；若首发失败，先确认平台当前 live 版本，再按需回退到预先核实的旧制品。新库若已有写入，先保全新库原生备份，再决定切换；旧构建不读取新目录。保留数据的回滚不执行降级、不覆盖或恢复整个 `/data` 快照。

原生备份由服务 Shell 中的 `postgres` 系统用户完成。将 `pg_dump -Fc` 产物存入临时受限文件，再通过安全 SSH/SCP 转移至既有受限位置，并记录恢复测试、校验值与保护周期。不要把备份、凭据或业务正文放入 Git 或日志。

```bash
# Render Shell，使用 root 运行。随后安全转出打印的临时文件。
archive=$(mktemp /tmp/pdf-agent-XXXXXX.dump)
runuser -u postgres -- pg_dump -h /run/pdf-agent-postgres -Fc pdf_agent > "$archive"
runuser -u postgres -- pg_dump --version
sha256sum "$archive"
printf '%s\n' "$archive"
```

只向隔离 PostgreSQL 17 实例的专用空库执行 `pg_restore --exit-on-error --single-transaction`，确保 pgvector 可用，核对 Alembic、会话、消息、文档、凭据和向量后再评估恢复切换。需保留对象所有权时预建同名角色。对新库保留原生备份；Render 磁盘快照不作为自管 PostgreSQL 的恢复方式。没有可核实备份或盘容量时，暂停实际数据操作。相关平台约束见 [Render 持久盘](https://render.com/docs/disks) 与 [部署与回退](https://render.com/docs/deploys)。

<a id="local-postgres-operations"></a>
### 本地 PostgreSQL 备份、恢复验证与状态

本地同容器入口可使用 `scripts/postgres_operations.py`。主机只需 Python 3.11 和 Docker CLI，容器内通过 `postgres` 系统用户与 Unix socket 操作。以下命令不连接 Render，不修改源库内容，不覆盖已有备份目录。目标目录应位于受限、Git 忽略的本地位置，名称每次唯一。

```powershell
python -m scripts.postgres_operations status --container pdf-agent-embedded-local-pdf-agent-1
python -m scripts.postgres_operations backup --container pdf-agent-embedded-local-pdf-agent-1 --output .evaluation-local/docker-local-backups/manual-20261203-01
python -m scripts.postgres_operations verify .evaluation-local/docker-local-backups/manual-20261203-01
```

备份在同一 PostgreSQL 导出快照中生成 custom-format 原生归档和逐表行数/摘要，包括消息、文档、凭据、向量、租约及 Alembic。并发写入可继续，快照之后的提交不属于该备份。清单还记录归档 SHA-256、Schema、pgvector、BGE-M3 profile 与本地不可变镜像 ID。不支持的已存向量 profile 会拒绝导出。先完成临时导出及主机校验，再发布完整备份目录，失败不留下可误认成功的目标目录。

`verify` 默认复用清单对应的本地镜像，不拉取镜像、不联网，创建独立容器和一次性数据卷，在 1 CPU、2 GiB、无额外 swap 下恢复至专用空库，核对全部表的完整摘要、行数及版本/profile。完成后只清理该次生成的容器和卷，保留备份及源库。镜像 ID 须本地可用，也可显式传 `--image` 指定经验证的兼容制品。此命令不提供覆盖活动库的恢复切换，也不验证 Web/模型运行路径。完整应用验收见[测试文档](TESTING.md)。

归档包含正文、向量和凭据摘要，应按敏感数据保护。只恢复可信来源的自有备份，SHA-256 用于发现损坏，不能认证来源。主机目录需配置受限权限，跨机器转移采用已有安全通道，不上传 Git。本工具不备份模型制品、TLS 私钥、旧 SQLite/FAISS 或整个 `/data`，恢复依赖固定应用镜像重建角色和模型。旧数据仍保留原位。

RPO 为距最近一次成功且恢复核验的快照时间，未运行备份时没有有限 RPO 保证。建议每次本地升级前及使用期间每日手动备份，并保留上一份已验证归档直至新归档验证完成。本工具没有调度或自动删除策略，现有历史数据和归档保留策略不变。RTO 从隔离实例创建到完成全表核验计时，命令返回 `elapsed_seconds`，以实际数据量和磁盘实测为准，不把合成库耗时当作生产 SLA。

`status` 仅返回 Schema/扩展就绪状态、库大小、当前连接数、磁盘余量、cgroup 当前/峰值内存及 OOM 计数。结合内部就绪检查、启动耗时/失败事件和 Docker 退出状态排障，不输出连接串、会话标识、文件名或正文。容量需持续观察，人工状态查询不等于告警服务。生产恢复及外部通知仍需对应授权和单独验收。

<a id="postgresql-迁移开发环境t15a"></a>
<a id="postgresql-development"></a>
## PostgreSQL 开发与隔离测试

当前 API 已使用 PostgreSQL/pgvector。应用启动核对 `0004_session_credentials` 和 vector 扩展；主机或外接库须先显式执行 Alembic，同容器模式由启动器执行迁移。`app/db` 的连接池由 lifespan 管理，SQLite/FAISS 仅供离线迁移恢复。

### 完整 PG/pgvector 环境

新 checkout 使用 [compose.vector.yaml](../compose.vector.yaml)，先启动专用测试数据库。以下示例采用默认端口；若设置 `POSTGRES_PORT`，须同步修改主机连接地址。

```powershell
# 仅首次创建新卷时生成；已有卷使用原来安全保存的密码。
$env:POSTGRES_PASSWORD = (python -c "import secrets; print(secrets.token_urlsafe(32))")
docker compose -f compose.vector.yaml config --quiet
docker compose -f compose.vector.yaml up -d --wait db
$env:TEST_DATABASE_URL = 'postgresql+psycopg://pdf_agent:' + [Uri]::EscapeDataString($env:POSTGRES_PASSWORD) + '@127.0.0.1:55433/pdf_agent_test'
```

完整测试的依赖、opt-in 和命令见 [TESTING.md](TESTING.md#postgresql-连接集成测试t15a)。测试自行管理隔离库的 Schema，不把应用、历史导入库或生产库用作夹具。

主机应用使用另一个新开发库。以下 `createdb` 仅首次执行，后续复用该库时跳过创建；不要将示例替换为历史库或生产地址执行升级。

```powershell
docker compose -f compose.vector.yaml exec db createdb -U pdf_agent pdf_agent_dev
$env:DATABASE_URL = 'postgresql+psycopg://pdf_agent:' + [Uri]::EscapeDataString($env:POSTGRES_PASSWORD) + '@127.0.0.1:55433/pdf_agent_dev'
python -m alembic upgrade head
```

随后按[运行和调试](#运行和调试)启动主机 API 与 HTTPS 前端。若改用应用容器，设置内部地址后使用 `app` profile，其 migrate 服务先于 API 完成；浏览器 HTTPS 前端的 `PDF_AGENT_DEV_BACKEND` 指向 `http://127.0.0.1:8001`。

```powershell
$env:DOCKER_DATABASE_URL = 'postgresql+psycopg://pdf_agent:' + [Uri]::EscapeDataString($env:POSTGRES_PASSWORD) + '@db:5432/pdf_agent_dev'
docker compose -f compose.vector.yaml --profile app up -d --build --wait
```

密码保存到受限环境变量、被忽略的本地 `.env` 或仓库外秘密文件，不输出完整 Compose config、连接串或密码。已有卷更改环境变量不会重设数据库密码。用后执行 `docker compose -f compose.vector.yaml stop`，保留卷和历史数据。

### T15a 连接层单项测试

[compose.postgres.yaml](../compose.postgres.yaml) 保留早期的纯 PostgreSQL 17 连接测试用途，独立项目 `pdf-agent-postgres-dev` 默认回环端口 55432。它没有 pgvector，不作为完整应用/存储测试环境。已有安全密码设置后可运行：

```powershell
docker compose -f compose.postgres.yaml config --quiet
docker compose -f compose.postgres.yaml up -d --wait --wait-timeout 90
$env:TEST_DATABASE_URL = 'postgresql+psycopg://pdf_agent:' + [Uri]::EscapeDataString($env:POSTGRES_PASSWORD) + '@127.0.0.1:55432/pdf_agent_test'
```

仅运行测试文档中的 `test_postgres_connection.py`；结束使用 `docker compose -f compose.postgres.yaml stop`，不删除卷。

### 连接与生命周期配置

连接配置由 `load_database_settings()` 显式读取环境，模块导入不读取 `.env` 或连接数据库。应用生命周期建立并核验连接，`DATABASE_URL` 缺失/错误会报配置异常。允许 postgres/postgresql/postgresql+psycopg 前缀，密码须 URL 编码；TLS 支持 sslmode/sslrootcert/sslcert/sslkey，另支持 application_name，拒绝通过 URL query 覆盖 host、timeout、options 或 service。配置对象 repr 隐藏整个 URL；调用方仍不得打印原始 URL 或驱动异常正文。

`DB_POOL_SIZE=5`、`DB_MAX_OVERFLOW=0`、`DB_POOL_TIMEOUT_SECONDS=5`、`DB_CONNECT_TIMEOUT_SECONDS=5` 是初始默认值。前三项控制每进程 QueuePool，overflow 可为零。connect timeout 是整数，libpq 对过小值可能采用自身最小等待时间。连接使用 UTC，开启 pre_ping、关闭 echo 并隐藏 SQL 参数。应用在生命周期内核验 Schema 并释放 Engine。存储操作使用短连接或短事务，模型调用和 SSE 全程无需持有数据库连接。断连的事务由调用方处理，且应用不会自动重放。

## 常见问题

| 现象 | 排查入口 |
| --- | --- |
| 缺 Key、模型调用失败 | 核对后端进程环境与模型名，不展示 Key；不要用重复付费请求代替配置排查 |
| 首次上传很慢或 Embedding 下载失败 | 检查 Hugging Face 缓存及网络；`HF_HUB_OFFLINE=1` 要求权重已缓存，不能自动创造离线缓存 |
| 前端连不上后端 | 核对 `/health`、Vite 的 `PDF_AGENT_DEV_BACKEND`、HTTPS Origin、代理与端口；当前客户端同源请求，请求失败不一定是会话失效 |
| 后端 `/` 只返回 JSON | 未构建 `frontend/dist` 时的既有行为；使用 Vite 或构建前端 |
| 会话过期或重启后找不到数据 | 分别核对 Cookie/Bearer 的 24 小时绝对有效期、数据库卷与保留配置；活动读取不续期凭据，凭据失效不删除库内历史，不能仅凭会话 ID 重新领取 |
| 费用 unavailable 或缓存率不显示 | 核对 usage 完整性、模型映射、币种及节假日年份；不把未知当零费用，详见架构可观测性章节 |
| PDF 文件名重复或文档内容没更新 | 当前按文件名去重，不是按内容版本替换；先在隔离新会话验证，不直接清理生产索引 |

## 日常开发流程

确认任务范围与现有 diff → 阅读相关实现/测试 → 最小修改 → 按 [TESTING.md](TESTING.md) 验证 → 检查敏感文件与兼容性 → 报告结果。无需为每个小修建立新流程或强制新工作树。工程改造任务仅在获授权后进入实施，状态更新 [TASKS.md](../plans/TASKS.md)；涉及事实变化时同步对应专题，README 能力描述按任务授权处理。


<a id="memory-limits"></a>
## Memory 容量（T09b）

Memory使用原LLM网关/UsageTracker；不新建客户端或模型修复路径。实现与会话/版本缓存、锁外摘要、历史窗口及保留边界见[MEMORY.md](MEMORY.md)。.env.example包含以下可选配置；值无效时明确失败且不回显原始配置内容。

| 环境变量 | 默认值 | 合法范围 |
| --- | --- | --- |
| MEMORY_HISTORY_MAX_MESSAGES | 100 | 整数1–1000 |
| MEMORY_HISTORY_MAX_BYTES | 24000 | 整数1–1000000，UTF-8字节 |
| MEMORY_RECENT_MAX_BYTES | 8000 | 整数1–100000，不大于history字节限额 |
| MEMORY_SUMMARY_MAX_BYTES | 4000 | 整数1–16000 |
| MEMORY_SESSION_MAX_BYTES | 4000 | 整数1–16000 |
| MEMORY_CACHE_MAX_ENTRIES | 128 | 整数1–1024；同时约束在途摘要数 |
| MEMORY_CACHE_TTL_SECONDS | 900 | 有限正数，不大于86400 |

默认history字节额度划出recent部分后，余下16000字节用于较早历史摘要输入。上述限额不改变数据库历史保留或会话TTL，不代表语义质量保证；T03独立控制调用/Token/费用和截止。缓存按进程持有，不需要新基础设施。
