"""Human-facing audit tool for the incident memory bank.

Usage:
  python -m my_agent.incident_cli list
  python -m my_agent.incident_cli show <id>
  python -m my_agent.incident_cli confirm <id> [--note "fix worked"]
  python -m my_agent.incident_cli delete <id>
"""
import argparse
import json
import sys

from my_agent import incident_store as store


def _find(incident_id: int):
    for inc in store.list_all(limit=100000):
        if inc["id"] == incident_id:
            return inc
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m my_agent.incident_cli")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="list saved incidents (newest first)")

    p_show = sub.add_parser("show", help="show one incident as JSON")
    p_show.add_argument("id", type=int)

    p_confirm = sub.add_parser("confirm", help="mark an incident confirmed")
    p_confirm.add_argument("id", type=int)
    p_confirm.add_argument("--note", default="")

    p_delete = sub.add_parser("delete", help="delete an incident")
    p_delete.add_argument("id", type=int)

    a = ap.parse_args(argv)

    if a.cmd == "list":
        rows = store.list_all()
        if not rows:
            print("no incidents")
            return 0
        print(f"{'id':>4}  {'created':<19}  {'category':<10}  {'confirmed':<9}  "
              f"{'namespace':<16}  {'workload':<24}  symptom")
        for r in rows:
            print(f"{r['id']:>4}  {r['created_at'][:19]:<19}  {r['category']:<10}  "
                  f"{'yes' if r['confirmed'] else 'no':<9}  {r['namespace'][:16]:<16}  "
                  f"{r['workload'][:24]:<24}  {r['symptom'][:60]}")
        return 0

    if a.cmd == "show":
        inc = _find(a.id)
        if inc is None:
            print(f"incident {a.id} not found", file=sys.stderr)
            return 1
        print(json.dumps(inc, indent=2))
        return 0

    if a.cmd == "confirm":
        ok = store.confirm(a.id, a.note)
        print(f"incident {a.id} confirmed" if ok else f"incident {a.id} not found")
        return 0 if ok else 1

    if a.cmd == "delete":
        ok = store.delete(a.id)
        print(f"incident {a.id} deleted" if ok else f"incident {a.id} not found")
        return 0 if ok else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
