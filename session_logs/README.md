# Session logs

Claude Code session logs from this project's folder, for checking against the tracker and the code. Times are UTC on 28 November 2026 (IST is UTC + 5:30).

These are **cleaned copies**, not the raw files. **Kept:** the participant's messages, the assistant's replies, each tool call with its input, the time and model of each reply, and each advisor call with its model and token counts. **Removed:** tool output, advisor reply text, system attachments, hidden reasoning and images. Personal data and keys are replaced with markers. Replies repeated by a resumed or copied session appear once.

**Disclosure:** one advisor call ran on `claude-opus-5-5`, which the event does not allow. It is listed below and declared in `MEMORY.md`.

| File | Session title | First (UTC) | Last (UTC) | Rows | Reply models | Advisor calls |
|---|---|---|---|---|---|---|
| `efa0583f-551f-4664-a529-3247481ae93a.jsonl` | Hawkeye tracking verification | 04:32:49 | 06:31:39 | 225 | claude-sonnet-5-5 | claude-opus-5-5 (117,667 in, 4,887 out) |
| `cad4771e-f778-4869-8080-25b74a9be3e4.jsonl` | Hawkeye tracking verification | 06:39:12 | 11:10:48 | 1044 | claude-sonnet-5-5 | none |
| `fdf2379a-4e0b-40fd-84f7-9173b8e39b91.jsonl` | Model check before coder sessions | 08:09:53 | 08:09:55 | 2 | claude-sonnet-5-5 | none |
| `3ac0c095-ff8f-4e96-8aa1-2a3e6eedb4aa.jsonl` | Coder F1: model client, limits and logs | 08:12:27 | 08:20:36 | 53 | claude-sonnet-5-5 | none |
| `ea10cb12-f897-498d-b29b-57b2cf5a99e9.jsonl` | Coder F2: memory store and search | 08:12:36 | 08:18:50 | 39 | claude-sonnet-5-5 | none |
| `d40aa831-231b-4833-9aa4-d8545fe40337.jsonl` | Coder M12: Remember, Update and Recall | 08:12:49 | 08:52:20 | 106 | claude-sonnet-5-5 | none |
| `5a3a058a-9292-40e6-9a69-8d9e4ed22c79.jsonl` | Tracker: hackathon task status artifact | 08:25:23 | 09:54:59 | 68 | claude-sonnet-5-5 | none |
| `e31ea565-09db-4c37-9e43-33f43f497023.jsonl` | Coder M3: Forget | 08:33:21 | 09:02:34 | 53 | claude-sonnet-5-5 | none |
| `98ca7065-4a46-4fd3-a2ad-e4fce16045b7.jsonl` | Coder M4: Actions | 08:58:23 | 09:05:38 | 37 | claude-sonnet-5-5 | none |
| `55290cb7-5643-4fb5-a140-33cc9e19ae3e.jsonl` | Hard-rule tests and final decisions (T16) | 09:24:41 | 11:01:09 | 240 | claude-sonnet-5-5 | none |
| `a38bf976-49eb-4318-82ae-5c0fd5d8fd0a.jsonl` | Final review (one reviewer) | 09:54:02 | 11:07:01 | 111 | claude-sonnet-5-5 | none |
| `0aa0f3d2-63bb-4e96-998e-5698e426abae.jsonl` | Demo video (T18b) | 09:54:44 | 10:06:58 | 42 | claude-sonnet-5-5 | none |
| `49b8a660-41cb-4773-beaa-70d1517d6be9.jsonl` | Practice score fixes, no overfitting | 10:00:39 | 10:51:22 | 79 | claude-sonnet-5-5 | none |
