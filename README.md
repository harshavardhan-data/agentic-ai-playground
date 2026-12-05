```markdown
# Data Analyst Agent

A conversational data analysis agent. Upload a CSV or connect a PostgreSQL
database, ask a question in plain English, and a master orchestrator routes it to
a specialist pipeline that writes code, runs it in an isolated sandbox, and
self-heals when its first attempt is wrong.

## How it works

The master agent (Gemini) reads the query and picks which pipeline(s) to call.
Dataframe questions go to the Python pipeline, database questions to the SQL
pipeline, and a question spanning both is split into per-source sub-questions —
each pipeline gets only its part, and the results are synthesized.

Both pipelines run the same loop:

```
Coder → Sandbox execution → Critic audit → (rejected) retry with feedback
                                          → (approved) commit to memory
```

The coder writes Python or SQL, the sandbox executes it in a separate process, and
an independent critic judges whether the code actually answered the question. On
rejection the critique feeds the next attempt (up to 4). Only critic-approved
results are saved.

## Architecture

```
User → FastAPI → MasterAgent (Gemini) ─ routes + splits cross-source queries
                        │
            ┌───────────┴───────────┐
            ▼                       ▼
    run_data_analysis        run_sql_analysis
      (scope: data)            (scope: sql)
            │                       │
     Coder→Sandbox→Critic    Coder→Sandbox→Critic
            └───── retry ≤ 4 ───────┘
                        │
                        ▼
              PostgreSQL session memory
