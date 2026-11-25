"""The check set runs with the tests: a wrong answer, or an email the model never read, fails the build."""
import importlib.util
from collections import Counter
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_checks", Path(__file__).resolve().parent.parent / "checks" / "run_checks.py")
run_checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_checks)


def test_check_set_has_no_wrong_answers():
    results = run_checks.run()
    c = Counter(r["verdict"] for r in results)
    wrong = [f"{r['id']} {r['ref']}: {r['note']}" for r in results if r["verdict"] in ("wrong", "not run")]
    assert not wrong, "\n".join(wrong)
    assert len(results) == 25 and c["right"] >= 23
