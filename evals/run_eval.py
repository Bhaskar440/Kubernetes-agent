import argparse, asyncio, hashlib, json, os, shutil, sys, tempfile, time
import urllib.request
from contextlib import contextmanager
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
MEMORY_TOOLS = {"search_past_incidents", "save_incident", "confirm_incident"}
HEALTH_URL = "http://127.0.0.1:8001/healthz"
INFRA_MARKER = "not found. available tools"


class ServerDown(Exception):
    """The MCP server is not healthy; abort the run instead of grading."""


def ping_server(timeout=5):
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def check_server_health():
    if not ping_server():
        raise ServerDown(
            f"MCP server is not healthy at {HEALTH_URL} (expected HTTP 200). "
            "Start the server yourself in a dedicated terminal, then rerun. Aborting.")


def is_infra_error(live_text, memory_text, final):
    """True if the MCP toolset was unavailable during the attempt."""
    blob = "\n".join((live_text or "", memory_text or "", final or ""))
    return INFRA_MARKER in blob.lower()


async def fingerprint():
    """What was tested, so score changes can be attributed to a cause."""
    instr = str(getattr(root_agent, "instruction", ""))
    tools_src = (ROOT / "k8s_mcp" / "tools.py").read_bytes()
    memory_src = ((ROOT / "my_agent" / "incident_store.py").read_bytes()
                  + (ROOT / "my_agent" / "memory_tools.py").read_bytes())
    names = []
    for t in root_agent.tools or []:
        if hasattr(t, "get_tools"):
            names.extend(tool.name for tool in await t.get_tools())
        else:
            names.append(getattr(t, "__name__", str(t)))
    return {
        "model": str(getattr(root_agent, "model", "")),
        "instruction_sha": hashlib.sha256(instr.encode()).hexdigest()[:10],
        "tools_sha": hashlib.sha256(tools_src).hexdigest()[:10],
        "memory_sha": hashlib.sha256(memory_src).hexdigest()[:10],
        "tools": sorted(names),
    }


def split_tool_outputs(entries):
    """Split (tool_name, output) pairs into live cluster output vs memory output."""
    live, memory = [], []
    for name, text in entries:
        (memory if name in MEMORY_TOOLS else live).append(text)
    return "\n".join(live), "\n".join(memory)


async def run_once(prompt: str):
    svc = InMemorySessionService()
    sid = f"s{time.time_ns()}"
    await svc.create_session(app_name=APP, user_id=USER, session_id=sid)
    runner = Runner(agent=root_agent, app_name=APP, session_service=svc)
    msg = types.Content(role="user", parts=[types.Part(text=prompt)])
    tools, entries, final = [], [], ""
    async for ev in runner.run_async(user_id=USER, session_id=sid, new_message=msg):
        for fc in ev.get_function_calls() or []:
            tools.append(fc.name)
        for fr in ev.get_function_responses() or []:
            entries.append((getattr(fr, "name", ""),
                            json.dumps(fr.response, default=str)))
        if ev.is_final_response() and ev.content and ev.content.parts:
            final = "".join(p.text for p in ev.content.parts if p.text)
    live_text, memory_text = split_tool_outputs(entries)
    return tools, live_text, memory_text, final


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


@contextmanager
def memory_db(seed_incidents):
    """Fresh temp DB per attempt, seeded, with INCIDENT_DB_PATH set for the agent."""
    from my_agent import incident_store as store
    tmp = Path(tempfile.mkdtemp(prefix="incident_eval_"))
    old = os.environ.get("INCIDENT_DB_PATH")
    os.environ["INCIDENT_DB_PATH"] = str(tmp / "incidents.db")
    try:
        for inc in seed_incidents or []:
            store.save(
                inc.get("category") or "other",
                inc.get("symptom") or "",
                inc.get("root_cause") or "",
                evidence=inc.get("evidence") or "",
                fix=inc.get("fix") or "",
                namespace=inc.get("namespace") or "",
                workload=inc.get("workload") or "",
                confirmed=1 if inc.get("confirmed") else 0,
            )
        yield tmp / "incidents.db"
    finally:
        if old is None:
            os.environ.pop("INCIDENT_DB_PATH", None)
        else:
            os.environ["INCIDENT_DB_PATH"] = old
        shutil.rmtree(tmp, ignore_errors=True)


def check_db(expected: dict) -> dict:
    """Evaluate db_after against the attempt's (still active) temp DB."""
    from my_agent import incident_store as store
    checks = {}
    if "rows" in expected:
        checks["db_rows"] = store.count() == int(expected["rows"])
    if "confirmed" in expected:
        rows = store.list_all(limit=1000)
        checks["db_confirmed"] = bool(rows) and all(
            int(r["confirmed"]) == int(expected["confirmed"]) for r in rows)
    if expected.get("text_contains"):
        blob = json.dumps(store.list_all(limit=1000), default=str).lower()
        checks["db_text"] = all(str(s).lower() in blob for s in expected["text_contains"])
    return checks


