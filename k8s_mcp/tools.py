# tools.py
# All the "hands" of the agent live here. Gemini decides WHICH tool to call;
# ADK runs it; these functions just talk to the cluster and return text.
# Every tool is READ-ONLY: nothing here can change or delete anything.

import os
import re
import subprocess

# Cap on how much text one tool may return to the LLM.
# Keeps cost low and avoids flooding the model with huge output.
MAX_CHARS = 15000

# A valid Kubernetes name: lowercase letters, digits, "-" and ".".
# We check every name coming from the LLM against this before building a command.
# Without it, a name like "--all-namespaces" would be read by kubectl as a flag.
NAME_OK = re.compile(r"^[a-z0-9][a-z0-9.\-]*$")

# Namespaces the server may touch. Empty = no restriction (local dev).
ALLOWED_NAMESPACES = {n.strip() for n in
                      os.environ.get("K8S_MCP_ALLOWED_NAMESPACES", "").split(",") if n.strip()}

def _ns_denied(*namespaces):
    return bool(ALLOWED_NAMESPACES) and any(n not in ALLOWED_NAMESPACES for n in namespaces if n)

# Best-effort scrubbing of secrets that show up in logs or `describe` output.
# This is NOT a security boundary. RBAC and the allowlist are.
_REDACT = [
    (re.compile(r"(?i)bearer[ \t]+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
     "[REDACTED PRIVATE KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED AWS KEY]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[REDACTED JWT]"),
    (re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|authorization)(\"?[ \t]*[:=][ \t]*\"?)([^\s\"',}]+)"),
     r"\1\2[REDACTED]"),
]

def redact(text: str) -> str:
    for pattern, repl in _REDACT:
        text = pattern.sub(repl, text)
    return text
def _kubectl(args: list[str]) -> dict:
    cmd = "kubectl " + " ".join(args)
    try:
        result = subprocess.run(
            ["kubectl", *args], capture_output=True, text=True, timeout=30
        )
    except FileNotFoundError:
        return {"command": cmd, "error": "kubectl not found on PATH."}
    except subprocess.TimeoutExpired:
        return {"command": cmd, "error": "kubectl timed out after 30 seconds.",
                "hint": "Cluster is probably unreachable."}

    if result.returncode != 0:
        err = result.stderr.strip()[-2000:]
        out = {"command": cmd, "exit_code": result.returncode, "error": err}
        low = err.lower()
        if "could not find the requested resource" in low:
            out["hint"] = ("API-LEVEL error, NOT a missing pod. A missing pod says "
                           "'pods \"<name>\" not found'. Suspect wrong kubeconfig/context, "
                           "wrong API endpoint, or a broken cluster.")
        elif "connection refused" in low or "unable to connect" in low:
            out["hint"] = "Cluster is not reachable. Check that it is running."
        elif "not found" in low:
            out["hint"] = "The named resource does not exist in that namespace."
        return out

    text = result.stdout[-MAX_CHARS:]
    if not text.strip():
        return {"command": cmd, "exit_code": 0,
                "output": "(empty: command succeeded, no matching resources)"}
    return {"command": cmd, "exit_code": 0, "output": text}

def _bad(*names: str) -> bool:
    """True if any non-empty name is not a valid Kubernetes name."""
    return any(n and not NAME_OK.match(n) for n in names)


# NOTE: ADK shows each function's docstring and parameter names to Gemini.
# That is how Gemini decides which tool fits a question, so the docstrings
# below are written for the LLM. Keep them clear and specific.


def list_pods(namespace: str = "") -> dict:
    """List pods with their status and restart counts.
    Leave namespace empty to list pods in ALL namespaces.
    Use this first when the user does not name a specific pod."""
    if _bad(namespace):
        return {"error": "invalid namespace"}
    args = ["get", "pods", "-o", "wide"]
    # "-n <ns>" = one namespace, "-A" = all namespaces
    args += ["-n", namespace] if namespace else ["-A"]
    return _kubectl(args)


def get_pod_events(pod_name: str, namespace: str = "default") -> dict:
    """Get Kubernetes events for one pod: scheduling problems, image pull
    failures, OOMKilled, probe failures, evictions."""
    if _bad(pod_name, namespace):
        return {"error": "invalid pod or namespace name"}
    return _kubectl([
        "get", "events", "-n", namespace,
        # only events about this pod, not the whole namespace
        "--field-selector", f"involvedObject.name={pod_name}",
        # oldest first, newest last, so the timeline reads in order
        "--sort-by=.lastTimestamp",
    ])


def get_pod_logs(pod_name: str, namespace: str = "default",
                 previous: bool = False, tail_lines: int = 200) -> dict:
    """Get the most recent container logs of a pod.
    Set previous=True to get logs of the LAST CRASHED container
    (use this for CrashLoopBackOff, because the current container may be empty)."""
    if _bad(pod_name, namespace):
        return {"error": "invalid pod or namespace name"}
    args = [
        "logs", pod_name, "-n", namespace,
        # only the last N lines; capped at 1000 so one call can't dump a huge log
        f"--tail={max(1, min(tail_lines, 1000))}",
    ]
    if previous:
        args.append("--previous")  # logs from before the last restart
    return _kubectl(args)


def get_deployment_history(deployment: str, namespace: str = "default") -> dict:
    """Get the rollout history (revisions) of a deployment.
    Use it to check whether a recent change caused the problem."""
    if _bad(deployment, namespace):
        return {"error": "invalid deployment or namespace name"}
    return _kubectl(["rollout", "history", f"deployment/{deployment}", "-n", namespace])

def cluster_health() -> dict:
    """Check whether kubectl can reach the cluster at all. Call this FIRST
    whenever any other tool returns an error, or before blaming a pod."""
    ctx = _kubectl(["config", "current-context"])
    info = _kubectl(["cluster-info"])
    return {"context": ctx, "cluster_info": info}    
def describe_pod(pod_name: str, namespace: str = "default") -> dict:
    """Full details of one pod: probes, resource requests/limits, last termination
    reason (OOMKilled, exit code), and events at the bottom."""
    if _bad(pod_name, namespace):
        return {"error": "invalid pod or namespace name"}
    return _kubectl(["describe", "pod", pod_name, "-n", namespace])


def get_nodes() -> dict:
    """List cluster nodes with status (Ready / NotReady)."""
    return _kubectl(["get", "nodes", "-o", "wide"])


def describe_node(node_name: str) -> dict:
    """Details of one node: conditions (MemoryPressure, DiskPressure, Ready),
    capacity, allocated resources, and recent events."""
    if _bad(node_name):
        return {"error": "invalid node name"}
    return _kubectl(["describe", "node", node_name])


def get_service_endpoints(service: str, namespace: str = "default") -> dict:
    """Check why a Service gets no traffic: its selector, its endpoints, and the
    labels on pods in that namespace."""
    if _bad(service, namespace):
        return {"error": "invalid service or namespace name"}
    return {
        "service": _kubectl(["get", "svc", service, "-n", namespace, "-o", "wide"]),
        "endpoints": _kubectl(["get", "endpoints", service, "-n", namespace]),
        "pods_and_labels": _kubectl(["get", "pods", "-n", namespace, "--show-labels"]),
    }    