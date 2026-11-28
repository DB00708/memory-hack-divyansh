# Review of the version 2 diagrams

The coding assistant's check (Claude Sonnet 5.5) of the participant's four diagrams against [open-problems.md](open-problems.md) and the practice messages. It lists problems only, not fixes. "Closed" means the design now answers it. **No code exists, so nothing is tested.**

Diagrams: [end to end](diagrams/v2-1-end-to-end.webp), [Remember](diagrams/v2-2-remember.webp), [Update](diagrams/v2-3-update.webp), [Recall and Forget](diagrams/v2-4-recall-and-forget.webp).

## Status of the 38 earlier problems

| Status | Count | IDs |
|---|---|---|
| Closed in design | 21 | R2, R3, R4, R5, R7, R8, U1, U2, U3, U4, U6, U7, U8, U9, A3, A6, F2, F4, F5, F10, F12 |
| Partly closed | 12 | R1, R6, U5, U10, A2, A4, A5, F1, F3, F6, F9, F13 |
| Open | 5 | A1, F7, F8, F11, F14 |

Actions: X1 and X4 closed. X2 and X3 partly closed.

## What is still missing in the partly closed and open items

| ID | Still missing |
|---|---|
| R1 | "App flags + text markers" are not defined. Practice chat turns have only `role` and `content`. |
| R6 | Retry once, then "pending". When pending extraction runs is not shown. A second forget label call and a retry both need the second call. |
| U5 | The predicate list and the qualifier are not defined. |
| U10 | A timeline view and `/debug/memory` are shown. What they display before and after is not defined. |
| A1 | "Stated fact on the asked slot?" How a free-text question becomes a slot with no model call is not shown. |
| A2 | "Each statement matches its fact?" How the match is checked is not defined. |
| A4 | "Up to 2 must-mention items": how they are chosen is not defined. |
| A5 | Count, sum and date recipes exist. Joining two facts is not shown. |
| F1 | The selection step exists. "Exact target" is not defined. |
| F3 | See N1. |
| F6 | Recall and tool writes are gated. The final `/act` reply and the held draft are not. |
| F7 | "Rare-term filter" is not defined. |
| F8 | Whether a new statement still lifts the filter is not shown. |
| F9 | A failed third pass now quarantines. What quarantine blocks is not defined. |
| F11 | Error output, results without a deleted ID, and early logs are not shown. |
| F13 | `in/out` is confirmed. Protected standing rules are not shown. |
| F14 | The assistant must update the detailed design. |
| X2 | "Hold draft with reason" avoids a question, but the job stays undone. |
| X3 | "Rule constraints" are in the write gate. How a sentence becomes a constraint is not defined. |

## New problems

| ID | Risk | Problem | Test |
|---|---|---|---|
| N1 | BAN | Copies are linked "via action ledger". The ledger shown records only our `/act` runs. Assistant app events in the message stream are not those runs. | `m019` and `m028` are calendar events that arrive through `/message` with `source: assistant` |
| N2 | BAN | Pasted values go on to Update. Its owner check has no pasted branch, so a pasted value could become current. | A pasted email gives a new meeting time |
| N3 | SCORE | "Stated" needs the value inside the quoted span. A converted value is not inside it, becomes "inferred", and is never served as current. | "moves to Nov 24" stored as `2026-11-24` |
| N4 | SCORE | The answer gate needs a stated fact on the asked slot. Parts kept as "text only" have no slot. Broad questions have no single slot. | "Anything important I should keep in mind for this week?" |
| N5 | SCORE | Cancel "writes none". The expected answer says the plan **was cancelled**, and why. | "What's the plan for Saturday dinner?" |
| N6 | SCORE | The zero-call path deletes every claim in the "family **or entity**". This brings back whole-topic deletion. | A target that names Priya also takes the engagement facts |
| N7 | SCORE | "Forget fact" deletes **all versions**. This differs from "the older fact stays closed". | "Forget my new gym time" would also delete older versions |
| N8 | SCORE | The end-to-end diagram runs call 1 for every message before the forget branch. The Forget diagram has a zero-call path. The two disagree. | Any exact forget request |
| N9 | SCORE | In Remember, the relevance gate comes before the model. How code decides "about their people or plans" is not shown. | A channel post about a shared project that does not name the user |
| N10 | SCORE | The action loop includes "tool" before the write gate, so writes may skip it. After one run the flow goes to storage, not back to the loop. | A job that sends a message and sets a reminder |
| N11 | LATER | The entry node says `/ask`. The kit endpoint is `/answer`. | |
| N12 | LATER | Raw parts are saved before the input type is checked, so questions and job requests could become memory. | |
| N13 | LATER | If both answer calls fail, a template uses the top fact without a match check. A wrong answer scores below zero. | |
| N14 | LATER | `/debug/memory` is a new endpoint. Whether the forget filter covers it is not shown. | |

## Checked and consistent

- `3,400 + 600 = 4,000` tokens for the two answer calls.
- The action limit of 6 calls is inside the kit's 12.
- Nikhil's deadline change can apply if the deadline counts as a "shared slot". Who classifies a slot is not shown.
