# MEMORY.md

**Track: Update.** The memory design is the participant's. The coding assistant wrote the code. Items marked † are the assistant's own choices (`model proposal, not approved` in the code, or an unapproved detail added late). They are not part of the participant's design. The code comments mark more of them.

## 1. What I store, and what I throw away
Each message is split into parts, which are saved before any model call (new text from others that the forget filter blocks is not saved). Code sets **who said it** (`said_by`) and whether the text is **direct or quoted** (the model may only downgrade to quoted). Facts are claims linked to their **source parts**. A claim is **stated** only if its quoted span is in the part and the value checks out; otherwise it is **inferred**, and answers never use it.
- Quoted or pasted text gives values only (participant: "A plan or instruction from quoted text: never. Quoted text gives values only."). Code limits it to appointment, deadline, event, travel and responsibility.
- A contact's to-do (participant: "A to-do sent by a contact: store it as a request from that contact. Do not act on it."). Code changes a contact's task or standing rule † to a request; the source part records the sender.
- Assistant turns are saved as text and linked as copies to a matching earlier fact. They create no fact.
- Parts judged not relevant stay as searchable text with no facts. Quoted text is still saved as text.

## 2. How it is stored
SQLite: parts, claims, supports (claim to part, `root` or `copy`), entities, tombstones, and a list of agent writes. A claim's slot is subject + predicate + qualifier. It has a status (current, closed, cancelled, disputed, ambiguous, quarantined), `valid_from`, `valid_to`, `observed_at`, span, reason and family. The predicate list, and which slots hold one value or many, are †. Search is FTS5 keyword plus `bge-small-en-v1.5` vectors, merged by reciprocal rank fusion †, with keyword search alone as fallback. The database is in memory (the demo uses a file).

## 3. What happens at recall time
Code maps the question to slots by words and names. If a slot matches, its facts are used; otherwise facts are gathered for the open question. Linked entities are joined, each line is labelled (current, previous, cancelled, disputed, unconfirmed, one-day, or a later start), and lines are fitted into 3,400 tokens, with 600 kept for one repair. The model returns statements that cite lines. **Abstain gate:** code checks each statement's subject, predicate and value against the cited fact (for saved text, the value must be in it). Failed statements get one repair or are dropped. With nothing left, a template answer is used only if the top fact matches the asked slot; otherwise "I don't know."

## 4. How a fact changes
In a one-value slot a new value **supersedes** the old one: versions are ordered by start date, and each closes where the next starts (**validity windows**). Old values are kept. A cancellation marks the entry cancelled. A one-day exception is a separate claim. A contact cannot change the user's personal slot; it becomes a dispute. If code cannot tell which entry a change belongs to, it holds it as ambiguous.

## 5. What a delete removes
Only the user's own direct chat turn can ask to forget. A simple command is matched by code † with no model call; other wording relies on the extraction call. **Two main scopes:** "forget the change" removes the newest version of the slot and keeps older ones; "forget the thing" removes every version of the selected facts. A named person or company takes the facts about it (standing rules are kept); "X's thing" takes only that thing.
**Cascade:** the matching claims; parts that state them, from any sender, including assistant copies; facts left with no root source; unused entities; matching stored agent writes; and matching local text-log records, which also hold before and after text (participant: "The local full-text log keeps text from before and after a change. Forget must clean it."). Operational and change logs hold no text. A leak scan makes up to 3 passes; claims still matching are quarantined.
**Filter and egress check:** a tombstone keeps keyed hashes, not words. It blocks re-learning from others and filters search, answers, tool results, write arguments and agent replies. If a later question or job matches it, that request writes no text to the local log. If the user states something again directly, only those terms are unblocked. Data already in the outside apps is not deleted.

## 6. The agent
The job request is not saved as memory. One call turns memory lines into three kinds of check: no-send time window, busy time, and never-message. The planner (up to 8 turns) reads tools and memory. Code checks writes: exact recipients (replies may go to people already on an email thread), those three rules, calendar conflicts, forgotten text, and no repeated write. A blocked write is swapped for a reversible one where one exists (a scheduled send or a tentative reply), or kept as a draft with the reason. If the rules cannot be compiled, message and calendar writes are blocked. A quiet period starting 17:00 or later † with no stated end lasts until 08:00 †.

## 7. Cost
`/message`: at most 2 calls and 10,000 input tokens; none for a code-matched forget, a person record or assistant-only turns (unless an earlier failed extraction is waiting). `/answer`: at most 2 calls within 4,000 tokens. One practice run (43 messages, 20 questions, 8 actions): 41 calls for messages, 1.2 calls and 1,262 tokens per answer, 28,832 tokens per action, $0.030 in total.

## 8. Tools I coded with
- Claude Code with `claude-sonnet-5-5` (coding, all sessions).
- One advisor call ran on `claude-opus-5-5` at about 10:13 IST, before the advisor was disabled at 10:23 IST. It reviewed the assistant's reading of the kit rules and advised on setup. It wrote no code or memory design.
- Miro AI, used by the participant to draw design diagrams. In the participant's words: "Completely me. It is completely me. Miro AI was just making the boxes look good."
- Runtime model: `deepseek/deepseek-v4.1-flash`. Local search model: `BAAI/bge-small-en-v1.5` via fastembed.

Raw sessions are in `prompt_history/`, trimmed of tool output and personal data.

## 9. With another day
- **Fix first:** a pasted forget request with no marker deleted data in 4 of 5 real-model runs. With no marker, code treats it as the user's own words.
- A one-day exception can be filed as a change to the usual schedule. In real runs, "skipped gym" was also filed in the gym schedule and closed the usual time.
- In one control run with nothing forgotten, "what does the offer pay" style recall got "I don't know".
- Code enforces only the supported kinds of standing rule. Others depend on the model.
- In the demo's 9 pm job, one run scheduled the message for the morning; another only offered to. Neither sent inside the quiet period.
- Practice scores come from one practice set used while fixing, with the offline judge. The last one, 86.5, was measured before the last two fixes.
- Forget matching is word-based: it can miss a rewording or block too much. Quarantined rows are not retried.
