"""Runs tests/test_offline.py without pytest installed (minimal stand-in for raises/parametrize/monkeypatch).
Usage: python3 tests/run_without_pytest.py      (if you have pytest:  python3 -m pytest tests)"""
import contextlib, inspect, os, sys, traceback, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

fake = types.ModuleType("pytest")


@contextlib.contextmanager
def raises(exc):
    class Info: value = None
    info = Info()
    try:
        yield info
    except exc as e:
        info.value = e
        return
    raise AssertionError(f"{exc.__name__} was not raised")


def parametrize(names, values):
    def deco(fn):
        fn._params = (names.split(","), values)
        return fn
    return deco


class MonkeyPatch:
    def __init__(self): self._undo = []
    def setattr(self, obj, name, value):
        self._undo.append((obj, name, getattr(obj, name))); setattr(obj, name, value)
    def undo(self):
        for obj, name, old in reversed(self._undo): setattr(obj, name, old)


fake.raises = raises
fake.mark = types.SimpleNamespace(parametrize=parametrize)
sys.modules["pytest"] = fake

import tests.test_offline as t  # noqa: E402

ok = fail = 0
for name, fn in inspect.getmembers(t, inspect.isfunction):
    if not name.startswith("test_"):
        continue
    cases = [()]
    if hasattr(fn, "_params"):
        cases = [v if isinstance(v, tuple) else (v,) for v in fn._params[1]]
    for case in cases:
        mp = MonkeyPatch()
        args = list(case) + ([mp] if "monkeypatch" in inspect.signature(fn).parameters else [])
        try:
            fn(*args); ok += 1
        except Exception:
            fail += 1; print("FAILED", name, case); traceback.print_exc()
        finally:
            mp.undo()
print(f"{ok} OK, {fail} failed")
sys.exit(1 if fail else 0)