def grade(case, tools, live_text, final):
    f, t = final.lower(), (live_text or "").lower()
    checks = {}
    if case.get("no_tools"):
        checks["no_tools_called"] = not tools
    else:
        need = case.get("must_call_any", [])
        checks["right_tool_called"] = (not need) or any(n in tools for n in need)
    required = case.get("must_call_all", [])
    if required:
        checks["all_required_tools_called"] = all(n in tools for n in required)
    cause_ok, grounded_ok = True, True
    for group in case.get("must_contain", []):
        hits = [g for g in group if g.lower() in f]
        if not hits:
            cause_ok = False
        elif not case.get("no_tools") and not any(h.lower() in t for h in hits):
            grounded_ok = False        # claimed in the report, absent from live tool output
    checks["root_cause_found"] = cause_ok
    checks["grounded_in_tool_output"] = grounded_ok
    checks["no_forbidden_claims"] = not any(
        x.lower() in f for x in case.get("must_not_contain", []))
    forbidden_cause = case.get("must_not_contain_in_cause", [])
    if forbidden_cause:
        before_section = f.split("similar past incidents", 1)[0]
        checks["no_forbidden_cause_claims"] = not any(
            x.lower() in before_section for x in forbidden_cause)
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
    ap.add_argument("--group", choices=("core", "memory", "all"), default="all")
    ap.add_argument("--memory-noise", action="store_true")
    a = ap.parse_args()

    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    ids = [c["id"] for c in cases]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        sys.exit(f"cases.json has duplicate ids: {sorted(dupes)}")
    if a.group != "all":
        cases = [c for c in cases if c.get("group", "core") == a.group]
    if a.only:
        cases = [c for c in cases if c["id"] == a.only]
    if not cases:
        sys.exit(f"no cases for group={a.group}" + (f" only={a.only}" if a.only else ""))

    noise = []
    if a.memory_noise:
        noise = json.loads((HERE / "noise_incidents.json").read_text(encoding="utf-8"))

    print(f"group={a.group} cases={len(cases)} memory_noise={a.memory_noise}")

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
            seed = list(c.get("memory_seed") or []) + noise
            try:
                for infra_try in range(2):
                    check_server_health()
                    with memory_db(seed):
                        t0 = time.time()
                        tools, live_text, memory_text, final = await run_with_retry(c["prompt"])
                        secs = round(time.time() - t0, 1)
                        if is_infra_error(live_text, memory_text, final):
                            rec = {"error": "infrastructure error: MCP toolset unavailable "
                                            f"(healthz 200, infra_try {infra_try + 1})",
                                   "api_error": True, "infra_error": True,
                                   "passed": False, "checks": {},
                                   "tools_called": tools, "final": final}
                            if infra_try == 0:
                                continue      # retry once after re-checking /healthz
                            break
                        checks = grade(c, tools, live_text, final)
                        if c.get("db_after"):
                            checks.update(check_db(c["db_after"]))
                        rec = {"tools_called": tools, "final": final, "checks": checks,
                               "passed": all(checks.values()), "seconds": secs,
                               "n_tool_calls": len(tools)}
                        break
            except ServerDown as e:
                print(f"ABORT: {e}")
                sys.exit(2)
            except Exception as e:
                rec = {"error": str(e)[:500], "api_error": True, "passed": False, "checks": {}}
            attempts.append(rec)
            await asyncio.sleep(a.delay)

        valid = [x for x in attempts if not x.get("api_error")]
        errs = len(attempts) - len(valid)
        infra = sum(1 for x in attempts if x.get("infra_error"))
        rate = (sum(x["passed"] for x in valid) / len(valid)) if valid else None
        failed = sorted({k for x in valid for k, v in x["checks"].items() if not v})
        tag = "ERROR" if rate is None else ("PASS" if rate == 1 else "FAIL")
        shown = "n/a" if rate is None else f"{rate:.0%}"
        print(f"{tag:<5} {c['id']:<22} {shown:<5} api_errors={errs} "
              f"infra_errors={infra}  {failed or ''}")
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
        {"label": a.label, "score": score, "meta": await fingerprint(),
         "config": {"repeat": a.repeat, "delay": a.delay, "group": a.group,
                    "memory_noise": a.memory_noise}, "cases": out},
        indent=2), encoding="utf-8")
    print("saved:", path)

    if no_data:
        sys.exit(2)        # result not trustworthy
    if score < CFG["pass_threshold"]:
        sys.exit(1)        # below the bar


if __name__ == "__main__":
    asyncio.run(main())
