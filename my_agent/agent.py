from google.adk.agents.llm_agent import Agent

# function should be build which takes error.txt and analyzes it and gives detailed analysis for that
def read_log(path: str) -> dict:
    """Read a log file and return its content."""
    with open(path, encoding="utf-8", errors="ignore") as f:
        return {"content": f.read()[-20000:]}  # it only reads last 20k chars
    
"""Find known Kubernetes failure patterns with line numbers."""
def find_patterns(path: str) -> dict:
    keys = ["OOMKilled", "CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "Evicted",
        "refused", "Error", "Failed", "FATAL", "PANIC", "DiskPressure", "No space left"]
    hits = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        for i, line in enumerate(f, 1):
            if any(k.lower() in line.lower() for k in keys):
                hits.append(f"{i}: {line.strip()}")
    return {"matches": hits[:100]}    
  
root_agent = Agent(
    model='gemini-3.8-flash',
    name='k8_investigator',
    description='A helpful assistant for user questions.',
    instruction=(
    "You investigate Kubernetes logs. Call find_patterns first, then read_log for full context. "
    "Report: 1) Summary of all failures found 2) Root cause for each, and any cause-effect links "
    "between failures 3) Evidence: quote exact log lines with line numbers 4) Fix steps in priority order. "
    "Explain in simple words."
),
tools = [read_log, find_patterns]
)

