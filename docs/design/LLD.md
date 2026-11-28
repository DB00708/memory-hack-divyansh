# Low-level design: platform

**Status:** model proposal, not approved, except where a [decision](DECISIONS.md) says otherwise. Written by the coding assistant (Claude Sonnet 5.5). No code exists yet. **This document does not design memory.** The inside of `assistant/memory/` and the agent's decision rules come from [HLD section 7](HLD.md#7-design-slots-for-the-participant).

## 1. Files

| File | Responsibility |
|---|---|
| `memory.py` | `MemorySystem` with the four kit methods. Opens a request context, calls `assistant/`, builds the safe `trace` |
| `assistant/context.py` | Per-request state, held in a `contextvars.ContextVar` |
| `assistant/config.py` | Reads environment settings once |
| `assistant/llm/client.py` | `chat()`: budget check, HTTP call, usage parsing, record |
| `assistant/llm/limits.py` | Limit table and token estimate |
| `assistant/llm/prompts.py` | `PromptRef`: prompt ID and template hash |
| `assistant/memory/` | Participant design |
| `assistant/agent/tools.py` | Lists and calls world tools over plain HTTP, records each call |
| `assistant/agent/policy.py` | Participant design |
| `observability/schema.py` | Record types, `SCHEMA_VERSION = "1.0"` |
| `observability/recorder.py` | Entry point for all records. Never raises |
| `observability/redact.py` | Masking |
| `observability/cost.py` | Langfuse token buckets and cost |
| `observability/sinks/jsonl.py` | Local log |
| `observability/sinks/langfuse.py` | Optional export |
| `observability/report.py` | Run summary from the local log |
| `scripts/audit.py` | One command for all checks |

`server.py` stays unchanged.

## 2. Settings

| Name | Default | Set by | Use |
|---|---|---|---|
| `OPENAI_BASE_URL` | OpenRouter | Kit, evaluation | Model gateway |
| `OPENAI_API_KEY` | empty | Participant, evaluation | Model key |
| `MODEL` | `deepseek/deepseek-v4.1-flash` | Kit | Runtime model |
| `OPENROUTER_API_KEY` | none | Participant | Only for the local gateway and local LLM judge |
| `OBS_ENABLED` | `1` | Us | Turn records on or off |
| `OBS_DIR` | `runs/obs` | Us | Local log folder |
| `OBS_CONTENT` | `masked` | Us | `masked` or `none`. There is no raw setting in version 1 |
| `OBS_LANGFUSE` | `0` | Us | `1` turns export on |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` | none | Participant, `.env` | Export target |

Export needs `OBS_LANGFUSE=1` **and** all three Langfuse settings. Keys alone do not turn it on. `server.py` already loads `.env`.

Version 1 drops the raw-content switch mentioned in the earlier proposal, because of D9.

## 3. Request context

```python
@dataclass
class RequestContext:
    endpoint: Literal["message", "answer", "act"]
    label: str              # message ID, or a generated ID for answer and act
    run_id: str             # new on every reset()
    trace_id: str
    deadline: float         # monotonic clock
    calls: int = 0
    input_tokens: int = 0   # kit estimate
    steps: list = field(default_factory=list)   # source of the safe trace
```

`with request(endpoint, label):` sets the context, writes one request record at the end, and resets it. A model call outside a context is an error.

## 4. Limits

| Endpoint | Calls | Input tokens | Time |
|---|---|---|---|
| `message` | 2 | 10,000 | 30 s |
| `answer` | 2 | 4,000 | 30 s |
| `act` | 12 | 60,000 | 90 s |
| every call | | 8,000 | |

- The estimate reuses the kit's own functions, `harness.proxy.billable_text` and `harness.common.approx_tokens`. Our number then matches the gateway's rule. The Docker image contains `harness/`.
- Before a call: if it would break a limit, raise `BudgetExceeded` and send nothing.
- An attempt counts once it is sent, even if it fails.
- The 20-minute total for all messages and the 30-minute run limit are outside one request. The run summary reports the time used.

## 5. Model client

```python
def chat(messages: list[dict], *, purpose: str, prompt: PromptRef,
         memory_refs: Sequence[MemoryRef] = (), tools: list[dict] | None = None,
         max_tokens: int = 500, temperature: float = 0.2,
         reasoning_effort: str = "none") -> LLMResult
