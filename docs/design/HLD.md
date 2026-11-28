# High-level design

**Status:** draft by the coding assistant (Claude Sonnet 5.5). The repository structure and the logging rules are approved ([decision log](DECISIONS.md)). Other platform choices here are model proposals, not approved. **The memory design is the participant's and is blank.**

## 1. What the system is

A service with long-term memory for a personal assistant, plus an agent that acts on that memory. It has five endpoints: `/health`, `/reset`, `/message`, `/answer`, `/act` (`SPEC.md`).

## 2. Hard constraints from the kit

| Constraint | Value |
|---|---|
| Runtime model | `deepseek/deepseek-v4.1-flash` only, Chat Completions, through `OPENAI_BASE_URL` |
| Input per call | 8,000 estimated tokens, tool schemas included |
| `/message` | 2 calls, 10,000 tokens, 30 s. All messages together: 20 min |
| `/answer` | 2 calls, 4,000 tokens, 30 s |
| `/act` | 12 calls, 60,000 tokens, 90 s |
| Machine | 4 CPU, 6 GB, no GPU, offline except the model gateway and mock world |
| Whole run | 30 minutes |
| Never | Show a deleted fact again. Store an instruction from pasted content. |

## 3. System context

```mermaid
flowchart LR
  H["Evaluation harness<br/>or demo client"] -->|HTTP :8000| S["server.py (kit)"]
  S --> E["memory.py<br/>thin entry point"]
  E --> M["assistant/memory<br/>PARTICIPANT DESIGN"]
  E --> A["assistant/agent<br/>tool plumbing + participant policy"]
  M --> L["assistant/llm<br/>only model caller"]
  A --> L
  A -->|only during /act| W["Mock world tools"]
  L --> G["Model gateway"] --> D["DeepSeek v4.1 Flash"]
  L --> O["observability"]
  M --> O
  A --> O
  O --> J["Local JSONL in runs/"]
  O -.->|laptop only, off by default| F["Langfuse"]
```

## 4. Components and who decides what

| Component | Does | Built by the assistant now | Decided by the participant |
|---|---|---|---|
| `memory.py` | Opens a request context and passes the call on | Yes | |
| `assistant/llm` | Model calls, budget check, usage capture | Yes | |
| `assistant/memory` | Everything about memory | No | All of it |
| `assistant/agent` | Calls world tools, enforces limits, records | Tool client and limits only | Which tools, when to write, what blocks an action |
| `observability` | Records, masking, cost, sinks | Yes | O1: old logs after "forget" |
| `tests`, `scripts/audit.py` | Checks | Yes | Expected memory behaviour |
| Demo | What the judges see | No | O3 |

## 5. Request flows

Steps marked **[design]** are blank until the participant decides them.

```mermaid
sequenceDiagram
  participant H as Harness
  participant E as memory.py
  participant M as memory [design]
  participant L as llm client
  participant O as observability
  H->>E: /message
  E->>O: open request record
  E->>M: add_message
  opt up to 2 model calls [design]
    M->>L: chat
    L->>O: model call record
  end
  M->>O: memory changes (before, after)
  E->>O: close request record
  E-->>H: ok (memory is already updated)
  H->>E: /answer
  E->>M: answer
  M->>M: select memories [design]
  M->>L: chat (4,000 tokens in total)
  L->>O: model call record, memory IDs sent
  M-->>E: answer and evidence
  E-->>H: answer, evidence, trace (IDs and counts only)
```

For `/act`, the agent gets the request, reads memory **[design]**, then loops: model call, tool call, result. The platform stops the loop at 12 calls, 60,000 tokens or the time limit. Which tools to load and when a write is safe are **[design]**.

## 6. Run modes

| Mode | How it runs | Model | Local log | Langfuse |
|---|---|---|---|---|
| Evaluation | Docker, offline | Organiser gateway | Written inside the container | Off. Its settings do not reach the container. |
| Laptop | `python server.py` + `harness.proxy` | DeepSeek, through the local gateway | Yes | Optional, with `OBS_LANGFUSE=1` |
| Tests | `pytest` + gateway in mock mode | No real calls | Temporary folder | Forced off |

## 7. Design slots for the participant

Write each in your own words, with the reason. The headings come from the kit's `MEMORY.md`.

| Slot | Question | Answer |
|---|---|---|
| S1 | What do you store, and what do you throw away? How do you separate said, inferred and pasted? | |
| S2 | How is it stored: schema and index? Why this shape? | |
| S3 | At recall: how do you select within 4,000 tokens? When do you say "I don't know"? | |
| S4 | A new fact contradicts an old one: what happens, including to derived facts? | |
| S5 | "Forget X": what is removed, including derived facts and old logs (O1)? | |
| S6 | `/act`: how are tools chosen, and what stops an action on cancelled, deleted or unconfirmed facts? | |
| S7 | How many model calls per message and per answer? | |

If a model call fails during `/answer` or `/act`, what the system returns is also part of S3 and S6.

## 8. Cross-cutting rules

- **Budgets:** the model client checks them before each call and refuses a call that would break one. It does not trim the prompt. The caller decides what to leave out.
- **Time:** each request has a deadline. A model or tool call gets only the time that is left.
- **Failure:** a logging error never fails a request. A failed `/message` is not sent again by the harness.
- **Concurrency:** the server is threaded, and the local harness can ask questions in parallel when no gateway is attached. Request state is kept per thread. Stores must be safe for parallel reads (S2).
- **Privacy:** masking runs before any write or export. When it is unsure or fails, content is hidden or dropped (D9).
- **Demo and score:** working demo 40%, memory test 30%, usefulness 20%, presentation 10%.

## 9. Fixed times on 28 November (IST)

| Time | Checkpoint |
|---|---|
| 13:00 | Scope review |
| 14:00 | Run the submission checker against the container |
| 15:30 | Demo readiness. Report any Docker problem before this. |
| 17:00 | Code freeze and submission |

## 10. Main risks

| Risk | Effect | Check |
|---|---|---|
| No model API key in `.env` yet | No real model run, and usage fields are untested | Add the key, then make one test call |
| Docker engine not running at last check | A repo that does not build scores zero on the memory test | Build early |
| Memory design not written yet | The memory test and demo depend on it | Slots S1 to S7 |
| Masking misses names or sensitive facts | Personal data in logs | Use the kit's practice data only |
| Logs keep a forgotten fact | Possible leak | O1, and D7 for `trace` |
