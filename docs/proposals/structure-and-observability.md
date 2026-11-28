# Proposal: project structure and observability

**Status:** model proposal. The participant then approved the structure: "I am agreeing with your proposed structure." See the [decision log](../design/DECISIONS.md) for what is approved, and the [LLD](../design/LLD.md) for later changes. Written by the coding assistant (Claude Sonnet 5.5). It covers repo layout, tests and logging. It does not propose a memory design.

## What was asked (the participant's words, voice dictated)

- "propose project structure for our repository. It should include test, and we should audit the things."
- "a well-revisioned set of observability modules as well, so that you can know what prompt is going in. Of course, with PII and what memory was spent, what was the memory earlier, what was the memory now."
- "how much input output token we are using, listening token, cached input tokens we are using, which model which we are using, what is the time to respond, what is the reasoning effort which provided"
- "the cost is automatically tracked by Infuse, but we should provide the tokens usage in order to help Iangfuse"

## How the assistant read those words (correct any that are wrong)

| Words | Read as |
|---|---|
| well-revisioned | Well versioned: every record says which schema, prompt and code version made it |
| what memory was spent | Which memories were sent in each prompt, and how many tokens they used |
| listening token | Reasoning tokens |
| Infuse, Iangfuse | Langfuse |
| with PII | Prompts can contain personal data, so mask it. **Please confirm.** |
| audit the things | A traceable record of each model call and memory change, plus one command that checks the repo |

## 1. Layout

```
memory-hack-divyansh/
  memory.py               kit entry point, stays thin and calls assistant/
  server.py               kit HTTP wrapper, unchanged
  assistant/
    llm/client.py         the only code that calls a model
    memory/               EMPTY until the participant describes the design
    agent/                the /act tool loop
  observability/
    schema.py             record types and SCHEMA_VERSION
    recorder.py           one interface for the rest of the code
    redact.py             PII and secret masking
    cost.py               token buckets and cost
    sinks/jsonl.py        local file, always available, works offline
    sinks/langfuse.py     optional exporter, off by default
    report.py             per-run summary
  tests/
    unit/                 small pieces
    contract/             the five endpoints and their response shapes
    budgets/              call and token limits for each request type
    safety/               forgotten facts stay hidden, pasted instructions are not stored
    observability/        masking, token buckets, offline behaviour
  scripts/audit.py        one command: tests, kit checker, secret and PII scan
  docs/
  requirements.txt        runtime only (goes into the Docker image)
  requirements-dev.txt    pytest and langfuse (not installed by the Dockerfile)
```

- Kit-owned parts stay as shipped: `harness/`, `world/`, `data/`, `Dockerfile`, `docker-compose.yml`, `AGENTS.md`, `CLAUDE.md`.
- There is no top-level `memory/` folder. A package with that name would be imported in place of `memory.py`.
- `scripts/audit.py` is new. The kit's two scripts stay unchanged.
- Python, because the starter is Python.
- No file names are proposed inside `assistant/memory/`. They follow the design.

## 2. One record for each model call

| Group | Fields |
|---|---|
| Identity | `schema_version`, `run_id`, `trace_id`, `endpoint`, `message_id` or request label, `call_index`, `purpose` |
| Versions | `prompt_id`, `prompt_version` (hash of the template), `git_sha` |
| Model | `model_requested`, `model_returned`, `reasoning_effort`, `temperature`, `max_tokens`, tool names |
| Content (masked) | messages sent, response, finish reason |
| Memory sent | IDs of memories in this prompt, and their estimated tokens |
| Tokens from provider | prompt, cached input, completion, reasoning, total |
| Tokens by the kit's rule | estimated input tokens (the number the 8,000 cap uses), calls and tokens left in the budget |
| Result | latency in ms, HTTP status, error, retry count, cost |

