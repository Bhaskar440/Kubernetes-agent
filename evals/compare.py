import json, sys
a, b = (json.load(open(p, encoding="utf-8")) for p in sys.argv[1:3])
print(f"{a['label']}: {a['score']:.0%}  ->  {b['label']}: {b['score']:.0%}\n")

ma, mb = a.get("meta", {}), b.get("meta", {})
changed = [k for k in ("model", "instruction_sha", "tools_sha", "memory_sha", "tools") if ma.get(k) != mb.get(k)]
print("changed between runs:", ", ".join(changed) if changed else "nothing (pure re-run, shows flakiness)")
if "model" in changed:
    print("WARNING: model changed, so scores are not directly comparable")
print()

ra = {c["id"]: c["pass_rate"] for c in a["cases"]}
rb = {c["id"]: c["pass_rate"] for c in b["cases"]}
regressed = False
for k in rb:
    old, new = ra.get(k), rb[k]
    if old is None or new is None:
        tag = "  (no data, not comparable)"
    elif new < old:
        tag, regressed = "  REGRESSED", True
    else:
        tag = "" if new == old else "  IMPROVED"
    print(f"{k:<22} {old} -> {new}{tag}")
sys.exit(1 if regressed else 0)