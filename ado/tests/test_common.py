import os
import unittest

from helpers import FakeAzCase
import ado_common as c


class WinCmdlineTest(unittest.TestCase):
    def test_win_cmdline_quotes_everything(self):
        got = c.win_cmdline(["C:\\a b\\az.cmd", "--title", 'R&D "x" | a<b', "P\\Z\\"])
        self.assertEqual(got, '"C:\\a b\\az.cmd" "--title" "R&D \u201dx\u201d | a<b" "P\\Z\\\\"')


class AdoTest(FakeAzCase):
    def ado(self):
        return c.Ado("Org", "Proj")

    def test_update_passes_fields(self):
        self.rules([{"has": ["update"], "stdout": {"id": 5}}])
        self.ado().update(5, {"System.State": "Active", c.F_DONE: "2.5"})
        args = self.calls()[0]
        self.assertEqual(args[:5], ["boards", "work-item", "update", "--id", "5"])
        i = args.index("--fields")
        self.assertEqual(args[i + 1:i + 3], ["System.State=Active", "Microsoft.VSTS.Scheduling.CompletedWork=2.5"])
        self.assertIn("https://dev.azure.com/Org", args)
        self.assertEqual(args[args.index("--output") + 1], "json")

    def test_polish_and_html_roundtrip(self):
        self.rules([{"has": ["create"], "stdout": {"id": 9}}])
        title = 'Zażółć & <b> "x"'
        new_id = self.ado().create("Task", title, "A", "I", "me@x", "<br>", {})
        self.assertEqual(new_id, 9)
        args = self.calls()[0]
        self.assertEqual(args[args.index("--title") + 1], title)  # na POSIX bez zmian; na Windows " -> ” (win_cmdline)

    def test_invoke_retries_preview(self):
        self.rules([{"has": ["7.1"], "stderr": "ERROR: preview required", "code": 1},
                    {"has": ["7.1-preview"], "stdout": {"value": [1]}}])
        self.assertEqual(self.ado().invoke("core", "teams", {"projectId": "Proj"}), {"value": [1]})
        self.assertEqual([a[a.index("--api-version") + 1] for a in self.calls()], ["7.1", "7.1-preview"])

    def test_error_raises_azerror(self):
        self.rules([{"has": ["update"], "stderr": "ERROR: Please run 'az login' to setup account.", "code": 1}])
        with self.assertRaises(c.AzError) as cm:
            self.ado().update(1, {"System.State": "New"})
        self.assertIn("az login", cm.exception.message)

    def test_next_iteration_picks_earliest_future(self):
        self.rules([{"has": ["future"], "stdout": [
            {"name": "S44", "path": "P\\S44", "attributes": {"startDate": "2026-12-29T00:00:00Z"}},
            {"name": "S43", "path": "P\\S43", "attributes": {"startDate": "2026-12-15T00:00:00Z"}}]}])
        self.assertEqual(self.ado().next_iteration("T")["name"], "S43")

    def test_states_fallback(self):
        self.rules([{"has": ["workitemtypestates"], "stderr": "ERROR", "code": 1}])
        self.assertEqual(self.ado().states("Task"), ["New", "Active", "Closed", "Removed"])
        self.assertEqual(self.ado().states("User Story"), ["New", "Active", "Resolved", "Closed", "Removed"])

    def test_states_from_api(self):
        self.rules([{"has": ["workitemtypestates"], "stdout": {"value": [{"name": "To Do"}, {"name": "Done"}]}}])
        self.assertEqual(self.ado().states("Task"), ["To Do", "Done"])
        args = self.calls()[0]
        self.assertIn("type=Task", args)

    def test_me_without_org(self):
        self.rules([{"has": ["account", "show"], "stdout": {"user": {"name": "a@b.pl"}}}])
        self.assertEqual(self.ado().me(), "a@b.pl")
        self.assertNotIn("--org", self.calls()[0])

    def test_add_relation(self):
        self.rules([{"has": ["relation"], "stdout": {}}])
        self.ado().add_relation(7, "parent", 3)
        args = self.calls()[0]
        self.assertEqual(args[:4], ["boards", "work-item", "relation", "add"])
        self.assertEqual(args[args.index("--relation-type") + 1], "parent")
        self.assertEqual(args[args.index("--target-id") + 1], "3")


if __name__ == "__main__":
    unittest.main()
