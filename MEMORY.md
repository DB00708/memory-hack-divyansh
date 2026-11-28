# MEMORY.md

**Track: Update.** The memory design is the participant's; the coding assistant wrote the code. † marks some of the assistant's unapproved choices; code comments (`model proposal, not approved`) mark more.

## 1. What I store, and what I throw away
Messages are split into parts. Code records the speaker and direct or quoted mode. A marker covers only the lines it heads; the other lines are the user's. "Name:" counts only for a known person; "Please", "Note", "PS" and "Reminder" are never speakers. Facts link to **source parts**. A fact is **stated** only if its span and value check out; answers never use **inferred** facts. Quoted text gives only appointment, deadline, event, travel and responsibility values, never plans or instructions. A contact's task or standing rule † becomes a request. Assistant turns create no facts. Irrelevant parts stay searchable text. Forget-filtered text from others is not saved, and a user repeat that unblocks nothing is removed after processing.

## 2. How it is stored
SQLite holds parts, claims, source links, entities, forget tombstones and agent writes. A slot is subject + predicate † + qualifier; claims have a status and **validity window**. Search merges FTS5 and `bge-small-en-v1.5` by reciprocal rank fusion †, or uses keywords alone.

## 3. What happens at recall time
Code picks facts by slot, or gathers them for open questions, and fits them into 3,400 tokens, keeping 600 for one repair. **Abstain gate:** code checks each cited statement against its source. If none passes, a matching-slot template or "I don't know" is returned.

## 4. How a fact changes
In one-value slots, new values **supersede** old ones, which are kept. Cancellations are marked; one-day exceptions are separate. A contact's change to a personal slot is disputed; unclear changes are held as ambiguous.

## 5. What a delete removes
Only the user's direct chat turn can ask. Lines under a marker cannot ask. Simple commands are matched by code †, even if the model call then fails; others use the model. Otherwise, if that call fails and the user's line says forget, delete, remove or "don't keep", answers mentioning the specific words after it are hidden until a rerun succeeds; nothing is deleted. **Two main scopes:** forget the change (newest version only) or the thing (every selected version).
**Cascade:** matching facts, parts stating them (including assistant copies), facts left without a source, unused entities, matching agent writes and local text-log records, including before and after text. A leak scan quarantines claims still matching.
**Filter and egress check:** keyed hashes block re-learning from others and filter search, answers, tool results, writes and replies. A later matching message, question or job logs no text. A direct restatement unblocks only its terms. Outside-app data is not deleted.

## 6. The agent
Job requests are not saved. Memory becomes no-send, busy and never-message checks. Code also checks recipients, calendar conflicts, forgotten text and repeated writes. Blocked writes get a reversible alternative or a draft. If rule compilation fails, message and calendar writes are blocked. Quiet periods from 17:00 † without a stated end last until 08:00 †.

## 7. Cost
Limits: `/message` 2 calls and 10,000 input tokens; `/answer` 2 calls and 4,000. One practice run on the final code: 1.1 calls per answer; $0.028 total.

## 8. Tools I coded with
- Claude Code with `claude-sonnet-5-5` (coding, all sessions).
- One advisor call ran on `claude-opus-5-5` at about 10:13 IST, before the advisor was disabled at 10:23 IST. It reviewed the assistant's reading of the kit rules and advised on setup. It wrote no code or memory design.
- Miro AI, used by the participant to draw design diagrams. In the participant's words: "Completely me. It is completely me. Miro AI was just making the boxes look good."
- Runtime model: `deepseek/deepseek-v4.1-flash`. Local search model: `BAAI/bge-small-en-v1.5` via fastembed.

Raw sessions are in `prompt_history/`, trimmed of tool output and personal data.

## 9. With another day
- **Known limit:** pasted text with no marker is treated as the user's. An earlier version deleted data this way in 4 of 5 real runs.
- A reworded forget the model does not recognise is not applied; a garbled forget reply can also leave the fact answerable.
- A one-day exception can be filed as a usual-schedule change. "Skipped gym" also closed the usual gym time in real runs.
- "What does the offer pay" style recall failed in one control run.
- Code enforces only supported standing-rule kinds.
- In the 9 pm demo, one run scheduled for morning; another only offered to. Neither sent in the quiet period.
- Practice scores use one set used while fixing, with the offline judge. One run on the final code scored 86.6 with no harmful action. Just before the last change (temperature 0), runs scored 86.0 and 77.9; the 77.9 run had one harmful action (a message about a cancelled dinner).
- Word-based forgetting can miss rewordings or overblock. Quarantined rows are not retried.
