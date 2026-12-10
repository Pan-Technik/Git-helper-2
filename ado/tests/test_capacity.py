import unittest

from fake_ado import sample_capacity
import capacity


class CapacityTest(unittest.TestCase):
    def setUp(self):
        self.ado = sample_capacity()

    def person(self, report, name):
        return next(p for p in report["rows"] if p["name"] == name)

    def test_compute_days(self):
        r = capacity.compute(self.ado, "Zespół", 1)
        self.assertEqual(r["ndays"], 9)
        self.assertEqual(self.person(r, "Szymon Szulc")["days"], 8)

    def test_compute_load(self):
        r = capacity.compute(self.ado, "Zespół", 1)
        self.assertEqual(self.person(r, "Szymon Szulc")["pct"], 110)
        r6 = capacity.compute(self.ado, "Zespół", 6)
        self.assertEqual(self.person(r6, "Szymon Szulc")["pct"], 662)

    def test_case_insensitive_people(self):
        r = capacity.compute(self.ado, "Zespół", 1)
        self.assertEqual(len([p for p in r["rows"] if "Szymon" in p["name"]]), 1)
        self.assertEqual(self.person(r, "Szymon Szulc")["sp"], 53)

    def test_rows_have_mail(self):
        r = capacity.compute(self.ado, "Zespół", 1)
        self.assertEqual(self.person(r, "Szymon Szulc")["mail"], "szymon@firma.pl")

    def test_tasks_not_counted(self):
        r = capacity.compute(self.ado, "Zespół", 1)
        self.assertEqual(r["summary"]["sp"], 66)

    def test_render_contains_headline(self):
        r = capacity.compute(self.ado, "Zespół", 1)
        html = capacity.render_html(r, "https://dev.azure.com/Org/Proj/_workitems/edit/")
        self.assertIn("zespół zaplanowany na 65%", html)
        self.assertIn("102 godziny", html)


if __name__ == "__main__":
    unittest.main()