```

**Master agent** (`agents/master_agent.py`) — Gemini chat loop; executes proposed
tool calls via the registry, feeds results back, repeats until a final answer
(max 5 turns). Fatal tool failures raise; recoverable ones return a nudge telling
the model not to repeat the same call.

**Tool registry** (`tools/registry.py`, `tools/load_tools.py`) — decorator-based
registration (`@registry.register(scope=..., input_schema=...)`). Validates args
against Pydantic schemas, injects `ToolContext`, wraps results in
`ToolExecutionResult` with a `ToolStatus` enum. `load_tools` imports all tool
modules once at startup so registration happens exactly once.

**Resource scoping** (`core/scoping.py`) — each tool gets only the
`session.sandbox_state` keys for its scope (`SCOPE_KEYS`): data tools see `df` and
`csv_path`, SQL tools see `db_ref`, `db_schema_text`, `db_context_dict`. Scoped
state is a copy, merged back on success, so scopes never leak or overwrite each
other.

**Python pipeline** (`main.py`, `agents/coder.py`, `agents/critic.py`) — profiles
the dataframe, then loops coder → sandbox → critic. Infra failures (LLM/API) raise
a fatal `PipelineException` immediately instead of burning retries; exhausted
retries raise with the full attempt trail.

**Python sandbox** (`sandboxes/code_sandbox.py`, `sandboxes/_worker_runner.py`) —
code runs in a separate process via
`subprocess.Popen([sys.executable, _worker_runner.py, in, out])`. AST check blocks
banned imports/functions before execution. State passes through temp files; timeout
uses `communicate(timeout=...)`; on POSIX the child starts in its own session
(`start_new_session=True`) so timeout can `killpg` the whole group. `sys.executable`
guarantees the child uses the same interpreter and venv as the app.

**SQL pipeline & sandbox** (`sql_main.py`, `agents/sql_coder.py`,
`agents/sql_critic.py`, `sandboxes/sql_sandbox.py`) — same loop, plus query
normalization, a `SELECT`/`WITH` prefix check, banned-keyword filter, and an
injected row limit. The real write protection is the **PostgreSQL role**: the demo
DSN uses a `SELECT`-only user (the equivalent of SQLite's `mode=ro`).

**DB introspection** (`tools/db_introspector.py`) — reads PostgreSQL
`information_schema` into a compact schema string (tables, columns, types,
nullability, PKs, FKs, row counts) for the SQL coder and critic.

**Profiling** (`tools/dataframe_tools.py`) — deterministic dataframe profiler
(counts, null %, dtypes, numeric stats, quality flags) giving the Python agents
concrete context.

**Session memory** (`core/postgres_memory.py`, `models/db_models.py`) — sessions
and turns in PostgreSQL. Each turn stores query, successful code, output, and a
summary; history is capped per session and pruned in the DB. A new dataframe
upload clears history so stale context can't poison the new dataset.

**Logging** (`core/logger.py`) — console plus a key=value file and a JSON file.

## Project structure

```
api.py                      FastAPI endpoints
main.py                     Python (pandas) self-healing pipeline
sql_main.py                 SQL self-healing pipeline
agents/                     master, python coder/critic, sql coder/critic
core/                       client, context, scoping, memory, postgres store, logger
models/                     DB models, result types, errors, LLM + tool schemas
prompts/                    master prompt + formatter
sandboxes/                  code sandbox, worker runner, sql sandbox
tools/                      registry, load_tools, analysis_tools, profiler, introspector
tests/                      pipeline, sandbox, tool, and DB tests
```

## Setup

1. **PostgreSQL** — create two databases and a read-only role:
   ```bash
   createdb agentdb    # app DB (sessions, turns)
   createdb demo       # database the agent queries
   ```
   ```sql
   CREATE USER readonly_agent WITH PASSWORD '...';
   GRANT CONNECT ON DATABASE demo TO readonly_agent;
   GRANT USAGE ON SCHEMA public TO readonly_agent;
   GRANT SELECT ON ALL TABLES IN SCHEMA public TO readonly_agent;
   ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO readonly_agent;
   ```

2. **`.env`** at the project root:
   ```
   GEMINI_API_KEY=...
   PG_DSN=postgresql+psycopg://postgres:<password>@localhost:5432/agentdb
   DEMO_PG_DSN=postgresql+psycopg://readonly_agent:<password>@localhost:5432/demo
   ```

3. **Run:**
   ```bash
   uvicorn api:app --reload
   ```

## API

```
POST /sessions                    -> {session_id}
POST /sessions/{id}/upload        multipart CSV
POST /sessions/{id}/upload-db     {"db_name": "demo"}
POST /query                       {"session_id": "...", "user_query": "..."}
```

## Demo

1. Upload a weekly sales CSV (date, region, sub_category, orders, revenue).
2. *"What's the total revenue?"* → Python pipeline aggregates.
3. *"Why is revenue low in March?"* → Python pipeline drills into region and
   category, surfacing EU/Accessories as the driver.
4. Upload the `demo` database (customers / order_items / returns).
5. *"Top 3 customers by total order value"* → SQL pipeline joins and aggregates,
   handling `NULL unit_price`.
6. *"Average order value in July?"* → the critic **rejects** the first attempt (no
   `order_id`, so "order" is undefined), the coder retries with a stated,
   defensible definition, and the critic approves — the self-heal loop on a
   genuinely ambiguous question.
7. *"Compare total orders in March from the CSV with total units in July from the
   database"* → the master splits it, calls both pipelines, and synthesizes the
   two results.

## Design decisions

- **Evidence over vibes.** The critic audits actual output, not just code, and the
  retry carries the critique forward. Nothing is committed until an independent
  pass agrees it answered the question.
- **Deterministic vs. LLM split.** Profiling, introspection, and safety checks are
  deterministic Python; the LLM only writes code/SQL and judges correctness.
- **Scope isolation.** Tools never see resources they don't own; the boundary is
  defined once in `SCOPE_KEYS`.
- **Honest failures.** Infra errors raise fatally with the real stage; exhausted
  retries raise with the full attempt trail.
- **Read-only by role, not regex.** SQL write protection is the database user's
  privileges; the keyword check is a fast first filter.

## Known limitations

- **The sandbox is not a security boundary.** It isolates execution in a separate
  process with an AST blocklist and a timeout — enough to contain buggy LLM code,
  not a determined attacker. Production would use gVisor, Firecracker microVMs, or
  a hosted sandbox (E2B / Modal).
- **Windows process-tree kill.** No process groups on Windows, so a timeout kills
  the direct child only; POSIX uses `killpg` and has no such gap.
- **One dataframe per session.** A new upload replaces the old one and clears
  history; multiple simultaneous dataframes would need an explicit namespace.
- **Turn-scoped execution state.** Variables don't persist across turns; each turn
  recomputes from `df` and session history rather than reusing stale values.
- **Single-user demo.** `session_id` isolation exists but there is no auth.
- **SQL row cap.** Results are capped by an injected `LIMIT`; the critic judges on
  the truncated result.

## Future work

- **Pluggable LLM provider** behind the same `generate_content`-with-schema contract.
- **Hosted sandbox** (`SANDBOX_PROVIDER=e2b`) for real isolation without touching
  the pipelines.
- **Deterministic diagnostic pre-pass** (z-score / segment divergence) for
  diagnostic queries, injected as coder context — deferred until real usage shows
  the LLM floundering on them.
- **Persist the master's final reply** (not only per-tool output) for replay.
- **Eval harness** — fixed question→answer set tracked across prompt/model changes.
- **Streaming** tool-call and retry events instead of one blocking response.
- **Auth + per-user session isolation.**

## Stack

Python · FastAPI · SQLAlchemy · PostgreSQL · pandas · Google Gemini
(`gemini-3.1-flash-lite`) · Pydantic · `subprocess`-based sandboxing with AST
filtering.
```

Before pushing: add `data/prime_db.db` and `storage/csvs/*.csv` to `.gitignore` (runtime artifacts), and move or delete `trial_csv.csv` at the root.