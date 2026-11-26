"""Saved results of the slow runs, so a new server instance doesn't spend seconds recomputing them.

The extracts never change, so the verdict on every pending claim, the inbox summary, the network review and the
monthly claims runs and the answers to the real messages come out the same every time. `python checks/build_saved.py` works them out once, through the
same graphs, and writes cache/saved_results.json.gz next to the email cache.

They are used only when the file's fingerprint matches this instance's: the agent code, config.py, the seven CSVs, the
email parse cache and the model name. If anything differs the file is ignored and the app computes live, exactly as
before. tests/test_saved.py fails the build when the saved file no longer matches, so it is rebuilt with the change.
SAVED_RESULTS=off turns it off (the build script does this).
"""
import gzip
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

from agent import obs

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "cache" / "saved_results.json.gz"
INPUTS = ("agent/*.py", "config.py", "data/*.csv", "cache/parsed_emails.json", "messages/*.json")


def fingerprint() -> str:
    """What the saved results depend on. Line endings are normalised so a Windows checkout and Vercel agree."""
    from agent.llm import DEFAULT_MODEL
    h = hashlib.sha256(DEFAULT_MODEL.encode())
    for pattern in INPUTS:
        for f in sorted(ROOT.glob(pattern)):
            h.update(f.relative_to(ROOT).as_posix().encode())
            h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


@lru_cache(maxsize=1)
def _load() -> dict:
    if os.getenv("SAVED_RESULTS", "").lower() == "off":
        return {}
    if not FILE.exists():
        obs.log("saved_results", status="missing")
        return {}
    try:
        blob = json.loads(gzip.decompress(FILE.read_bytes()))
    except Exception as err:                                   # a broken file must never break the app
        obs.log("saved_results", level="warning", status="unreadable", error_type=type(err).__name__)
        return {}
    now = fingerprint()
    if blob.get("fingerprint") != now:
        obs.log("saved_results", level="warning", status="stale", saved=blob.get("fingerprint"), now=now)
        return {}
    obs.log("saved_results", status="used", built=blob.get("built"), sections=sorted(blob["results"]))
    return blob["results"]


def get(section: str) -> dict:
    """One section of the saved results ({} if the file is missing, stale or turned off)."""
    return _load().get(section, {})


def status() -> str:
    """For /api/health: are the saved results in use on this instance?"""
    if os.getenv("SAVED_RESULTS", "").lower() == "off":
        return "off"
    return "used" if _load() else ("missing" if not FILE.exists() else "stale")
