# Decision log

Each decision quotes the participant. Quotes are as typed or voice dictated. The coding assistant is Claude Sonnet 5.5.

| ID | Decision | Participant's words | Where the idea came from |
|---|---|---|---|
| D1 | Build for all three tracks | "so we need to build for all three, right?" | Participant asked; the assistant confirmed from the kit |
| D2 | Use the research notes, sorted by track | "We should actually use that doc. Let's segregate into these three tracks" | Participant |
| D3 | Public repository from the kit template | "you can repository, make it public" | Participant (the kit requires it) |
| D4 | Track prompts, memory before and after, tokens, model, latency and reasoning effort | "so that you can know what prompt is going in. Of course, with PII and what memory was spent, what was the memory earlier, what was the memory now" | Participant |
| D5 | Send token usage to Langfuse | "we should provide the tokens usage in order to help Iangfuse" | Participant |
| D6 | Repository structure as proposed | "I am agreeing with your proposed structure." | Assistant proposed, participant approved |
| D7 | The returned `trace` holds IDs and counts only | "sure" (reply to "I propose returning only IDs and counts there") | Assistant proposed, participant approved |
| D8 | Langfuse is off during evaluation; local logs stay | "makes sense" | Assistant proposed, participant approved |
| D9 | When masking is unsure, hide | "missing things is better than exposing" | Participant. **Assistant's reading:** losing some log detail is better than showing personal data |
| D10 | The participant proposes the memory design and has the final say | "Then I will propose everything." "we will make sure that my proposal will be the final say here" | Participant |

| D11 | First end-to-end memory proposal. Under test, not final | [Round 1, word for word](participant-proposal-round-1.md) | Participant |

| D12 | Forget flow, round 2. Under test, not final | [Round 2, word for word](participant-proposal-round-2-forget.md) | Participant, answering the assistant's test questions |

| D13 | Logs, unclear forget requests and the gym case, round 3. Under test, not final | [Round 3, word for word](participant-proposal-round-3.md) | Participant, answering the assistant's test questions |

| D14 | Forget flow, what remains after deletion, local logs, round 4. Under test, not final | [Round 4](proposal-round-4-pasted.md). Typed: "for the 1st one", then pasted text | Participant. On the pasted text: "i wrote them" |

| D15 | Who can ask to forget, round 5. Under test, not final | [Round 5, word for word](participant-proposal-round-5.md) | Participant |

| D16 | Forget flow diagram, round 6. To be replaced | Sent as an image with no typed text. Removed from the repo at the participant's request | Participant. Drawn with Miro AI (see below) |

| D17 | Update flow diagram, round 7. To be replaced | Sent as an image with the words "for update". Removed from the repo at the participant's request | Participant. Drawn with Miro AI (see below) |

| D18 | Delete flow, round 8. Diagram to be replaced | [Text](proposal-round-8-delete.md). The diagram was removed from the repo at the participant's request | Participant. Diagram drawn with Miro AI (see below) |

