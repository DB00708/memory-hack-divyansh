# Participant proposal, round 2: forget

The participant's own words, sent on 28 November 2026 in reply to five questions in the design interview ([D10](DECISIONS.md)). Voice dictated. **Copied without corrections.** The assistant added only this introduction and the note at the end.

---

> For the first question, I would say a rule recognizes the pattern. Forgot what I told you about X matches, and X is the job offer that cost zero model points. Don't keep that alias adds this to the whole topic and in every story. If no rule had matched the messages, one element called would return format and the target that is one call. A forget request never goes to the end instruction so it creates no new faults.
>
> For the second question, when the generic message arrived, we stored its fact with the predicate, received job offer, and the entity generics. Now we search three ways. All in code. First with predicate, then second by keyword and vector search, and third by entity. Once we find generics, we collect every fact and message part about that offer, such as salary or joining date. We also search our own replies because the assistant may have repeated the offer.
>
>
>  For the third one, what exactly is deleted? We delete the message parts about the offer and the facts they support. We delete everything built on those facts, such as a profile sentence like consider your move to Zentrix. We delete the search entries, the vectors, the caches, and the recent chat history used in the prompt. Our own replies that mention the offer are edited to old logs. Our logs never store text, only IDs, hashes, or counts. So there is nothing in them to click. The new request is not stored as text. We keep only a tombstone. The time, the count, and hashes, so the same text is never learned again. Then a leak scan searches everything left for the address, the offer values, and anything closely email. It must find zero. And user should get a receipt, remove 4 facts to messages part, leak scan 0 hit.
>
>
> Well, if you are unsure what it refers to, what happens when nobody can answer? Uh, for this one, I would say, as nobody can answer uh, during the test, we never ask. We delete every candidate on that topic above a low threshold. If there were two job offers, both go. The receipt list what was removed. The trade-off is clear. A leak cost top 3 eligibility. Deleting a little too much on one topic cost at most one answer.
>
> Now comes the fifth question. Will I forward the gym change without losing skipped gym? For that, the earlier message was skip gym today, follow from next week. Gym moves to 7 a.m. When it arrived, we split it into two parts. We stored one fact for each part. Part 1 skip gym today, part 2 gym time is 7 a.m. from next week, which replaced the old gym time. Forget the gym change, targets a change so it matches only part 2. We delete that fact and redact that part of the message. Part 1 stays because the change is forgotten. The old gym time becomes current again. So did I skip gym today still gets yes.

---

## Assistant's reading of unclear words (not confirmed by the participant)

| Dictated | Read as |
|---|---|
| zero model points | zero model calls |
| Don't keep that alias adds this to the whole topic and in every story | "Don't keep that anywhere" widens this to the whole topic and every store |
| one element called would return format and the target | one LLM call would return "forget" and the target |
| goes to the end instruction, new faults | goes to fact extraction, new facts |
| generic, generics | Zentrix |
| edited to old logs | unclear. Possibly "edited too", then a new sentence about old logs |
| nothing in them to click | nothing in them to leak |
| for the address, ... anything closely email | unclear. Possibly "for the name, ... anything closely similar" |
| Will I forward the gym change | How will I forget the gym change |
| follow from next week | from next week |
| Part 1 stays because the change is forgotten | unclear. Possibly "stays; only the change is forgotten" |

The participant said "7 a.m." The practice message says **7 pm** (evenings).
