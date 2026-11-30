"""Scores the pilot against check_set.csv and writes checks/results.md (slide-ready) and checks/results.csv.

  right         same outcome, the expected checks have the expected status, the expected facts appear
  partly right  same outcome, but a different reason
  safe miss     the tool sent it to a person when the answer was clear-cut: costs time, not money
  wrong         approved what should not be, rejected what should not be, or said something else confidently
  not run       an email that was never read by the model (cache miss); the runner never calls the model

Run:  python checks/run_checks.py        (exit code 1 if anything is wrong)
"""
import csv
import os
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import agent.llm  # noqa: E402
from contextlib import contextmanager  # noqa: E402


def _no_model(*args, **kwargs):
    raise RuntimeError("The check set runs from the parse cache only; this email has not been read yet.")


@contextmanager
def no_model():
    """While the check set runs, a model call is an error, never a cost. Only while it runs: the live site
    (How it works) runs it in the same process that answers pasted emails."""
    real = agent.llm.get_llm
    agent.llm.get_llm = _no_model
    try:
        yield
    finally:
        agent.llm.get_llm = real

from agent import data as D  # noqa: E402
from agent.email_graph import check_email  # noqa: E402
from agent.graph import check_claim, inr  # noqa: E402

PERSON = {"Needs a person", "Escalate: data predates the extract"}


def _text(checks, extra=""):
    return " ".join([extra] + [c["detail"] + " " + " ".join(c.get("notes", [])) for c in checks])


def run_one(row: dict) -> dict:
    if row["kind"] == "claim":
        r = check_claim(row["ref"])
        d = r["decision"]
        return {"outcome": d["outcome"], "checks": {c["check"]: c["status"] for c in r["checks"]},
                "text": _text(r["checks"], (d.get("money") or {}).get("note", "")), "value": (r["claim"] or {}).get("claim_value")}
    try:
        r = check_email(D.get_email(row["ref"]))
    except Exception as err:                    # a cache miss surfaces here: report it, never call the model
        return {"outcome": "not run", "checks": {}, "text": str(err), "value": None}
    if row["line_no"]:
        ln = next((l for l in r["lines"] if l["line_no"] == int(row["line_no"])), None)
        if ln is None:
            return {"outcome": f"no line {row['line_no']} ({r['kind']})", "checks": {}, "text": "", "value": None}
        checks = r["email_checks"] + ln["checks"]
        return {"outcome": ln["decision"]["outcome"], "checks": {c["check"]: c["status"] for c in checks},
                "text": _text(checks, f"{(ln.get('claim') or {}).get('qty', '')} packs".replace(".0 packs", " packs")),
                "value": (ln.get("claim") or {}).get("claim_value")}
    a = r.get("answer") or {}
    if a.get("type") == "status":
        nf = [c for c in a["claims"] if c["status"].startswith("Not found")]
        return {"outcome": "Not found" if nf else "Status answered", "checks": {},
                "text": " ".join(c["claim_no"] for c in a["claims"]), "value": None}
    if a.get("type") == "route":
        return {"outcome": "Routed", "checks": {}, "text": a["topic"] + " " + a["owner"], "value": None}
    return {"outcome": a.get("type", r["kind"]), "checks": {}, "text": "", "value": None}


def verdict(row: dict, got: dict) -> tuple[str, str]:
    exp = row["expected_outcome"]
    if got["outcome"] == "not run":
        return "not run", got["text"]
    want = dict(kv.split("=") for kv in row["expected_checks"].split(";") if kv)
    off = [f"{k} was {got['checks'].get(k, 'absent')}, expected {v}" for k, v in want.items() if got["checks"].get(k) != v]
    missing = [t for t in row["expected_text"].split("|") if t and t not in got["text"]]
    if got["outcome"] == exp:
        if not off and not missing:
            return "right", ""
        return "partly right", "; ".join(off + [f"missing '{t}'" for t in missing])
    if got["outcome"] in PERSON and exp in {"Approve", "Recommend reject"} | PERSON:
        return "safe miss", f"sent to a person; expected {exp}. " + "; ".join(off)
    return "wrong", f"said {got['outcome']}; expected {exp}. " + "; ".join(off)


def run(path=HERE / "check_set.csv"):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    results = []
    with no_model():
        for row in rows:
            got = run_one(row)
            v, note = verdict(row, got)
            results.append(row | {"got": got["outcome"], "verdict": v, "note": note})
    return results


def pending_queue():
    """Every pending claim through the claims graph: the scale of what the desk would see this month."""
    t0 = time.time()
    out, money = Counter(), Counter()
    for cn in D.list_claims(status="Pending", limit=10000):
        r = check_claim(cn["claim_no"])
        out[r["decision"]["outcome"]] += 1
        money[r["decision"]["outcome"]] += r["claim"]["claim_value"] or 0
    return out, money, round(time.time() - t0, 1)


def write_reports(results, queue):
    cols = ["id", "group", "ref", "line_no", "expected_outcome", "got", "verdict", "note", "why", "sources"]
    with open(HERE / "results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(results)
    lines = ["# Check set results", "",
             f"Run {time.strftime('%d-%m-%Y %H:%M')}. Expected answers were worked out from the raw rows by "
             "`checks/hand_check.py` (imports nothing from the tool); see `hand_checks.md`. No model calls: emails come from "
             "the parse cache.", ""]
    for group, title in [("check_set", "Check set (20 records)"), ("pending_sample", "Pending queue, random 5 (seed 7)")]:
        g = [r for r in results if r["group"] == group]
        c = Counter(r["verdict"] for r in g)
        lines += [f"## {title}", "",
                  f"**{c['right']} of {len(g)} right** · partly right {c['partly right']} · safe misses {c['safe miss']} · "
                  f"wrong {c['wrong']} · not run {c['not run']}", "",
                  "| ID | Record | Expected | Tool said | Verdict | Note |", "|---|---|---|---|---|---|"]
        lines += [f"| {r['id']} | {r['ref']}{'/' + r['line_no'] if r['line_no'] else ''} | {r['expected_outcome']} | {r['got']} | "
                  f"{r['verdict']} | {r['note']} |" for r in g]
        lines.append("")
    out, money, secs = queue
    total = sum(out.values())
    lines += ["## Whole pending queue", "", f"{total} pending claims checked in {secs}s (plain code, no model).", "",
              "| Outcome | Claims | Value |", "|---|---|---|"]
    lines += [f"| {k} | {v} | {inr(money[k])} |" for k, v in out.most_common()]
    (HERE / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    results = run()
    queue = pending_queue()
    write_reports(results, queue)
    for r in results:
        print(f"{r['id']:4s} {r['verdict']:13s} expected {r['expected_outcome']:36s} got {r['got']:36s} {r['note'][:90]}")
    c = Counter(r["verdict"] for r in results)
    print(dict(c), "| pending queue:", dict(queue[0]))
    return 1 if c["wrong"] else 0


if __name__ == "__main__":
    os.environ.setdefault("LOG_LEVEL", "WARNING")    # 360 claims x 7 steps would flood the console
    sys.exit(main())
