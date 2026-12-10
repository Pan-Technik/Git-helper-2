import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ADO_DIR = os.path.dirname(HERE)
if ADO_DIR not in sys.path:
    sys.path.insert(0, ADO_DIR)


class FakeAzCase(unittest.TestCase):
    """Podstawia fałszywe `az` na początku PATH."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.script = os.path.join(self.tmp, "rules.json")
        self.log = os.path.join(self.tmp, "log.jsonl")
        self._env = {k: os.environ.get(k) for k in ("PATH", "FAKE_AZ_SCRIPT", "FAKE_AZ_LOG")}
        os.environ["PATH"] = os.path.join(HERE, "fakeaz") + os.pathsep + os.environ["PATH"]
        os.environ["FAKE_AZ_SCRIPT"] = self.script
        os.environ["FAKE_AZ_LOG"] = self.log
        self.rules([])

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def rules(self, rules):
        with open(self.script, "w", encoding="utf-8") as fh:
            json.dump(rules, fh)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]
