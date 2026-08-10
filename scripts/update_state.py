import json, pathlib

WORK = pathlib.Path("work")
STATE = pathlib.Path("state/topics_used.json")

idea = json.loads((WORK / "idea.json").read_text())
history = json.loads(STATE.read_text()) if STATE.exists() else {"topics": []}
history["topics"].append(idea["topic"])
STATE.write_text(json.dumps(history, ensure_ascii=False, indent=2))
