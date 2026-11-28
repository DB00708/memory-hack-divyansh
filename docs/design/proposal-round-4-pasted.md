# Round 4: forget flow, what remains, local logs

Sent by the participant on 28 November 2026 in the design interview. The participant's typed words were **"for the 1st one"**, followed by **two blocks of pasted text**.

**Authorship:** asked about the pasted text, the participant replied: "i wrote them". Copied without corrections.

---

## Pasted block 1

The message: "Scrap that other opportunity."

1. The message arrives. Code splits it into parts and records the sender: the user, direct.
2. The rule checks the part. "Scrap" is not a memory command it knows, and "that other opportunity" names nothing exact. No match. Zero calls.
3. Code fetches related facts before the call. It does this for every message, because updates need the old facts to decide supersede or add. It searches by keyword and by meaning, top 20, including our own replies and standing rules. "Opportunity" finds the Zentrix offer by meaning.
4. Call 1, the normal message call. It gets the message parts and the fetched facts, with their ids. For this part, it returns a forget operation, not facts: the target words, the fact family, the people or companies, and an in or out label for each fetched fact. Each "in" quotes the request words and the fact words that match.
5. Code checks the output. Every quote must exist. Every id must be in the fetched set. Facts are never created from a forget part.
6. Code fetches again, using the target family and companies from call 1. Usually nothing new turns up, so there is no second call. If new facts turn up, call 2 labels only those. This is the rare two-call case.
7. If two offers match "that other opportunity" and the words cannot separate them, both are labelled in. The request words match both, so both go.
8. Code runs the delete: the message parts, the facts they alone support, everything built on them, attached notes like "keep it between us", and the parts that explain the change.
9. Code empties the trace write queue, then deletes everywhere, including local traces. Then it runs the leak scan, up to three passes.
10. Code writes the tombstone and the audit receipt. The API returns {"ok": true}.

## Pasted block 2

Answer 2: what remains after deletion
Three things remain, and none holds readable text. First, the tombstone: the time, the counts, and keyed hashes. The key is a server secret, so nobody can guess a hash from a list of words. Second, the filter: keyed hashes of the key words and names from the request and from the deleted facts, plus a keyed hash of the fact family. Third, a closed time window. If the forgotten fact had replaced an older fact, the older fact stays closed, and its "closed by" field points to the tombstone id, not to the deleted message.
What the filter compares. You were right: an exact-text hash cannot match a new sentence. So the filter compares parts, not sentences. Every new fact already gets a family and names at extraction. Code hashes those with the same key and compares.

* A hit is: the same family plus one shared name, or two shared key words or names.
* On a hit at write time, the new fact is not stored.
* On a hit at answer time, the fact is not served.
* A new direct statement from the user after the forget is stored, and lifts the filter. The user is the authority on their own facts.
* Limit: a paraphrase that shares no names and no family is missed. We accept that, and the leak scan is the second net.

Answer 3: local logs
Yes, the local trace store is masked, for secrets only: keys, passwords, codes, card and ID numbers. Personal facts stay readable, because the demo must show them. This store sits in the same place as the memory database, which already holds those facts, and forget cleans both. "Missing beats exposing" applies to anything that leaves the machine, or that forget cannot clean.
The four stores:

1. Operational log: ids, timings, counts, error codes. No text.
2. Memory change log: the operation, the claim id, before and after hashes, the time. No text.
3. Local trace store: full prompts, replies, tool results and errors, with secrets masked. The only store with full text.
4. Langfuse: trace structure, timings, token counts, scores, with ids in place of text.

Untagged text, like action results and errors:

* One writer writes every trace record. It refuses a record without tags.
* A tool result inherits the action's tags. The action's tags are the facts and parts the planner used.
* An error keeps only its code and class in the operational log. Its message goes to the trace store, with the tags of the request that caused it.
* Second net: the forget job searches the whole trace store for the captured names and values, tagged or not, and deletes every match.

Late records:

* The forget call's own trace never stores text. It stores ids only.
* All trace writes go through one queue. The forget job empties the queue before it deletes.
* After the delete, the writer checks each new record's tags against the tombstones. A record that names a deleted id is refused.
* The leak scan runs last, after the queue is empty.
