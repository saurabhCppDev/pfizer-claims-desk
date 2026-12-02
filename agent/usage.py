"""A daily cap on real model calls, so a stray script or a busy demo cannot use up the free model's quota.

MODEL_CALLS_PER_DAY (env, default 200). Counted per UTC day in the review store (Postgres on Vercel, so all
instances share the count); if the store is unavailable, counted in memory on this instance. Emails already
read come from the cache and never count.
"""
import os
import threading
from datetime import datetime, timezone

from agent import obs

_LOCK = threading.Lock()
_LOCAL_COUNTS: dict[str, int] = {}


class OverCap(PermissionError):
    """Today's model-call cap is used up."""


def cap() -> int:
    try:
        return int(os.getenv("MODEL_CALLS_PER_DAY", "200"))
    except ValueError:
        return 200


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _store():
    try:
        from agent import review
        return review.graph().store
    except Exception as err:
        obs.log("usage_store_unavailable", level="warning", error_type=type(err).__name__)
        return None


def calls_today() -> int:
    st = _store()
    if st is None:
        return _LOCAL_COUNTS.get(_today(), 0)
    item = st.get(("usage",), _today())
    return item.value["model_calls"] if item else 0


def take_model_call(reason: str) -> int:
    """Count one model call, or refuse if today's cap is reached. Returns the new count."""
    with _LOCK:
        n = calls_today()
        if n >= cap():
            obs.log("model_call_refused", level="warning", reason=reason, calls_today=n, cap=cap())
            raise OverCap(f"Today's limit of {cap()} model calls is used up. Emails already read still work.")
        st = _store()
        if st is None:
            _LOCAL_COUNTS[_today()] = n + 1
        else:
            st.put(("usage",), _today(), {"model_calls": n + 1})
        return n + 1
