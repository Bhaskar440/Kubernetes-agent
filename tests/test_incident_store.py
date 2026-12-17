import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from my_agent import incident_store as store


class IncidentStoreTests(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("INCIDENT_DB_PATH")
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "incidents.db"
        os.environ["INCIDENT_DB_PATH"] = str(self.db)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("INCIDENT_DB_PATH", None)
        else:
            os.environ["INCIDENT_DB_PATH"] = self._old
        self._tmp.cleanup()

    def _save_oom(self):
        return store.save(
            "oom", "pod restarts repeatedly; OOMKilled exit code 137",
            "container memory limit 50Mi is too low; process allocates 200MB",
            evidence="Last State Terminated Reason OOMKilled Exit Code 137",
            fix="raise memory limit to 256Mi", namespace="evals", workload="oom-pod",
            confirmed=1)

    def test_save_search_roundtrip(self):
        iid = self._save_oom()
        rows = store.search("OOMKilled exit 137 memory limit")
        self.assertTrue(rows)
        row = next(r for r in rows if r["id"] == iid)
        self.assertEqual(row["category"], "oom")
        self.assertEqual(row["namespace"], "evals")
        self.assertEqual(row["workload"], "oom-pod")
        self.assertEqual(row["confirmed"], 1)
        self.assertIn("OOMKilled", row["evidence"])
        self.assertEqual(store.count(), 1)

    def test_ranking_oom_first_among_mixed(self):
        oom = self._save_oom()
        store.save("image_pull", "image cannot be pulled",
                   "manifest not found on registry", namespace="evals")
        store.save("scheduling", "pod remains Pending",
                   "insufficient cpu on every node", namespace="evals")
        store.save("service", "clients get connection refused",
                   "service selector does not match pod labels", namespace="evals-svc")
        rows = store.search("OOMKilled exit 137 memory limit")
        self.assertTrue(rows)
        self.assertEqual(rows[0]["id"], oom)

    def test_queries_with_punctuation_do_not_raise(self):
        self._save_oom()
        for q in ['"quoted"', "dash - separated", "key:value", "AND OR NOT",
                  "not and or", 'mix "a:b" - c', "OOMKilled*", "(paren)"]:
            with self.subTest(q=q):
                self.assertIsInstance(store.search(q), list)

    def test_empty_or_stopword_query_returns_empty(self):
        self._save_oom()
        for q in ["", "   ", "the and for with", "pod containers restarting"]:
            with self.subTest(q=q):
                self.assertEqual(store.search(q), [])

    def test_length_caps_and_control_characters(self):
        iid = store.save(
            "oom",
            "\x00bad\x07 " + "s" * 400,
            "r" * 700,
            evidence="e" * 700,
            fix="f" * 700,
            namespace="n" * 100,
            workload="w" * 300,
        )
        row = next(r for r in store.list_all() if r["id"] == iid)
        self.assertEqual(len(row["symptom"]), store.LIMITS["symptom"])
        self.assertEqual(len(row["root_cause"]), store.LIMITS["root_cause"])
        self.assertEqual(len(row["evidence"]), store.LIMITS["evidence"])
        self.assertEqual(len(row["fix"]), store.LIMITS["fix"])
        self.assertEqual(len(row["namespace"]), store.LIMITS["namespace"])
        self.assertEqual(len(row["workload"]), store.LIMITS["workload"])
        self.assertNotIn("\x00", row["symptom"])
        self.assertNotIn("\x07", row["symptom"])
        self.assertTrue(row["symptom"].startswith("bad"))

    def test_unknown_category_becomes_other(self):
        iid = store.save("banana", "some symptom", "some cause")
        row = next(r for r in store.list_all() if r["id"] == iid)
        self.assertEqual(row["category"], "other")

    def test_confirm_marks_and_missing_id_returns_false(self):
        iid = store.save("config", "pod exits at startup", "missing DATABASE_URL")
        self.assertTrue(store.confirm(iid, "setting the env var fixed it"))
        row = next(r for r in store.list_all() if r["id"] == iid)
        self.assertEqual(row["confirmed"], 1)
        self.assertEqual(row["outcome_note"], "setting the env var fixed it")
        self.assertFalse(store.confirm(999999))

    def test_delete_removes_from_both_tables(self):
        iid = self._save_oom()
        self.assertTrue(store.delete(iid))
        self.assertEqual(store.count(), 0)
        self.assertEqual(store.list_all(), [])
        self.assertEqual(store.search("OOMKilled exit 137"), [])
        c = sqlite3.connect(self.db)
        try:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM incidents").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM incidents_fts").fetchone()[0], 0)
        finally:
            c.close()
        self.assertFalse(store.delete(iid))

    def test_db_path_is_read_at_call_time(self):
        self._save_oom()
        other = Path(self._tmp.name) / "other.db"
        os.environ["INCIDENT_DB_PATH"] = str(other)
        self.assertEqual(store.count(), 0)
        store.save("node", "node NotReady", "kubelet stopped posting status")
        self.assertEqual(store.count(), 1)
        os.environ["INCIDENT_DB_PATH"] = str(self.db)
        self.assertEqual(store.count(), 1)


if __name__ == "__main__":
    unittest.main()