```

| Type | Fields |
|---|---|
| `MemoryRef` | `id`, `estimated_tokens` |
| `PromptRef` | `id`, `version` (first 12 characters of the SHA-256 of the template) |
| `Usage` | `prompt`, `cached`, `completion`, `reasoning`, `total`, `cost_usd`. Each can be `None` |
| `LLMResult` | `content`, `tool_calls`, `finish_reason`, `usage`, `latency_ms`, `model_returned` |

- Sends `reasoning: {"effort": ...}` on every call, so laptop and evaluation match. The gateway forwards this field.
- Uses the standard library for HTTP, so no model SDK is needed.
- Timeout: the smaller of 25 s and the time left minus 3 s. If no time is left, it raises before sending. These two numbers are proposals.
- **No automatic retry**, because each attempt spends the call budget. The caller can retry.
- Errors: `BudgetExceeded`, `ModelTimeout`, `ModelHTTPError(status, masked_body)`, `ModelResponseError` for a reply with no `choices`. An empty reply is returned with its `finish_reason`.
- Every attempt writes a record, including refused and failed ones.

## 6. Observability

### 6.1 Records

All records share `schema_version`, `record_type`, `ts`, `run_id`, `trace_id`, `git_sha`.

| `record_type` | Fields |
|---|---|
| `request` | `endpoint`, `label`, `ok`, `error`, `latency_ms`, `calls`, `estimated_input_tokens`, `cost_usd` |
| `llm_call` | `call_index`, `purpose`, `prompt_id`, `prompt_version`, `model_requested`, `model_returned`, `reasoning_effort`, `temperature`, `max_tokens`, `tool_names`, `input`, `output`, `finish_reason`, `memory_refs`, `usage`, `estimated_input_tokens`, `calls_left`, `tokens_left`, `latency_ms`, `status`, `error` |
| `memory_change` | `change_id`, `source_message_id`, `operation`, `item_id`, `before`, `after`, `reason` |
| `tool_call` | `tool`, `args`, `ok`, `result_size`, `latency_ms`, `error` |

`operation`, `before`, `after` and `reason` are free-form. The memory design defines their meaning. `git_sha` is read from `.git` files if present, else `unknown`. The Docker image has no `.git` folder.

```python
recorder.llm_call(rec)
recorder.memory_change(operation=..., item_id=..., source_message_id=...,
                       before=..., after=..., reason=...)
recorder.tool_call(rec)
```

The recorder masks, then passes the record to each sink. It catches every error, counts it, and prints one warning.

### 6.2 Masking

It runs on every free-text value, including nested values, tool arguments and error text. In this order:

| Order | Finds | Becomes |
|---|---|---|
| 1 | The exact value of any environment setting whose name has `KEY`, `SECRET` or `TOKEN` | `[SECRET]` |
| 2 | Key shapes (`sk-...`, `pk-...`, bearer headers, private key blocks) | `[SECRET]` |
| 3 | Email addresses | `[EMAIL]` |
| 4 | Web links with a query string or user details | `[URL]` |
| 5 | Phone numbers, and digit runs of 6 or more (spaces and hyphens allowed) | `[NUMBER]` |

- ISO dates and times stay, because debugging memory updates needs them. They are set aside before rule 5.
- IDs created by the system, such as message IDs, and numeric measures are not changed.
- If masking raises an error, the whole value becomes `[DROPPED]`. Raw text is never the fallback (D9).
- With `OBS_CONTENT=none`, `input`, `output`, `args`, `before`, `after`, `reason` and `error` are dropped.
- **Known gap:** patterns do not find names or sensitive facts in normal sentences. Under D9, use `OBS_CONTENT=none` for anything other than the kit's practice data.

### 6.3 Safe `trace` (D7)

`/answer` and `/act` return only these keys for each step:

```json
{"step": 1, "kind": "llm_call", "purpose": "answer", "memory_ids": ["..."], "tool": null,
 "input_tokens": 1200, "latency_ms": 840, "ok": true}
