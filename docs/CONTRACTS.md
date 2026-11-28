# Contracts for parallel build threads

Owned by the manager thread. Ask for changes under REQUESTS in your report. Do not edit these yourself.

## Read first

1. `PROBLEM.md`, `SPEC.md`, `RULES.md`
2. The frozen design: `docs/design/diagrams/v3-1-end-to-end.webp`, `v3-2-remember.webp`, `v3-3-update.webp`, `v3-4-recall-and-forget.webp` (the last one is wide: crop and enlarge it to read it)
3. `docs/design/review-v3.md` (open items) and `docs/design/DECISIONS.md` (the participant's words)
4. `assistant/contracts.py` (shared types and interfaces)
5. `docs/design/LLD.md` sections 3 to 7 (model client, limits, logs). **Where it differs from version 3 or from `contracts.py`, they win.** Masking now hides secrets and sensitive numbers only in the local trace store (round 4).

## Rules for every thread

- **Model:** Claude Sonnet 5.5 only. Do not call the advisor tool. Do not start subagents or other sessions. If an advisor tool is available to you, stop and report `BLOCKED`.
- **The memory design is the participant's.** Build what the version 3 diagrams show. The participant decided to settle open items from test results: "Let's decide this is with data only". Where the design is silent or two diagrams disagree, build the simplest thing that follows what is drawn, mark it `# model proposal, not approved: <item>`, and list it under REQUESTS.
- **No hard-coded practice data.** No names, dates, phrases or special cases from `data/dev/` in product code. Tests may use made-up data.
- **Secrets:** never open, print or commit `.env`. No real model calls in your task: use a fake client or `python -m harness.proxy --mock`.
- **Kit files stay as shipped:** `Dockerfile`, `docker-compose.yml`, `harness/`, `world/`, `data/`, `scripts/smoke_test.py`, `scripts/check_submission.py`, `AGENTS.md`, `CLAUDE.md`.
- Python 3.12 (`py -3.12`). The Docker image uses 3.12. Runtime is offline except the model gateway and mock world.
- Do not read the `research/` folder that sits outside this repo.
- Never push. Commit only on your own `task/` branch.

## File ownership

| Task | Branch | Owns |
|---|---|---|
| Manager | `main` | `assistant/contracts.py`, `assistant/__init__.py`, `assistant/app.py`, `memory.py`, `requirements.txt`, `requirements-dev.txt`, `docs/CONTRACTS.md`, `tests/contract/` |
| F1: model client and logs | `task/f1-llm-logs` | `assistant/context.py`, `assistant/config.py`, `assistant/llm/`, `observability/`, `tests/budgets/`, `tests/observability/` |
| F2: memory store and search | `task/f2-store-search` | `assistant/memory/__init__.py`, `assistant/memory/store.py`, `assistant/memory/search.py`, `build.sh`, `tests/unit/test_store.py`, `tests/unit/test_search.py` |
| M1: Remember and Update | `task/m1-remember-update` | `assistant/memory/ingest.py`, `assistant/memory/update.py`, their prompts and tests |
| M2: Recall | `task/m2-recall` | `assistant/memory/recall.py`, its prompts and tests |
| M3: Forget | `task/m3-forget` | `assistant/memory/forget.py`, `assistant/memory/guard.py`, tests |
| M4: Actions | `task/m4-actions` | `assistant/agent/`, tests |

## Module entry points

| Module | Entry point |
|---|---|
| Store | `assistant.memory.store.SqliteStore(path: str = ":memory:")` implements `contracts.Store`. Safe for use from several threads |
| Model client | `assistant.llm.client.HttpModelClient(recorder)` implements `contracts.ModelClient` |
| Logs | `observability.recorder.JsonlRecorder(base_dir)` implements `contracts.Recorder` |
| Request context | `assistant.context.request(endpoint, label)` (context manager), `assistant.context.current()`, `assistant.context.safe_trace()`, `assistant.context.new_run()` |
| Write path | `assistant.memory.ingest.handle_message(deps, message: dict) -> None` |
| Recall | `assistant.memory.recall.answer(deps, question: str) -> {"answer": str, "evidence": [{"message_id", "text"}]}` |
| Forget | `assistant.memory.forget.rule_match(deps, part) -> ForgetOp \| None`, `assistant.memory.forget.apply(deps, op) -> dict` |
| Filter | `assistant.memory.guard.ForgetGuard(store)` implements `contracts.Guard` |
| Actions | `assistant.agent.run(deps, request: str, world: dict) -> {"reply": str}` |

The returned `trace` always comes from `context.safe_trace()`: ids and counts only (decision D7).
"Now" is the timestamp of the latest message. Never use the wall clock for memory logic.

## Limits

| Endpoint | Calls | Input tokens | Time |
|---|---|---|---|
| message | 2 | 10,000 | 30 s |
| answer | 2 | 4,000 | 30 s |
| act | 12 (design uses up to 6) | 60,000 | 90 s |
| every call | | 8,000 | |
