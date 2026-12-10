"""Fałszywe azure.cli.core do testów wykonawcy w procesie.

Testy ustawiają BEHAVIOR: lista kolejnych odpowiedzi (code, result) albo wyjątek do rzucenia.
"""
import threading
import time

BEHAVIOR = []
CALLS = []
ACTIVE = 0
MAX_ACTIVE = 0
DELAY = 0.0
_lock = threading.Lock()


class _Result:
    def __init__(self, result):
        self.result = result


class _Cli:
    result = None

    def invoke(self, args, out_file=None):
        global ACTIVE, MAX_ACTIVE
        with _lock:
            ACTIVE += 1
            MAX_ACTIVE = max(MAX_ACTIVE, ACTIVE)
        try:
            CALLS.append(list(args))
            time.sleep(DELAY)
            item = BEHAVIOR.pop(0) if BEHAVIOR else (0, {})
            if isinstance(item, BaseException):
                raise item
            code, result = item
            self.result = _Result(result)
            return code
        finally:
            with _lock:
                ACTIVE -= 1


def get_default_cli():
    return _Cli()


def reset():
    global ACTIVE, MAX_ACTIVE, DELAY
    BEHAVIOR.clear()
    CALLS.clear()
    ACTIVE = MAX_ACTIVE = 0
    DELAY = 0.0
