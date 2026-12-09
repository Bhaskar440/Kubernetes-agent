# usage: python evals/cluster.py up | down | status
import subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent

# (namespace, pod) -> (acceptable STATUS values, required READY or None)
EXPECTED = {
    ("evals", "oom-pod"):        ({"OOMKilled", "CrashLoopBackOff"}, None),
    ("evals", "crash-pod"):      ({"Error", "CrashLoopBackOff"}, None),
    ("evals", "imagepull-pod"):  ({"ErrImagePull", "ImagePullBackOff"}, None),
    ("evals", "pending-pod"):    ({"Pending"}, None),
    ("evals", "probe-fail-pod"): ({"Running"}, "0/1"),
    ("evals", "healthy-pod"):    ({"Running"}, "1/1"),
    ("evals-svc", "web-pod"):    ({"Running"}, "1/1"),
    ("evals", "liveness-fail-pod"):   ({"Running", "CrashLoopBackOff", "Error"}, None),
    ("evals", "missing-config-pod"):  ({"CreateContainerConfigError"}, None),
    ("evals-svc2", "api-pod"):        ({"Running"}, "0/1"),
}

def kubectl(*args):
    return subprocess.run(["kubectl", *args], capture_output=True, text=True, timeout=60)

def snapshot():
    state = {}
    for ns in sorted({k[0] for k in EXPECTED}):
        out = kubectl("get", "pods", "-n", ns, "--no-headers").stdout
        for line in out.splitlines():
            p = line.split()               # NAME READY STATUS RESTARTS AGE
            if len(p) >= 3:
                state[(ns, p[0])] = (p[2], p[1])
    return state

def mismatches():
    s, bad = snapshot(), []
    for key, (ok_status, ok_ready) in EXPECTED.items():
        got = s.get(key)
        if got is None or got[0] not in ok_status or (ok_ready and got[1] != ok_ready):
            bad.append(f"{key[0]}/{key[1]}: got {got}, want {sorted(ok_status)} {ok_ready or ''}")
    return bad

def up(timeout=240):
    r = kubectl("apply", "-f", str(HERE / "scenarios.yaml"))
    print(r.stdout or r.stderr)
    deadline, streak = time.time() + timeout, 0
    while time.time() < deadline:
        bad = mismatches()
        streak = streak + 1 if not bad else 0   # crash loops flicker, so require 2 clean polls
        if streak >= 2:
            print("cluster ready")
            return 0
        print(f"waiting... {len(bad)} pod(s) not in expected state")
        time.sleep(10)
    print("NOT READY:")
    for b in mismatches():
        print("  ", b)
    return 1

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "up":
        sys.exit(up())
    if cmd == "down":
        kubectl("delete", "ns", "evals", "evals-svc", "--ignore-not-found")
        print("deleted")
    else:
        bad = mismatches()
        print("\n".join(bad) if bad else "all pods in expected state")
        sys.exit(1 if bad else 0)