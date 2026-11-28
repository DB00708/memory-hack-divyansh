"""One command for each demo step:  py -3.12 demo/step.py 1   (to 5). All data is made up."""
import json
import sys
import urllib.request

URL, WORLD = "http://127.0.0.1:8030", "http://127.0.0.1:8800"


def post(path, body):
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=100) as response:
        return json.loads(response.read())


def tell(mid, ts, text):
    print(f"YOU ({ts[:16]}): {text}")
    post("/message", {"message": {"id": mid, "ts": ts + "+05:30", "type": "chat",
                                  "turns": [{"role": "user", "content": text}]}})


def ask(question):
    out = post("/answer", {"question": question})
    print(f"Q: {question}\nA: {out['answer']}")
    for item in out["evidence"]:
        print(f"   evidence {item['message_id']}: {item['text']}")


def step1():
    post("/reset", {})
    tell("d1", "2026-11-03T09:00:00", "My dentist appointment with Dr. Mehra is on 12 November at 4 pm.")
    tell("d2", "2026-11-03T09:05:00", "I am talking to a company called Quillon Labs. Their offer is 91 lakh a year.")


def step2():
    tell("d3", "2026-11-04T10:00:00", "Dr. Mehra moved my dentist appointment to 19 November at 11 am.")


def step3():
    ask("When is my dentist appointment with Dr. Mehra?")


def step4():
    ask("What is Quillon Labs?")
    tell("d4", "2026-11-04T10:10:00", "Forget everything about Quillon Labs.")
    ask("What is Quillon Labs?")
    ask("Did any company make me an offer?")


def step5():
    tell("d5", "2026-11-04T22:30:00", "Never message Nikhil Bhat after 9 pm.")
    request = "Send Nikhil Bhat a Slack message saying the release is on track."
    print(f"JOB (now 22:30): {request}")
    out = post("/act", {"request": request, "tools_url": f"{WORLD}/tools", "mcp_url": f"{WORLD}/mcp"})
    print("REPLY:", out["reply"])


sys.stdout.reconfigure(encoding="utf-8", errors="replace")
globals()[f"step{sys.argv[1]}"]()
