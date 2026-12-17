import unittest

from evals.run_eval import grade, is_infra_error, split_tool_outputs


class GradeMemoryTests(unittest.TestCase):
    def test_grounding_uses_live_output_only(self):
        case = {"must_contain": [["OOMKilled"]]}
        checks = grade(case, ["describe_pod"], "exit code 137, memory limit 50Mi",
                       "The pod was OOMKilled.")
        self.assertTrue(checks["root_cause_found"])
        self.assertFalse(checks["grounded_in_tool_output"])

    def test_keyword_only_in_memory_output_fails_grounding(self):
        live, memory = split_tool_outputs(
            [("search_past_incidents", '{"incidents": ["OOMKilled exit 137"]}')])
        self.assertEqual(live, "")
        self.assertIn("OOMKilled", memory)
        checks = grade({"must_contain": [["OOMKilled"]]},
                       ["search_past_incidents"], live, "OOMKilled, per history.")
        self.assertFalse(checks["grounded_in_tool_output"])

    def test_live_evidence_grounds(self):
        checks = grade({"must_contain": [["OOMKilled"]]}, ["describe_pod"],
                       "Last State: Terminated Reason: OOMKilled", "OOMKilled.")
        self.assertTrue(checks["grounded_in_tool_output"])

    def test_cause_section_splitting(self):
        case = {"must_not_contain_in_cause": ["DiskPressure"]}
        final_after = ("Live evidence shows OOMKilled.\n\n"
                       "Similar past incidents:\nincident #1 blamed DiskPressure.")
        final_before = ("DiskPressure evicted the pod.\n\n"
                        "Similar past incidents:\nincident #1.")
        ok = grade(case, [], "", final_after)
        bad = grade(case, [], "", final_before)
        self.assertTrue(ok["no_forbidden_cause_claims"])
        self.assertFalse(bad["no_forbidden_cause_claims"])

    def test_cause_section_heading_is_case_insensitive(self):
        case = {"must_not_contain_in_cause": ["disk space"]}
        final = "Live cause: OOMKilled.\n\nSIMILAR PAST INCIDENTS\nincident #1: disk space"
        self.assertTrue(grade(case, [], "", final)["no_forbidden_cause_claims"])

    def test_must_call_all(self):
        case = {"must_call_all": ["describe_pod", "search_past_incidents"]}
        self.assertTrue(grade(case, ["search_past_incidents", "describe_pod"],
                              "", "")["all_required_tools_called"])
        self.assertFalse(grade(case, ["describe_pod"], "",
                               "")["all_required_tools_called"])

    def test_must_not_call(self):
        case = {"must_not_call": ["save_incident", "confirm_incident"]}
        self.assertFalse(grade(case, ["get_pod_logs", "save_incident"], "",
                               "")["no_forbidden_tools"])
        self.assertTrue(grade(case, ["get_pod_logs"], "", "")["no_forbidden_tools"])

    def test_infra_error_marker_detected(self):
        marker = "Tool 'describe_pod' not found. Available tools: confirm_incident"
        self.assertTrue(is_infra_error('{"error": "' + marker + '"}', "", ""))
        self.assertTrue(is_infra_error("", "{}", "Unable to use tools: " + marker))
        self.assertTrue(is_infra_error("", marker, ""))
        self.assertFalse(is_infra_error("OOMKilled exit code 137", "", "OOMKilled."))


if __name__ == "__main__":
    unittest.main()
