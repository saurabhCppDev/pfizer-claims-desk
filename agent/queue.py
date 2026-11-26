"""The tool's verdict for each row of the queue lists, so a reviewer can start with the risky claims.

The extracts are static, so each server instance works the verdicts out once and keeps them in memory
(360 pending claims take about 4 seconds). Bulk work runs in obs.quiet(): one summary log line and no
LangSmith traces instead of thousands of step lines.
"""
import threading
import time

from agent import obs, saved
from agent import rules as R

_LOCK = threading.Lock()
_CLAIMS: dict[str, dict] = {}
_INBOX: dict | None = None
_MESSAGES: dict[str, dict] = {}


def late_transit_only(result: dict) -> bool:
    """A reject whose only failed check is the 7-day window on a breakage or short-supply claim. Flagged, but
    kept in proportion (Neha, 25 Nov): it sorts after the expiry leakage and the repeats."""
    failed = [c["check"] for c in result["checks"] if c["status"] == R.FAIL]
    return (result["decision"]["outcome"] == "Recommend reject" and failed == ["window"]
            and (result["claim"] or {}).get("claim_type") in R.TRANSIT_TYPES)


def claim_verdicts(claim_nos: list[str]) -> dict[str, dict]:
    from agent.graph import check_claim
    if not _CLAIMS:                                  # a new instance starts from the saved results, if they match
        _CLAIMS.update(saved.get("claim_verdicts"))
    missing = [c for c in claim_nos if c not in _CLAIMS]
    if missing:
        t0 = time.perf_counter()
        with _LOCK, obs.quiet():
            for cn in missing:
                if cn not in _CLAIMS:
                    r = check_claim(cn)
                    d = r["decision"]
                    _CLAIMS[cn] = {"outcome": d["outcome"], "reason": (d.get("reasons") or [""])[0][:200],
                                   "late_transit_only": late_transit_only(r)}
        obs.log("queue_verdicts", computed=len(missing), ms=round((time.perf_counter() - t0) * 1000, 1))
    return {c: _CLAIMS[c] for c in claim_nos if c in _CLAIMS}


def inbox_results() -> dict[str, dict]:
    """Per email: what it was read as, and the outcome of each claim line. Errors are not kept, so a
    failed read (cap reached, model down) is retried next time."""
    global _INBOX
    from agent.email_graph import run_inbox
    with _LOCK:
        if _INBOX is None and saved.get("inbox"):
            _INBOX = saved.get("inbox")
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


def message_results() -> dict[str, dict]:
    """Every real message (inbox export and voice notes) through the message graph: kind, answers, draft. From the
    saved results when they match; otherwise worked out once per instance (readings come from the parse cache).
    Errors are not kept, so a failed read is retried next time."""
    from agent import message_graph as MG
    with _LOCK:
        if not _MESSAGES and saved.get("messages"):
            _MESSAGES.update(saved.get("messages"))
        missing = [m for m in MG.messages() if m["message_id"] not in _MESSAGES]
        if missing:
            t0 = time.perf_counter()
            with obs.quiet():
                out = MG.run_messages(only=[m["message_id"] for m in missing])
            ok = {r["message"]["message_id"]: r for r in out["messages"] if "error" not in r}
            _MESSAGES.update(ok)
            obs.log("message_results", computed=len(missing), errors=out["totals"]["errors"],
                    ms=round((time.perf_counter() - t0) * 1000, 1))
            return {**_MESSAGES, **{r["message"]["message_id"]: r for r in out["messages"] if "error" in r}}
        return dict(_MESSAGES)