```

It is built from an allow-list. No prompts, replies, tool arguments, or `before` and `after` values. `purpose` and `tool` are fixed names from our code and the tool list. Memory IDs must not contain text taken from a memory. `evidence` is separate, and the memory design fills it.

### 6.4 Local log

One file for each run: `runs/obs/<run_id>.jsonl`, one JSON record on each line, written under a lock. Git and Docker ignore `runs/`. What "forget" does to these files is open question O1.

### 6.5 Report

`python -m observability.report runs/obs/<run_id>.jsonl` shows, for each endpoint and for the run: calls, tokens by type, cost, latency (middle value and 95th percentile), refused calls, errors and records lost. A total with missing values is marked as partial.

### 6.6 Langfuse

- The package is imported only when export is on. If the import fails, export turns off with one warning.
- Request = trace. `run_id` = session ID, set with `propagate_attributes(session_id=...)`. Model call = generation. Memory change and tool call = span.
- A generation gets `model`, masked `input` and `output`, `model_parameters`, `metadata`, `usage_details`, `cost_details`.
- Only records that already passed masking reach this sink.
- Export is batched in the background. Shutdown waits a short, fixed time.

Token buckets:

```text
cached    known  -> input_cached_tokens = cached,   input  = prompt - cached
cached    None   ->                                 input  = prompt
reasoning known  -> output_reasoning_tokens = reasoning, output = completion - reasoning
reasoning None   ->                                 output = completion
a detail larger than its total -> leave the detail out and mark the record
cost_usd  known  -> cost_details = {"total": cost_usd}
```

The SDK call names come from the Langfuse docs. They have not been run.

## 7. Agent plumbing

```python
tools = ToolClient(world["tools_url"])
tools.schemas(apps=[...])      # GET  {tools_url}?apps=a,b
tools.call(name, args)         # POST {tools_url}/<name>
```

Both respect the deadline and write a `tool_call` record. The client does not decide which apps to load, which tool to call, or whether a write is safe. Those belong to `policy.py` (S6).

## 8. Connection to the memory design

The platform needs only the four kit methods. The memory code can use:

| Platform call | Use |
|---|---|
| `llm.chat(...)` | Any model call |
| `recorder.memory_change(...)` | After each change to memory |
| `memory_refs=` | Which memories went into a prompt |
| `context.current()` | Request label and time left |

## 9. Tests

| File | Cases |
|---|---|
| `tests/contract/test_endpoints.py` | Five endpoints return the `SPEC.md` shapes. `/answer` works after `/reset` with no memory |
| `tests/budgets/test_limits.py` | Third `answer` call is refused. A 4,001-token total is refused. A call over 8,000 is refused. Our estimate equals the gateway's for the same request. A failed attempt counts |
| `tests/observability/test_redact.py` | Each pattern, nested values, ISO dates kept, error drops the value, `none` drops content |
| `tests/observability/test_cost.py` | Buckets do not overlap, `None` stays absent, detail larger than total |
| `tests/observability/test_offline.py` | No network use with Langfuse off. Keys present but switch off still means off. A broken sink does not fail a request |
| `tests/observability/test_trace.py` | A marker string placed in a prompt, tool argument and `before` value is not in the returned `trace` |
| `tests/safety/` | A forgotten fact never appears again. A pasted instruction is not stored as the user's. Marked as expected failures until the design exists |

Tests never use real keys: the test setup removes them from the environment and forces Langfuse off.

## 10. Audit command

`python scripts/audit.py` stops with an error if any step fails:

1. `pytest`
2. The kit checker, `scripts/check_submission.py .`
3. Kit-owned files match their checksums
4. Search tracked and staged files for keys
5. Search them for email addresses and phone numbers, except the kit's `data/` and its own docs
6. Search for private terms listed in a local file that git ignores
7. Check that `.env` and `runs/` are not tracked

The kit checker fails on a missing `prompt_history/` export until one is added. Session exports must be cleaned of personal data before they are committed.

## 11. Dependencies

- `requirements.txt`: runtime only. The platform needs none. The memory design may add some.
- `requirements-dev.txt`: `pytest`, `langfuse`. The Dockerfile does not install it.
- Docker uses Python 3.12. The local `venv` uses 3.11.5, and the kit needs 3.10 or newer.

## 12. Build order

| Step | Builds | Done when | Needs the design? |
|---|---|---|---|
| 1 | Config, context, limits, model client, record types | Budget tests pass on the mock gateway | No |
| 2 | Recorder, masking, safe trace, local log | Observability tests pass offline | No |
| 3 | Thin `memory.py`, contract tests, audit command, first Docker build | Container answers all five endpoints | No |
| 4 | Report, Langfuse export | One test run shows up with correct token buckets | No. Needs a model key |
| 5 | Memory | Practice score goes up from the starter's | **Yes: S1 to S5, S7** |
| 6 | Agent | Practice actions run without harmful results | **Yes: S6** |
| 7 | Demo | Runs live from start to end | O3 |

If time is short, Langfuse is the first thing to drop.
