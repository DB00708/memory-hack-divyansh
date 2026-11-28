# Participant proposal, round 1

The participant's own words, sent on 28 November 2026 during the design interview ([D10](DECISIONS.md)). Voice dictated. **Copied without corrections.** The assistant added only this introduction and the note at the end.

---

> here's my thought process here. Memento has one rule. Every fact links to the message it came from. Four kinds of input come in: a message, a question, an action, and a forward request. Each one uses at most one LLM call.
>
> Uh, Now, if we have to answer the first question which you asked me, a message arrives. What happens before the system replies? So, this is what will happen. First, we save the message as a source. We record who sent it. Then, one LLM call does two jobs. It writes the reply and it pulls out the facts. Code checks every fact. It marks each one as sad or inferred. Text that the user pasted is kept as a code. So it can never give us instruction. We save the facts. Only after the save we send the next reply. So the next question always sees what the user just asked. Does it make sense?
>
> For a question arrival, I would say to answer the second question. First, we search our facts. This step uses no elements. If we have no facts about the topic, we say I don't know right away. No LLM call here. And if we have facts, one LLM call writes the answer. It must cite the fact it used. Code checks every citation. A wrong citation gets one retry. If it fails again, we again say I don't know. The answer comes with the evidence, each fact, who said it and when.
>
> To answer your third question, uh, an action arrives, how does it use memory and the mockups?
>
> For this part, first we find the facts that the action needs. For example, the contact or the preferred time. One LLM call plans the tool call, and each value in the plan says where it comes from. Code checks the plan before anything runs. A value from pasted text is rejected. A value we only inferred needs user's yes. A missing value gets a question, not a guess. When the mock app runs, we save its result as a new source so we can remember what we did.
>
> answer your fourth question, here's how we should do it. First, we find which messages the user means. If it is unclear, we will ask. Then we delete every fact from those messages and every fact built on top of them. We delete the search entries and their vectors too. We clear the recent chat history. Then a leak scan searches every store for the forgotten text. It must find zero. The user get a receipt what we removed and the scan results. This flow uses no element.
>
> The fifth one, to answer your fifth question, a message uses one call, an action uses one call, a question uses one call or zero call. When we already know the answer is I don't know, it will be zero call. A forward request uses zero calls. A second call happens only as a retry. Search, checks, delete, and the leak scan all run in code, so every question fits inside 400 token limit.

---

## Assistant's reading of unclear words (not confirmed by the participant)

| Dictated | Read as |
|---|---|
| forward request | forget request |
| elements, element | LLM calls, LLM call |
| sad or inferred | said or inferred |
| kept as a code | kept as a quote |
| mockups | mock apps |
| 400 token limit | 4,000 token limit |
