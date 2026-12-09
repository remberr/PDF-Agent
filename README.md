# PDF Agent

**English** · [简体中文](README.zh-CN.md)

PDF Agent is a React and FastAPI workspace for asking questions about PDFs and tracing answers to a filename and page. A LangGraph multi-agent workflow retrieves BGE-M3 vectors from PostgreSQL with pgvector. These capabilities have been verified locally. See the [release record](plans/TASKS.md#current-execution) for production availability and pending acceptance.

## What you can do

- **Multi-agent document analysis.** Upload multiple PDFs for Q&A, summaries, keyword extraction, cross-document comparisons, and source lookup. A planner selects specialists that can run in parallel. Collaboration can request one additional revision before final review. Planner and Collaboration results are schema-validated, with deterministic fallbacks for invalid output.
- **Progress and outcomes.** POST SSE delivers workflow progress and a final result with citations and usage. Both JSON and SSE distinguish success, degradation, failure, cancellation, and whether the result was saved. Interrupted streams can be identified without automatically replaying generation.
- **Memory and budgets.** Requests use a bounded window of recent messages and an optional summary of earlier conversation. Summary caching is scoped to the session and its context. A shared request budget bounds calls, token reservations, estimated USD costs, and time. The UI reports token usage, cache-statistics availability, and independently calculated USD or CNY estimates.
- **Anonymous sessions.** The browser uses a secure HttpOnly cookie, and scripts can request a Bearer token. Access is scoped to a single session. The page can recover documents and server-side context after reload. Visible chat history stays in page memory.

## How it works

```text
PDF → PyPDFLoader → text chunks → BGE-M3 → PostgreSQL + pgvector
Question → Planner → session-scoped specialists → Collaboration / Reviewer
React ← FastAPI JSON or POST SSE ← result, citations, and execution outcome
```

Alembic manages sessions, messages, document metadata, text chunks, vectors, credentials, and in-flight request leases. Uploads commit the document and its chunks together. SQLite and FAISS are reserved for the offline migration and recovery tools.

## Run locally with Docker

You need Docker with Compose. The [local HTTPS Demo guide](docs/DEVELOPMENT.md#local-embedded-https) covers the image build, development certificate, and startup with `compose.embedded.yaml`. It runs the application, BGE-M3, PostgreSQL and pgvector in one container with 1 CPU and 2 GiB. It creates a separate persistent database volume, retains old data, and opens the workspace at `https://127.0.0.1:8443`. Trust the public development certificate in your browser before use.

This Demo configuration blocks model-provider API calls. Uploads and Source retrieval work locally; generated answers require a separately configured provider and are unavailable in this profile. The first image build downloads the pinned BGE-M3 model, and runtime loading uses its cache.

For host development, use Python 3.11 and Node.js 22. The [development guide](docs/DEVELOPMENT.md#postgresql-development) maintains the external PostgreSQL setup, connection URLs, Alembic and frontend commands. See the [Compose entry points](docs/DEVELOPMENT.md#docker-entry-points) to choose a configuration. Historical migration instructions are kept in [the storage record](docs/LOCAL_STORAGE.md).

## API at a glance

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness check |
| POST | `/sessions` | Create a session |
| GET / DELETE | `/sessions/{session_id}` | Inspect or delete a session |
| POST | `/sessions/{session_id}/pdfs` | Upload PDFs as multipart `files` |
| POST | `/sessions/{session_id}/ask` | Get an answer and citations |
| POST | `/sessions/{session_id}/ask/stream` | Stream workflow events and the final result |

Scripts create a session with `X-Session-Mode: bearer`, save the one-time `session_token` from the response, and send `Authorization: Bearer <token>` with each session request. Credentials expire after 24 hours. Upload a PDF before asking a question such as `{"question":"Show the sources."}`. Cookie-backed browser requests use the same-origin HTTPS setup described in the development guide.

## Tests and evaluation

The [testing guide](docs/TESTING.md) maintains the backend, frontend, routing and Docker validation commands, including the private dependency-readiness probe and native PostgreSQL backup/restore verification.

See the [request budget settings](docs/DEVELOPMENT.md#llm-budgets) for limits and retry behavior. CI and default unit tests block model-provider calls. Live or real-PDF generation and Judge require explicit `--allow-paid-api`. Routing and Source-only checks run with zero model calls. Reservations are estimates. Cancellation does not retract requests that have already reached the provider.

[The testing guide](docs/TESTING.md#真实-pdf不调用付费模型) covers PostgreSQL integration, offline recovery, and real-PDF evaluation, including retrieval without model API calls. Use a separate test database and keep PDF files and generated reports outside Git.

Local acceptance covers anonymous access, upload, scoped retrieval, Source JSON/SSE, restart persistence, TTL cleanup, and offline recovery. The earlier migration evaluation measured 60.7% mean expected-page recall across 30 retrieval cases and 90 evidence quotations from three PDFs. The metric describes retrieval coverage. Generation and Judge quality have separate evaluation tasks. See the [milestone record](plans/TASKS.md#current-execution) for the latest results and any skipped checks.

## Data and deployment

- PostgreSQL stores chat context and extracted passages. Browser Web Storage retains the active session locator and language preference. The app clears its legacy local chat cache and redacts session IDs, raw request paths, and exception messages from application logs. Generated answers can send the question and relevant passages to the configured provider.
- Database retention is off by default. Enable `SESSION_RETENTION_ENABLED` only where deletion is intended. Deleting a session also removes its messages, documents, and vectors. Credential expiry leaves the stored data subject to that retention policy.
- See [local storage and recovery](docs/LOCAL_STORAGE.md) before moving any legacy SQLite/FAISS data. The offline migration tools use [separate dependencies](requirements.migration.txt).
- The current milestone is a local release candidate. Render configuration, production backups and migration, public HTTPS origins, and gateway logging require separate verification before deployment.

[Architecture](docs/ARCHITECTURE.md) · [Development](docs/DEVELOPMENT.md) · [Testing](docs/TESTING.md) · [Roadmap](plans/ROADMAP.md) · [Task log](plans/TASKS.md)

Licensed under [MIT](LICENSE). Third-party dependencies, model weights and evaluation papers retain their own licenses.
