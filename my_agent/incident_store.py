import os, re, sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "incidents.db"
CATEGORIES = {"oom", "crashloop", "image_pull", "scheduling", "probe", "config",
              "service", "node", "other"}
LIMITS = {"symptom": 300, "root_cause": 500, "evidence": 600, "fix": 500,
          "namespace": 63, "workload": 253, "outcome_note": 300}
STOPWORDS = {"the", "and", "for", "with", "from", "that", "this", "what", "why", "how",
             "are", "was", "has", "have", "pod", "pods", "container", "containers",
             "kubernetes", "namespace", "cluster", "error", "errors", "failed", "failing",
             "failure", "restart", "restarts", "restarting", "investigate", "issue", "problem"}
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  namespace TEXT NOT NULL DEFAULT '',
  workload TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL,
  symptom TEXT NOT NULL,
  root_cause TEXT NOT NULL,
  evidence TEXT NOT NULL DEFAULT '',
  fix TEXT NOT NULL DEFAULT '',
  confirmed INTEGER NOT NULL DEFAULT 0,
  outcome_note TEXT NOT NULL DEFAULT ''
);
CREATE VIRTUAL TABLE IF NOT EXISTS incidents_fts USING fts5(
  symptom, root_cause, evidence, fix, category, workload);
"""

def db_path() -> Path:
    return Path(os.environ.get("INCIDENT_DB_PATH") or DEFAULT_DB)

@contextmanager
def _conn():
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p, timeout=5)
    c.row_factory = sqlite3.Row
    try:
        c.executescript(SCHEMA)
        yield c
        c.commit()
    finally:
        c.close()

def _clean(value, limit):
    return _CTRL.sub(" ", str(value or "")).strip()[:limit]

def save(category, symptom, root_cause, evidence="", fix="", namespace="",
         workload="", confirmed=0, created_at=None) -> int:
    category = category if category in CATEGORIES else "other"
    f = {k: _clean(v, LIMITS[k]) for k, v in dict(
        symptom=symptom, root_cause=root_cause, evidence=evidence, fix=fix,
        namespace=namespace, workload=workload).items()}
    if not f["symptom"] or not f["root_cause"]:
        raise ValueError("symptom and root_cause are required")
    ts = created_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO incidents(created_at,namespace,workload,category,symptom,"
            "root_cause,evidence,fix,confirmed) VALUES (?,?,?,?,?,?,?,?,?)",
            (ts, f["namespace"], f["workload"], category, f["symptom"], f["root_cause"],
             f["evidence"], f["fix"], 1 if confirmed else 0))
        iid = cur.lastrowid
        c.execute("INSERT INTO incidents_fts(rowid,symptom,root_cause,evidence,fix,"
                  "category,workload) VALUES (?,?,?,?,?,?,?)",
                  (iid, f["symptom"], f["root_cause"], f["evidence"], f["fix"],
                   category, f["workload"]))
    return iid

def _fts_query(text: str) -> str:
    toks, seen = re.findall(r"[A-Za-z0-9_]{3,}", (text or "").lower()), []
    for t in toks:
        if t not in STOPWORDS and t not in seen:
            seen.append(t)
    return " OR ".join(f'"{t}"' for t in seen[:12])   # quoted: no FTS syntax errors

def search(query: str, limit: int = 3) -> list[dict]:
    q = _fts_query(query)
    if not q:
        return []
    limit = max(1, min(int(limit), 5))
    with _conn() as c:
        rows = c.execute(
            "SELECT i.*, bm25(incidents_fts) AS score FROM incidents_fts "
            "JOIN incidents i ON i.id = incidents_fts.rowid "
            "WHERE incidents_fts MATCH ? ORDER BY score LIMIT ?", (q, limit)).fetchall()
    return [dict(r) for r in rows]

def confirm(incident_id: int, outcome_note: str = "") -> bool:
    with _conn() as c:
        cur = c.execute("UPDATE incidents SET confirmed=1, outcome_note=? WHERE id=?",
                        (_clean(outcome_note, LIMITS["outcome_note"]), int(incident_id)))
        return cur.rowcount == 1

def delete(incident_id: int) -> bool:
    with _conn() as c:
        c.execute("DELETE FROM incidents_fts WHERE rowid=?", (int(incident_id),))
        return c.execute("DELETE FROM incidents WHERE id=?", (int(incident_id),)).rowcount == 1

def list_all(limit: int = 50) -> list[dict]:
    with _conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (int(limit),))]

def count() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
