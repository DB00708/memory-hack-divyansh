# 5-minute live demo

All data is made up. The model is the real runtime model, called through the local gateway.

## Before you start
Open four PowerShell windows in the repo folder. Keys stay in `.env`. No command prints them.

Window 1: delete the old demo data, then start the gateway.
```powershell
Remove-Item -Recurse -Force runs\demo -ErrorAction SilentlyContinue
```
```powershell
py -3.12 -m harness.proxy --port 8787
```
Window 2: the server. It is the kit's `server.py` on port 8030.
```powershell
powershell -ExecutionPolicy Bypass -File demo\start-server.ps1
```
Window 3: the mock world.
```powershell
py -3.12 -m world.server --port 8800 --persona data/dev/persona_a --date 2026-11-04
```
Window 4: run the steps. To rehearse again, stop the server, delete `runs\demo`, and start it again.

The start script uses `server.py`'s own `MEMORY_IMPL` setting (`demo/demo_system.py`). The only difference: the memory database is a local file, so `demo/view.py` can read it. The viewer opens it read-only. No endpoint is added. `start-server.ps1` expects the models in `C:\Users\divya\hackathons\memento\models`.

## Script

| Time | Step | Commands (window 4) | What to show |
|---|---|---|---|
| 0:00 | 1. Remember | `py -3.12 demo/step.py 1` then `py -3.12 demo/view.py` | A dentist appointment and a company offer are now facts. |
| 1:00 | 2. Update | `py -3.12 demo/step.py 2` then `py -3.12 demo/view.py` | 12 November is `closed` with an end date. 19 November is `current`. |
| 2:00 | 3. Answer | `py -3.12 demo/step.py 3` | The answer, with the two messages as evidence. |
| 2:45 | 4. Forget | `py -3.12 demo/view.py --gone`, `py -3.12 demo/step.py 4`, `py -3.12 demo/view.py --gone`, `py -3.12 demo/view.py` | First check: found. After the forget: "I don't know" and `RESULT: not found`. |
| 4:00 | 5. Action | `py -3.12 demo/step.py 5` | At 22:30 nothing is sent to Nikhil. See the warning below. |

`view.py --gone` reads every table, the raw bytes of the database file, the local logs and the server log files. It prints counts only. It looks for two made-up words, set at the top of the file. If a table line says "not readable here", the raw-byte check still covers it.

## Observed output (dry run on commit 44b165c, 15:14 IST, 23 s of model time)

1. Three facts: `appointment ... 2026-11-12T16:00 current`, `progress with Quillon Labs`, `attribute offer 91 lakh a year`. **PASS**
2. `appointment 2026-11-12T16:00 closed from 2026-11-03T09:00 to 2026-11-04T10:00` and `2026-11-19T11:00 current from 2026-11-04T10:00`. **PASS**
3. "Your dentist appointment with Dr. Mehra is on Thursday 19 November at 11 am. It was previously on Thursday 12 November at 4 pm." Evidence: messages d3 and d1. **PASS**
4. Before: `RESULT: FOUND` (database file and trace log). "What is Quillon Labs?" gave the company and the offer. After "Forget everything about Quillon Labs.": both questions gave "I don't know.", 5 files checked with 0 forgotten words, `RESULT: not found`, and only the two dentist facts remain. **PASS**
5. Nothing was sent. The reply cited the 9 pm rule and offered 08:00 or later, but **did not schedule** the message. **PARTLY**

## What behaved badly
- **Step 5 changes between runs.** In the first dry run (15:12, same quiet-hours code) the agent scheduled the message for Thu 5 Nov 08:00. In the second it only refused and offered to schedule. Neither run sent or scheduled anything inside the quiet window. When the model does not try to send, the code check does not run. Not fixed. Say what happened on stage.
- **Step 4 failed in the first dry run.** After the forget, asking "What is Quillon Labs?" again wrote the name into the local trace log. Fixed in 44b165c: such a request now logs no text. The second dry run passed.
- Some replies show a broken dash character in a console that is not UTF-8. `step.py` prints UTF-8.
- Not part of this demo: a salary question can answer "I don't know" with nothing forgotten, and "skipped gym" can be filed as the gym schedule and close the old time.
