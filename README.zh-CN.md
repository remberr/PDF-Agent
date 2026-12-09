# PDF Agent

[English](README.md) · **简体中文**

PDF Agent 提供 React 和 FastAPI 工作台，可针对 PDF 提问并追溯引用的文件和页码。LangGraph 多 Agent 工作流使用 BGE-M3 编码，在 PostgreSQL 中通过 pgvector 检索。这些能力已在本地验收，线上可用性和待验收事项见[发布记录](plans/TASKS.md#current-execution)。

## 可以做什么

- **多 Agent 文档分析。** 在同一会话中上传多份 PDF，进行问答、摘要、关键词、跨文档比较和来源查询。Planner 选择可并行执行的专项 Agent，Collaboration 可在最终复核前触发一轮补充修订。Planner 和 Collaboration 输出经过结构校验，非法输出走确定性回退。
- **执行进度和终态。** POST SSE 提供进度、引用和最终结果。JSON 与 SSE 都区分成功、降级、失败、取消以及结果是否保存。流中断时可识别缺失终态，避免自动重发生成请求。
- **会话 Memory 与请求预算。** 在受限窗口内使用近期消息，必要时摘要较早的对话。摘要缓存按会话和上下文隔离。一次请求共享调用次数、Token 预留、预估美元费用和时间预算。界面展示 Token 用量、缓存统计可用性和独立估算的人民币或美元费用。
- **匿名会话。** 浏览器用安全的 HttpOnly Cookie，脚本可请求 Bearer 令牌。凭据仅用于对应会话。刷新可恢复文档和服务端上下文，页面可见聊天回合保存在内存中。

## 工作流程

```text
PDF → PyPDFLoader → 文本切块 → BGE-M3 → PostgreSQL + pgvector
问题 → Planner → 当前会话检索与专项 Agent → Collaboration / Reviewer
React ← FastAPI JSON 或 POST SSE ← 回答、引用和执行终态
```

Alembic 管理会话、消息、文档元数据、文本片段、向量、凭据和在途请求租约。上传时文档和片段在同一事务中写入。SQLite 和 FAISS 用于离线迁移与恢复工具。

## 用 Docker 本地运行

准备 Docker 和 Compose，按[本地 HTTPS Demo 指南](docs/DEVELOPMENT.md#local-embedded-https)构建镜像、生成开发证书，并使用 `compose.embedded.yaml` 启动。应用、BGE-M3、PostgreSQL 和 pgvector 在同一容器中运行，限制为 1 CPU、2 GiB。该入口创建独立持久数据库卷，保留旧数据，工作台地址为 `https://127.0.0.1:8443`。使用前需在浏览器信任公有开发证书。

此 Demo 配置禁止供应商 API 调用，上传和 Source 来源检索可在本地使用。生成回答需另行配置供应商，在此 profile 中不可用。首次构建会下载固定版本的 BGE-M3，运行时从缓存加载。

主机开发使用 Python 3.11 和 Node.js 22，外接 PostgreSQL、连接地址、Alembic 和前端命令统一见[开发指南](docs/DEVELOPMENT.md#postgresql-development)。可通过 [Compose 入口说明](docs/DEVELOPMENT.md#docker-entry-points)选择配置。历史迁移操作保留在[存储记录](docs/LOCAL_STORAGE.md)。

## 常用接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 存活检查 |
| POST | `/sessions` | 创建会话 |
| GET / DELETE | `/sessions/{session_id}` | 查看或删除会话 |
| POST | `/sessions/{session_id}/pdfs` | 通过 multipart 的 `files` 字段上传 PDF |
| POST | `/sessions/{session_id}/ask` | 获取回答和引用 |
| POST | `/sessions/{session_id}/ask/stream` | 流式接收工作流事件与最终结果 |

脚本创建会话时发送 `X-Session-Mode: bearer`，从响应中保存一次性返回的 `session_token`，后续会话请求发送 `Authorization: Bearer <token>`。凭据 24 小时到期。先上传 PDF，再向问答接口提交 JSON，例如 `{"question":"Show the sources."}`。浏览器的 Cookie 流程使用开发指南中的同源 HTTPS 配置。

## 测试与评估

后端、前端、Routing 和 Docker 验证命令统一维护在[测试指南](docs/TESTING.md)，包括私有依赖就绪检查及 PostgreSQL 原生备份恢复验证。

请求限额与重试行为见[预算配置](docs/DEVELOPMENT.md#llm-budgets)。CI 和默认单元测试关闭供应商调用。live 或 real-pdf 生成和 Judge 需要显式 `--allow-paid-api`。Routing 与仅 Source 检查可零 LLM 运行。预留量用于估算，取消无法撤回已发到供应商的请求。

PostgreSQL 集成测试、离线恢复和真实 PDF 评估见[测试指南](docs/TESTING.md#真实-pdf不调用付费模型)，其中包括不调用模型 API 的本地检索。请使用独立测试库，并将 PDF 和生成的报告留在 Git 忽略目录。

本地验收覆盖匿名访问、上传、会话内检索、Source JSON/SSE、重启持久化、TTL 清理及离线恢复。此前迁移评估在三份 PDF 的 30 条用例和 90 条证据引文上测得 60.7% 的平均预期页召回率。该指标衡量检索覆盖。生成和 Judge 质量由独立任务评估。本轮结果及跳过事项见[阶段记录](plans/TASKS.md#current-execution)。

## 数据与部署

- PostgreSQL 保存对话上下文和提取片段。浏览器 Web Storage 只保留活动会话定位值和语言偏好。应用清理旧聊天缓存，对应用日志中的会话 ID、原始路径和异常正文做脱敏。生成回答时，问题和相关片段可能发送给配置的模型供应商。
- 数据库自动清理默认关闭。需要自动删除时可启用 `SESSION_RETENTION_ENABLED`。显式删除会话会一并清理其消息、文档和向量。凭据到期后，已有数据仍按数据库保留策略处理。
- 迁移旧 SQLite/FAISS 数据前，先阅读[本地存储与恢复指南](docs/LOCAL_STORAGE.md)。离线迁移工具使用[独立依赖](requirements.migration.txt)。
- 当前里程碑是本地发布候选。部署前仍需核验 Render 配置、生产备份与迁移、公开 HTTPS 来源及网关日志。

[架构说明](docs/ARCHITECTURE.md) · [开发指南](docs/DEVELOPMENT.md) · [测试指南](docs/TESTING.md) · [路线图](plans/ROADMAP.md) · [任务记录](plans/TASKS.md)

本项目采用 [MIT 许可证](LICENSE)。第三方依赖、模型权重及评估论文保留各自许可证。
