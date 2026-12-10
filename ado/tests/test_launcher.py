import os
import tempfile
import unittest

import helpers  # noqa: F401
import panel as launcher_pkg  # noqa: F401  (pakiet panel/ - sprawdzamy, że nie koliduje z panel.py)
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("panel_launcher", os.path.join(os.path.dirname(HERE), "panel.py"))
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class LauncherTest(unittest.TestCase):
    def test_find_bundled_python(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "wbin"))
        az = os.path.join(root, "wbin", "az.cmd")
        open(az, "w").close()
        self.assertIsNone(launcher.find_bundled_python(az))
        py = os.path.join(root, "python.exe")
        open(py, "w").close()
        self.assertEqual(launcher.find_bundled_python(az), py)
        self.assertIsNone(launcher.find_bundled_python(None))
        self.assertIsNone(launcher.find_bundled_python("/usr/bin/az"))

    def test_reexec_args(self):
        cmd = launcher.reexec_command(["panel.py", "--no-browser"], "C:/Python/python.exe", "C:/CLI2/python.exe", "C:/ado/panel.py")
        self.assertEqual(cmd, ["C:/CLI2/python.exe", "C:/ado/panel.py", "--child", "--no-browser"])
        self.assertIsNone(launcher.reexec_command(["panel.py", "--child"], "C:/Python/python.exe", "C:/CLI2/python.exe", "x"))
        self.assertIsNone(launcher.reexec_command(["panel.py"], "C:/Python/python.exe", None, "x"))
        self.assertIsNone(launcher.reexec_command(["panel.py"], "C:/CLI2/python.exe", "C:/CLI2/python.exe", "x"))

    def test_pending_summary(self):
        ops = [{"kind": "update", "item_id": 5, "status": "pending"},
               {"kind": "create_task", "item_id": "tmp-2", "status": "error"},
               {"kind": "update", "item_id": 6, "status": "done"}]
        self.assertEqual(launcher.unsaved_lines(ops), ["zmiana #5 (czeka)", "nowy task #tmp-2 (błąd)"])


if __name__ == "__main__":
    unittest.main()
