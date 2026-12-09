import unittest
from unittest.mock import patch
from my_agent import tools

class ToolTests(unittest.TestCase):
    def test_flag_like_names_rejected(self):
        self.assertIn("error", tools.get_pod_logs("--all-namespaces"))

    def test_missing_kubectl_is_reported(self):
        with patch("my_agent.tools.subprocess.run", side_effect=FileNotFoundError):
            self.assertIn("error", tools.list_pods())

    def test_tail_lines_are_capped(self):
        with patch("my_agent.tools._kubectl", return_value={"output": ""}) as k:
            tools.get_pod_logs("p", tail_lines=99999)
            self.assertIn("--tail=1000", k.call_args[0][0])

if __name__ == "__main__":
    unittest.main()