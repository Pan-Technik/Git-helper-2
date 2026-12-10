import os
import sys
import threading
import unittest

import helpers  # noqa: F401  (ścieżka do ado/)
import ado_common as c

FAKECLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fakecli")


class FakeFallback:
    mode = "subprocess"

    def __init__(self):
        self.calls = []

    def run(self, args, timeout=120):
        self.calls.append(args)
        return {"from": "fallback"}


class ExecutorTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, FAKECLI)
        import azure.cli.core as fake
        self.fake = fake
        fake.reset()

    def tearDown(self):
        sys.path.remove(FAKECLI)

    def test_inprocess_returns_result(self):
        self.fake.BEHAVIOR.append((0, {"value": [1]}))
        self.assertEqual(c.InProcessExecutor().run(["boards", "x"]), {"value": [1]})
        self.assertEqual(self.fake.CALLS, [["boards", "x"]])

    def test_inprocess_nonzero_raises(self):
        self.fake.BEHAVIOR.append((1, None))
        with self.assertRaises(c.AzError):
            c.InProcessExecutor().run(["boards", "x"])

    def test_inprocess_systemexit_is_azerror(self):
        self.fake.BEHAVIOR.append(SystemExit(2))
        with self.assertRaises(c.AzError):
            c.InProcessExecutor().run(["boards", "zle"])

    def test_auto_falls_back_once(self):
        self.fake.BEHAVIOR.append(RuntimeError("wnętrzności CLI się zmieniły"))
        fb = FakeFallback()
        ex = c.AutoExecutor(c.InProcessExecutor(), fb)
        self.assertEqual(ex.run(["a"]), {"from": "fallback"})
        self.assertEqual(ex.mode, "subprocess")
        ex.run(["b"])
        self.assertEqual(len(self.fake.CALLS), 1)  # primary już nie próbowany
        self.assertEqual(len(fb.calls), 2)

    def test_auto_keeps_azerror(self):
        self.fake.BEHAVIOR.append((1, None))
        fb = FakeFallback()
        ex = c.AutoExecutor(c.InProcessExecutor(), fb)
        with self.assertRaises(c.AzError):
            ex.run(["a"])
        self.assertEqual(ex.mode, "inprocess")
        self.assertEqual(fb.calls, [])

    def test_calls_serialized(self):
        self.fake.DELAY = 0.05
        ex = c.InProcessExecutor()
        ts = [threading.Thread(target=ex.run, args=(["a"],)) for _ in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(self.fake.MAX_ACTIVE, 1)

    def test_make_executor_modes(self):
        self.assertEqual(c.make_executor("inprocess").mode, "inprocess")
        self.assertEqual(c.make_executor("auto").mode, "inprocess")


if __name__ == "__main__":
    unittest.main()
