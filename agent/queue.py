"""The tool's verdict for each row of the queue lists, so a reviewer can start with the risky claims.

The extracts are static, so each server instance works the verdicts out once and keeps them in memory
(360 pending claims take about 4 seconds). Bulk work runs in obs.quiet(): one summary log line and no
LangSmith traces instead of thousands of step lines.
"""
import threading
import time

from agent import obs

_LOCK = threading.Lock()
_CLAIMS: dict[str, dict] = {}
_INBOX: dict | None = None


def claim_verdicts(claim_nos: list[str]) -> dict[str, dict]:
    from agent.graph import check_claim
    missing = [c for c in claim_nos if c not in _CLAIMS]
    if missing:
        t0 = time.perf_counter()
        with _LOCK, obs.quiet():
            for cn in missing:
                if cn not in _CLAIMS:
                    d = check_claim(cn)["decision"]
                    _CLAIMS[cn] = {"outcome": d["outcome"], "reason": (d.get("reasons") or [""])[0][:200]}
        obs.log("queue_verdicts", computed=len(missing), ms=round((time.perf_counter() - t0) * 1000, 1))
    return {c: _CLAIMS[c] for c in claim_nos if c in _CLAIMS}


def inbox_results() -> dict[str, dict]:
    """Per email: what it was read as, and the outcome of each claim line. Errors are not kept, so a
    failed read (cap reached, model down) is retried next time."""
    global _INBOX
    from agent.email_graph import run_inbox
    with _LOCK:
        if _INBOX is None:
            t0 = time.perf_counter()
            with obs.quiet():
                out = run_inbox()
            res = {r["email"]["email_id"]: {"kind": r.get("kind"), "error": r.get("error"),
                                            "outcomes": [l["decision"]["outcome"] for l in r.get("lines", [])],
                                            "answer": (r.get("answer") or {}).get("type")} for r in out["emails"]}
            obs.log("inbox_results", emails=len(res), errors=out["totals"]["errors"],
                    ms=round((time.perf_counter() - t0) * 1000, 1))
            if out["totals"]["errors"]:
                return res
            _INBOX = res
        return _INBOX
