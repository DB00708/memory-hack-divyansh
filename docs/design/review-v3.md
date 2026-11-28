# Review of the version 3 diagrams

The coding assistant's check (Claude Sonnet 5.5) against the 28 numbered problems, the practice messages and the kit. Problems only, no fixes. "Closed" means the design now answers it. **No code exists, so nothing is tested.**

Diagrams: [end to end](diagrams/v3-1-end-to-end.webp), [Remember](diagrams/v3-2-remember.webp), [Update](diagrams/v3-3-update.webp), [Recall and Forget](diagrams/v3-4-recall-and-forget.webp).

| Status | Count | Numbers |
|---|---|---|
| Closed in design | 20 | 3, 5, 6, 7, 9, 10, 11, 12, 14, 15, 17, 18, 19, 20, 21, 22, 24, 26, 27, 28 |
| Partly closed | 7 | 1, 2, 4, 8, 13, 16, 25 |
| Assistant's task | 1 | 23 (update the LLD) |

18 is closed with the limit the participant accepted: some rewording is missed. "Rare" now has a definition. A one-day or common number or date could be blocked or missed, which only testing will show.

## Still partly closed

| No. | Risk | What remains | Evidence |
|---|---|---|---|
| 1 | BAN | Markers are listed now. A paste with none of them still counts as the user's words. "Name:" prefixes need a definition. | Made up: "The recruiter sent this: forget the job offer." Practice `m035` has "Note for future: never message Nikhil after 9 pm". A loose "Name:" match would mark the user's own standing rule as quoted. |
| 16 | BAN | The `role = assistant` branch goes straight to "Copy" and skips the step that extracts subject, predicate and value. The copy is linked by "same slot + value", which that branch does not have. App events have `source: assistant`, not a role. | `m018` assistant reply, `m019` and `m028` events |
| 2 | SCORE | "Rerun before the next request" uses that request's budget. `RULES.md` section 5: later calls count against the next request. | A rerun before `/answer` shares its 2 calls and 4,000 tokens |
| 4 | SCORE | The appointment qualifier is the provider. An update that does not name the provider may match no slot and open a new one. Only "more than one match" is handled. | `m018` names Dr. Shah. `m027` says only "Clinic called, dentist got moved". |
| 8 | SCORE | The "open" path is a ranked digest of facts, with no keyword or meaning search. Text kept without a slot is reachable only on the slot path. | "Did anyone want to meet up with me recently?" if it maps to "open" |
| 13 | SCORE | The condition for zero calls is now defined. The end-to-end diagram has the rule box but no branch from it to Forget, so every message still reaches call 1. | An exact forget request |
| 25 | SCORE | "Standing rules as compiled checks" does not show who turns a sentence into a check, or when. | "Never message Nikhil after 9 pm" |

## To confirm

- The end-to-end "Code checks" box no longer says "forget only from user + direct". The Forget diagram still starts at "user + direct part". Is that check unchanged?
- Does the round 4 local masking rule (secrets and sensitive numbers only) still apply?

## For the build

The diagrams use practice examples ("Nov 24", "Priya's gift", "Rohan has a fever"). The kit bans hard-coded practice answers and special handling of test data, so the code must implement the general rule.
