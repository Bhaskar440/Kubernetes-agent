# agent.py
# The "brain wiring": picks the model, gives the instructions, registers the tools.
# The relative import (leading dot) is required because adk loads my_agent as a package.

from google.adk.agents.llm_agent import Agent
from .tools import (
    list_pods,
    get_pod_events,
    get_pod_logs,
    get_deployment_history,
    investigate_log_file,
    cluster_health
)

root_agent = Agent(
    model="gemini-3.5-flash-lite",  # use whichever model name works for your API key
    name="k8s_self_investigator",
    description="Investigates Kubernetes problems by choosing the right tools per question.",
    # The instruction is the main control over HOW Gemini behaves.
    instruction=(
       "You are a Kubernetes investigator. Call only the tools the question needs. "
    "RULES: "
    "1) If ANY tool returns an error, call cluster_health next, before anything else. "
    "2) If a tool result has a 'hint', treat it as the most reliable explanation. "
    "3) Only attribute an error to a tool if that tool's result contains it; "
    "name the command shown in the result. "
    "4) Never suggest a pod name that does not appear in tool output. "
    "5) 'No resources found' or an empty output is NOT an error. "
    "6) Quote evidence word for word; never edit or invent quotes. "
    "FINAL ANSWER FORMAT: "
    "1) Summary (1-2 lines) "
    "2) Root cause: FACTS (from tool output) then HYPOTHESES (labeled as guesses) "
    "3) Evidence: command + exact quoted output for each item "
    "4) Fix steps in priority order; do not repeat steps a tool already ran. "
    "Use simple words. You only read; never claim you changed anything."
    ),
    # Gemini sees only these. A function not listed here cannot be called.
    tools=[
        list_pods,
        get_pod_events,
        get_pod_logs,
        get_deployment_history,
        investigate_log_file,
        cluster_health,
    ],
)