- A value the provider does not report is stored as `null`, never as 0.
- `reasoning_effort` is always sent explicitly. The kit's gateway fills in `none` when it is missing. OpenRouter's public model entry gives `high` as the default, so direct local calls would differ from evaluation.
- Streaming is refused by the gateway, so there is total latency only. There is no time to first token.

## 3. One record for each memory change

`change_id`, `trace_id`, source `message_id`, operation, item ID, `before`, `after`, reason, time.

`before` and `after` are plain JSON, so this works with any memory design. It does not choose the schema.

## 4. Langfuse

| Our record | Langfuse object |
|---|---|
| One HTTP request | trace |
| One benchmark run | session |
| One model call | generation |
| One memory change | span |

**Token buckets must not overlap** ([Langfuse docs](https://langfuse.com/docs/observability/features/token-and-cost-tracking)):

| Langfuse key | Value |
|---|---|
| `input` | prompt tokens minus cached tokens |
| `input_cached_tokens` | cached tokens |
| `output` | completion tokens minus reasoning tokens |
| `output_reasoning_tokens` | reasoning tokens |

If the provider does not report cached or reasoning tokens, omit that key and keep the full count in `input` or `output`.

**Cost is not automatic for this model.** Langfuse's built-in price file (`default-model-prices.json`, main branch, checked 2026-11-28) had 199 entries. None matched `deepseek/deepseek-v4.1-flash`, and none was a DeepSeek model.

| Option | How | Trade-off |
|---|---|---|
| A (proposed) | Send the `cost` value from OpenRouter's response as `cost_details`. Langfuse gives sent cost priority. | Uses the amount the provider reports. Missing if the response has no cost. |
| B | Add a custom model price in Langfuse, with a price for all four keys | Works without a cost field. Prices can differ by provider and can change. |

OpenRouter's public list price when checked, per million tokens: input $0.051, cached input $0.018, output $0.567.

OpenRouter's docs say full usage is included in every response. The kit's gateway passes the response body through. **Neither was tested with a real call: there is no API key in the project yet.**

## 5. Offline and safety rules

1. **Langfuse is off by default.** At evaluation only the model gateway and mock world are reachable, and the kit forbids reaching anything else.
2. The Langfuse package sits in `requirements-dev.txt` and is imported only when switched on.
3. `docker-compose.yml` passes only three variables into the container, so Langfuse settings do not reach it. Use Langfuse with `python server.py` on the laptop.
4. Do not add a self-hosted Langfuse to `compose.extra.yml`. The evaluation runs that file, so it would share the 4 CPU and 6 GB limit.
5. A logging failure must never fail or slow a request noticeably. Export runs in the background.
6. Masking runs before anything is written or exported. Raw capture needs a separate local-only switch and never goes to Langfuse.
7. Pattern masking can catch emails, phone numbers, keys and ID numbers. It will miss some names and sensitive facts. Use only the kit's practice data.
8. Logs stay in `runs/`, which git ignores.

## 6. Open design question (the participant decides)

The audit log keeps `before` and `after` values. The kit says a deleted fact must never appear again, and its judge reads the `trace` returned by `/answer` and `/act`.

- The assistant proposes one logging rule: the returned `trace` holds IDs and counts, never raw prompts or before and after values.
- **Not proposed, participant's design:** what happens to stored log records when the user says "forget X"?

## 7. Tests

| Folder | What it proves |
|---|---|
| contract | Each endpoint returns the shape in `SPEC.md`, including on an empty memory |
| budgets | Calls and tokens stay inside each limit, run through the kit's gateway in mock mode |
| safety | The kit's two hard rules, using made-up data. These fail until the design handles them. |
| observability | Masking works, cached and reasoning tokens are not counted twice, `null` stays `null`, and everything works with no network and with Langfuse off |
| unit | Each module on its own |

## 8. Build order after approval

1. Model client and call records, so every later call is logged from the start.
2. Local file output and the run summary.
3. Contract, budget and observability tests, plus the audit command.
4. Memory change records, connected once the memory design exists.
5. Langfuse exporter last. The demo and score work without it.
