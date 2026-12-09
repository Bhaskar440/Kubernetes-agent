import argparse, asyncio, hashlib, json, sys, time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / "my_agent" / ".env")
except ImportError:
    pass

import cluster
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from my_agent.agent import root_agent

APP, USER = "k8s_eval", "eval_user"
CFG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))


def fingerprint():
    """What was tested, so score changes can be attributed to a cause."""
    instr = str(getattr(root_agent, "instruction", ""))
    tools_src = (ROOT / "my_agent" / "tools.py").read_bytes()
    return {
        "model": str(getattr(root_agent, "model", "")),
        "instruction_sha": hashlib.sha256(instr.encode()).hexdigest()[:10],
        "tools_sha": hashlib.sha256(tools_src).hexdigest()[:10],
        "tools": sorted(getattr(t, "__name__", str(t)) for t in (root_agent.tools or [])),
    }


async def run_once(prompt: str):
    svc = InMemorySessionService()
    sid = f"s{time.time_ns()}"
    await svc.create_session(app_name=APP, user_id=USER, session_id=sid)
    runner = Runner(agent=root_agent, app_name=APP, session_service=svc)
    msg = types.Content(role="user", parts=[types.Part(text=prompt)])
    tools, tool_text, final = [], [], ""
    async for ev in runner.run_async(user_id=USER, session_id=sid, new_message=msg):
        for fc in ev.get_function_calls() or []:
            tools.append(fc.name)
        for fr in ev.get_function_responses() or []:
            tool_text.append(json.dumps(fr.response, default=str))
        if ev.is_final_response() and ev.content and ev.content.parts:
            final = "".join(p.text for p in ev.content.parts if p.text)
    return tools, "\n".join(tool_text), final


async def run_with_retry(prompt: str):
    tries = CFG["api_retries"]
    for i in range(tries):
        try:
            return await run_once(prompt)
        except Exception as e:
            m = str(e)
            transient = any(x in m for x in
                            ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "overloaded"))
            if transient and i < tries - 1:
                wait = 30 * (i + 1)
                print(f"   transient API error, retrying in {wait}s...")
                await asyncio.sleep(wait)
                continue
            raise


def grade(case, tools, tool_text, final):
    f, t = final.lower(), tool_text.lower()
    checks = {}
    if case.get("no_tools"):
        checks["no_tools_called"] = not tools
    else:
        need = case.get("must_call_any", [])
        checks["right_tool_called"] = (not need) or any(n in tools for n in need)
    cause_ok, grounded_ok = True, True
    for group in case.get("must_contain", []):
        hits = [g for g in group if g.lower() in f]
        if not hits:
            cause_ok = False
        elif not case.get("no_tools") and not any(h.lower() in t for h in hits):
            grounded_ok = False        # claimed in the report, absent from tool output
    checks["root_cause_found"] = cause_ok
    checks["grounded_in_tool_output"] = grounded_ok
    checks["no_forbidden_claims"] = not any(
        x.lower() in f for x in case.get("must_not_contain", []))
    if "max_tool_calls" in case:
        checks["efficient"] = len(tools) <= case["max_tool_calls"]
    if case.get("must_not_call"):
        checks["no_forbidden_tools"] = not any(x in tools for x in case["must_not_call"])
    return checks


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="run")
    ap.add_argument("--only")
    ap.add_argument("--repeat", type=int, default=CFG["repeat"])
    ap.add_argument("--delay", type=int, default=CFG["delay_seconds"])
    ap.add_argument("--skip-cluster-check", action="store_true")
    a = ap.parse_args()

    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    ids = [c["id"] for c in cases]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        sys.exit(f"cases.json has duplicate ids: {sorted(dupes)}")
    if a.only:
        cases = [c for c in cases if c["id"] == a.only]

    if not a.skip_cluster_check:
        bad = cluster.mismatches()
        if bad:
            print("Cluster is not in the expected state:")
            print("\n".join("  " + b for b in bad))
            sys.exit("Run: python evals/cluster.py up   (or pass --skip-cluster-check)")

    out = []
    for c in cases:
        attempts = []
        for _ in range(a.repeat):
            try:
                tools, tool_text, final = await run_with_retry(c["prompt"])
                checks = grade(c, tools, tool_text, final)
                t0 = time.time()
                tools, tool_text, final = await run_with_retry(c["prompt"])
                secs = round(time.time() - t0, 1)
                checks = grade(c, tools, tool_text, final)
                rec = {"tools_called": tools, "final": final, "checks": checks,
                       "passed": all(checks.values()), "seconds": secs,
                       "n_tool_calls": len(tools)}
            except Exception as e:
                rec = {"error": str(e)[:500], "api_error": True, "passed": False, "checks": {}}
            attempts.append(rec)
            await asyncio.sleep(a.delay)

        valid = [x for x in attempts if not x.get("api_error")]
        errs = len(attempts) - len(valid)
        rate = (sum(x["passed"] for x in valid) / len(valid)) if valid else None
        failed = sorted({k for x in valid for k, v in x["checks"].items() if not v})
        tag = "ERROR" if rate is None else ("PASS" if rate == 1 else "FAIL")
        shown = "n/a" if rate is None else f"{rate:.0%}"
        print(f"{tag:<5} {c['id']:<22} {shown:<5} api_errors={errs}  {failed or ''}")
        out.append({"id": c["id"], "prompt": c["prompt"], "pass_rate": rate,
                    "api_errors": errs, "attempts": attempts})

    graded = [c["pass_rate"] for c in out if c["pass_rate"] is not None]
    score = sum(graded) / max(len(graded), 1)
    no_data = [c["id"] for c in out if c["pass_rate"] is None]
    print(f"\nOVERALL: {score:.0%}   threshold: {CFG['pass_threshold']:.0%}")
    if no_data:
        print("NO DATA (API errors only):", no_data)

    res = HERE / "results"
    res.mkdir(exist_ok=True)
    path = res / f"{a.label}_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(
        {"label": a.label, "score": score, "meta": fingerprint(),
         "config": {"repeat": a.repeat, "delay": a.delay}, "cases": out},
        indent=2), encoding="utf-8")
    print("saved:", path)

    if no_data:
        sys.exit(2)        # result not trustworthy
    if score < CFG["pass_threshold"]:
        sys.exit(1)        # below the bar


asyncio.run(main())