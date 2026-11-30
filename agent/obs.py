"""Observability: JSON logs tied together by a request id, a timer around every graph step, version stamps,
and optional LangSmith tracing.

- Every log line is one JSON object on stdout. Vercel keeps runtime logs for an hour on Hobby; the last
  RECENT_MAX lines are also kept in memory so /api/logs/recent can show the steps behind one request.
- Lines share a request_id, so one click can be followed through the API, each graph step, the model call
  and the database write. The id is returned to the browser in the X-Request-ID header.
- Never logged: API keys or email bodies. Claim numbers, codes, amounts and outcomes are logged.
- LangSmith: set LANGSMITH_TRACING=true and LANGSMITH_API_KEY (optionally LANGSMITH_PROJECT). LangChain and
  LangGraph then trace every run; run_config() adds the request id and versions so a trace can be found.
"""
import contextvars
import functools
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import time
import uuid
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUEST_ID = contextvars.ContextVar("request_id", default="-")
RECENT_MAX = 2000
RECENT: deque = deque(maxlen=RECENT_MAX)
_LOGGER = logging.getLogger("claims_desk")


class _Json(logging.Formatter):
    def format(self, record):
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
                "level": record.levelname.lower(), "event": record.getMessage(), "request_id": REQUEST_ID.get()}
        line.update(getattr(record, "fields", {}))
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)[-3000:]
        RECENT.append(line)
        return json.dumps(line, default=str, ensure_ascii=False)


class _Stdout(logging.StreamHandler):
    """Writes to whatever sys.stdout is now (so test capture and Vercel both see it)."""

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, _):
        pass


def setup():
    if not _LOGGER.handlers:
        h = _Stdout()
        h.setFormatter(_Json())
        _LOGGER.addHandler(h)
        _LOGGER.propagate = False
    _LOGGER.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())


def log(event: str, level: str = "info", exc_info=False, **fields):
    setup()
    _LOGGER.log(getattr(logging, level.upper()), event, extra={"fields": fields}, exc_info=exc_info)


def new_request_id(incoming: str | None = None) -> str:
    """Use the caller's id if it is a safe short token, else make one."""
    rid = incoming if incoming and re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", incoming) else uuid.uuid4().hex[:12]
    REQUEST_ID.set(rid)
    REQUEST_FLAGS.set({})
    return rid


# What happened during this request. A dict, so a note made in the worker thread that runs the route reaches the
# middleware that runs after it.
REQUEST_FLAGS = contextvars.ContextVar("request_flags", default=None)


def mark_model_call():
    flags = REQUEST_FLAGS.get()
    if flags is not None:
        flags["model_call"] = True


def recent(request_id: str | None = None, limit: int = 300) -> list[dict]:
    lines = [l for l in list(RECENT) if not request_id or l.get("request_id") == request_id]
    return lines[-limit:]


def _ms(t0):
    return round((time.perf_counter() - t0) * 1000, 1)


def _summary(out) -> dict:
    """A few safe facts about what a step returned: statuses and outcomes, never free text."""
    if hasattr(out, "goto") and getattr(out, "goto", None):       # a Command
        return {"goto": out.goto}
    if not isinstance(out, dict):
        return {}
    s = {}
    if out.get("checks"):
        s["checks"] = {c.get("check"): c.get("status") for c in out["checks"]}
    if isinstance(out.get("decision"), dict):
        s["outcome"] = out["decision"].get("outcome")
    if "found" in out:
        s["found"] = out["found"]
    if out.get("results"):
        s["lines"] = [r.get("decision", {}).get("outcome") for r in out["results"]]
    if isinstance(out.get("record"), dict):
        s["decision"] = out["record"].get("decision")
    return s


QUIET = contextvars.ContextVar("quiet", default=False)


class quiet:
    """For bulk work (the verdict on every pending claim): no per-step log lines and no LangSmith traces,
    one summary line instead. Uses a context variable, so other requests keep logging normally."""

    def __enter__(self):
        self._token = QUIET.set(True)
        self._trace = None
        if tracing_enabled():
            from langsmith import tracing_context
            self._trace = tracing_context(enabled=False)
            self._trace.__enter__()
        return self

    def __exit__(self, *exc):
        if self._trace is not None:
            self._trace.__exit__(*exc)
        QUIET.reset(self._token)
        return False


def traced(graph: str, step: str, fn):
    """Wrap a graph node: log how long it took and what it decided. Signature is kept, so LangGraph still
    injects config and store."""
    from langgraph.errors import GraphInterrupt

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if QUIET.get():
            return fn(*args, **kwargs)
        t0 = time.perf_counter()
        try:
            out = fn(*args, **kwargs)
        except GraphInterrupt:
            log("step", graph=graph, step=step, status="paused for a person", ms=_ms(t0))
            raise
        except Exception as err:
            log("step", level="error", exc_info=True, graph=graph, step=step, status="error",
                error_type=type(err).__name__, ms=_ms(t0))
            raise
        log("step", graph=graph, step=step, status="ok", ms=_ms(t0), **_summary(out))
        return out

    return wrapper


# ---------- versions: which code, model, prompt, rules and data produced a result
def _hash(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:12]


def _code_version() -> str:
    sha = os.getenv("VERCEL_GIT_COMMIT_SHA")
    if sha:
        return sha[:7]
    try:
        git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, timeout=5).stdout.strip()
        sha = git("rev-parse", "--short", "HEAD")
        return (sha + ("+local-changes" if git("status", "--porcelain", "--untracked-files=no") else "")) or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


@functools.lru_cache(maxsize=1)
def versions() -> dict:
    import config
    from agent.llm import DEFAULT_MODEL
    from agent.prompts import PROMPT_VERSION
    data = hashlib.sha256()
    for f in sorted((ROOT / "data").glob("*.csv")):
        data.update(f.name.encode())
        data.update(f.read_bytes())
    return {"code": _code_version(), "model": DEFAULT_MODEL, "prompt": PROMPT_VERSION,
            "rules": _hash(json.dumps(config.RULES, sort_keys=True, default=str).encode()),
            "data": data.hexdigest()[:12]}


# ---------- LangSmith (optional)
def tracing_enabled() -> bool:
    return os.getenv("LANGSMITH_TRACING", "").lower() == "true" and bool(os.getenv("LANGSMITH_API_KEY"))


def run_config(name: str, configurable: dict | None = None, **metadata) -> dict:
    """Config for graph.invoke: names the run and tags it with the request id and versions, so a LangSmith
    trace can be found from a log line or an audit record."""
    v = versions()
    cfg = {"run_name": name, "tags": [f"code:{v['code']}", f"prompt:{v['prompt']}"],
           "metadata": {"request_id": REQUEST_ID.get(), **v, **{k: str(x) for k, x in metadata.items()}}}
    if configurable:
        cfg["configurable"] = configurable
    return cfg


def flush_traces():
    """Serverless functions can freeze right after the response. A request that called the model waits until its
    traces reach LangSmith. Any other request (plain-code graph runs: a claim, a review, a decision) lets them
    upload in the background, so the person deciding doesn't wait 0.5 s for an upload; an upload the freeze
    interrupts carries on with the next request."""
    if not tracing_enabled() or not (REQUEST_FLAGS.get() or {}).get("model_call"):
        return
    try:
        from langchain_core.tracers.langchain import wait_for_all_tracers
        wait_for_all_tracers()
    except Exception as err:                               # tracing must never break a request
        log("trace_flush_failed", level="warning", error_type=type(err).__name__)