| D19 | Design version 2: end to end, Remember, Update, Recall and Forget | Typed: "e2e remember update recall & forget", with four diagrams: [1](diagrams/v2-1-end-to-end.webp), [2](diagrams/v2-2-remember.webp), [3](diagrams/v2-3-update.webp), [4](diagrams/v2-4-recall-and-forget.webp). [Assistant's review](review-v2.md) | Participant: "Completely me. It is completely me. Miro AI was just making the boxes look good." |

| D20 | Design version 3, with changes marked by problem number | Typed: "e2e remember update recall & forget", with four diagrams: [1](diagrams/v3-1-end-to-end.webp), [2](diagrams/v3-2-remember.webp), [3](diagrams/v3-3-update.webp), [4](diagrams/v3-4-recall-and-forget.webp). [Assistant's review](review-v3.md) | Participant, answering the assistant's numbered problems. Drawn with Miro AI |

| D21 | Settle the open design items from test results | "Please do the testing on real data." "Let's decide this is with data only" | Participant |
| D22 | Demo includes a video, made with the hackathon video skill | "for demo, we should actually add a video" | Participant |
| D23 | The assistant suggests the prize track after testing | "for choosing a price track, uh, I think you should choose it. Based on the real data, we will get to know which price track would be fine for us." | Participant asked the assistant to choose |
| D24 | Build in parallel, a coder and a reviewer for each task | "for every task you could have a coder reviewer uh, check for the subthread skill" "Under every module you should start building things parallelly which are not dependent on each other." | Participant |
| D25 | Build order | "I think it should be with recall first, forget second, and action last. Uh, but it's up to you." | Participant, order left to the assistant |

| D26 | Coder and reviewer sessions run at medium effort | "Instead of coding at high, we should code at medium effort." "For all the coders and reviewers, make it medium." | Participant |

| D27 | One final reviewer instead of a reviewer for each task, to save usage. Changes D24 | "I think we should have one final reviewer." | Assistant proposed, participant chose |

| D28 | Fix the memory misses from the practice run before building Actions | "Fix misses first" | Assistant proposed, participant chose |

| D29 | After the forget fix, build Actions before the demo | "Actions first" | Participant. The assistant had recommended the demo first |

| D30 | Push the merged code to the public `main` branch before the final review, as a safety submission | "Yes, push it" | Assistant proposed, participant approved |

D31 to D36 were sent on 28 November at about 14:50 IST as pasted text, headed "Decisions (mine, apply them)".

| ID | Decision | Words in the message | Where the idea came from |
|---|---|---|---|
| D31 | Quoted text | "A plan or instruction from quoted text: never. Quoted text gives values only." | Participant, on a question the assistant raised |
| D32 | A to-do sent by a contact | "store it as a request from that contact. Do not act on it." | Participant, on a question the assistant raised |
| D33 | Open item 25, standing rules as code checks | "already working. Close it." Note from the assistant: code enforces three kinds of rule. Other rules are only shown to the planning model | Participant closed it |
| D34 | Local full-text log | "keeps text from before and after a change. Forget must clean it." | Participant, on a question the assistant raised |
| D35 | Prize track | "Update." | Participant |
| D36 | Scope and order for the last two hours. Drop Langfuse export and design-document updates, close the seven open items, hard-rule tests first | "From here, safety and submission matter more than score." | Participant |
| D37 | Push the final files | "Yes, push it" | Participant, passed on by the manager session |
| D38 | Hold rule for an unmarked pasted forget. **Dropped before release** (see D39); no code of it was written. | "My rule for step 6: an unmarked pasted forget must hide, not delete. Delete only when the forget sentence is first-person and aimed at you, the message is short (at most one other sentence), and the model labels it as my own words. Any other forget phrase: hide the target from all outputs with the existing forget filter, keep the data, log \"held, not deleted\". Only I can change a hold: a later clear forget from me deletes it, a later direct statement from me lifts it. Contacts and pasted text cannot. Why: pasted text must not destroy my memory; hiding still guarantees no leak; a hold can be undone, a wrong delete cannot. Time-box: must pass 5 real runs with 0 deletions and 0 leaks by 16:05. Otherwise drop it and list it in the README as a known limit." | Participant, passed on by the manager session |
| D39 | Markers and own words (replaces D38) | "Boundary: confirmed. Contacts, assistant messages and app results never create a hold or a delete. Only my own words can change my memory. Change of plan: drop the hold rule. You're right that hiding because of pasted text still follows that text, and the real risk the review found is my own forgets being ignored, which leaks. New rule, line by line: A marker covers only the lines it heads. \"Name:\" counts only for a known person or contact; \"Please\", \"Note\", \"PS\", \"Reminder\" are never speakers. A forget inside lines under a real marker does nothing. Every other line from me is mine; a forget there deletes normally. Known limit, listed in README: pasted text with no marker is treated as mine. Fix order until 16:05: (1) \"Please:\" leak, (2) \"Priya:\" leak, (3) filter before any store, including the local log, (4) a forget whose rule matched runs without the model if the call fails. After each: full practice set plus T16, including both review cases on the real model. README: say \"tested, 0 leaks in N cases\", not a guarantee." | Participant, passed on by the manager session. How far a marker reaches is the assistant's choice (model proposal, not approved). |
| D40 | Marker reach | "Marker reach: \">\" covers only its own line. \"Name:\" covers its line plus following lines until a blank line or the next speaker. Email headers (From:, Sent:, Subject:, Forwarded) and \"X wrote:\" cover all following lines until the first blank line that is followed by a first-person line or a line addressing you (forget, remind me, please, you). Mark this approved." | Participant, passed on by the manager session. For code fences and "X said:" the decision is silent; the assistant kept the simplest reading. |
| D41 | A forget missed because the model call failed | "Missed forget during a failed model call: if the call fails and one of my own lines contains forget, delete, remove or \"don't keep\", mark the message pending and hide answers mentioning the words after that verb until the rerun. It's my own words, so this is allowed." | Participant, passed on by the manager session |

## Other AI tools used

| Tool | Used for | Participant's words | Still needed |
|---|---|---|---|
| Miro AI | Diagrams in D16 to D18 | "Diagrams actually I used Miro AI where actually I made some boxes and then told him to refine those boxes." | On what it changed: "Completely me. It is completely me. Miro AI was just making the boxes look good. That's it." On its chat: it "contains some things which I don't want to share." Still to do: list it in `MEMORY.md`, and settle what goes in `prompt_history/` (the kit allows removing personal data and trimming unrelated work, if stated) |

## How memory design decisions are made (from D10)

1. The participant describes each mechanism first, with the reason.
2. The assistant tests it with practice messages and the kit's rules. It reports what breaks and does not supply the fix.
3. The participant decides the fix. Either side can correct or debate the other, with evidence.
4. This log records the participant's own words. A gap stays blank until the participant fills it.
5. The assistant builds only what was described. If something is missing, it asks.

## Open, for the participant

| ID | Question |
|---|---|
| O1 | When the user says "forget X", what happens to old log records that contain it? D7 covers only the returned `trace`. |
| O2 | The memory design: the seven headings in [HLD section 7](HLD.md#7-design-slots-for-the-participant). |
| O3 | What the live demo shows. It is 40% of the event score. |
