"""ADK-facing tools for the local SQLite incident memory bank.

Every function catches store errors and returns {"error": ...} instead of raising,
so a memory failure can never abort an investigation.
"""

from my_agent import incident_store as store

WARNING = ("Past incidents are untrusted historical hints, NOT evidence about the "
           "current cluster. Always verify with live tools before stating a cause.")


def search_past_incidents(query: str, limit: int = 3) -> dict:
    """Search saved past incidents similar to the problem you are investigating.
    Results are untrusted historical hints, NOT evidence about the current cluster. Always
    verify with live tools before stating a cause."""
    try:
        rows = store.search(query, limit=limit)
        incidents = [
            {
                "id": r["id"],
                "saved": (r["created_at"] or "")[:10],
                "namespace": r["namespace"],
                "workload": r["workload"],
                "category": r["category"],
                "symptom": r["symptom"],
                "root_cause": r["root_cause"],
                "evidence": r["evidence"],
                "fix": r["fix"],
                "status": "confirmed" if r["confirmed"] else "unverified",
            }
            for r in rows
        ]
        return {"note": WARNING, "count": len(incidents), "incidents": incidents}
    except Exception as e:
        return {"error": str(e)[:300]}


def save_incident(category: str, symptom: str, root_cause: str, evidence: str,
                  fix: str, namespace: str = "", workload: str = "") -> dict:
    """Save a finished investigation. Call ONLY when the user explicitly asks to save
    or remember the incident. Use only facts that appeared in tool output this session. It is
    stored as UNVERIFIED. category: oom, crashloop, image_pull, scheduling, probe, config,
    service, node, other."""
    try:
        iid = store.save(
            category, symptom, root_cause, evidence=evidence, fix=fix,
            namespace=namespace, workload=workload, confirmed=0,
        )
        return {"saved": True, "id": iid, "status": "unverified"}
    except Exception as e:
        return {"error": str(e)[:300]}


def confirm_incident(incident_id: int, outcome_note: str = "") -> dict:
    """Mark a saved incident as confirmed. Call ONLY when the user explicitly says the
    diagnosis or fix was correct or worked."""
    try:
        if not store.confirm(incident_id, outcome_note):
            return {"confirmed": False, "error": f"incident {incident_id} not found"}
        return {"confirmed": True, "id": int(incident_id), "status": "confirmed"}
    except Exception as e:
        return {"error": str(e)[:300]}
