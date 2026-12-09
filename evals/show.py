import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
for c in data["cases"]:
    if c["id"] == sys.argv[2]:
        for i, a in enumerate(c["attempts"], 1):
            print(f"--- attempt {i} | passed: {a['passed']} | checks: {a['checks']}")
            print("tools called:", a.get("tools_called"))
            print("\n" + a.get("final", a.get("error", "")) + "\n")