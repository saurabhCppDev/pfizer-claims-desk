"""Rebuild cache/saved_results.json.gz (see agent/saved.py). Run after any change to agent/, config.py, data/ or the
email cache; tests/test_saved.py fails until you do.

    .venv/Scripts/python.exe checks/build_saved.py

Everything is worked out through the same graphs the app uses, with saved results turned off. No model calls: the
inbox and the real messages come from the parse cache, and the build stops if any would need the model.
"""
import gzip
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

os.environ["SAVED_RESULTS"] = "off"                 # compute everything fresh
os.environ["OPENROUTER_API_KEY"] = ""               # never call the model from a build
os.environ.setdefault("LOG_LEVEL", "WARNING")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import data as D, message_graph as MG, money, network_graph as N, queue, saved  # noqa: E402


def main():
    t0 = time.perf_counter()
    D.warm()
    pending = [r["claim_no"] for r in D.list_claims(status="Pending", limit=500)]
    verdicts = queue.claim_verdicts(pending)
    inbox = queue.inbox_results()
    errors = [k for k, v in inbox.items() if v.get("error")]
    if errors:
        sys.exit(f"Stopped: {len(errors)} inbox emails need the model ({', '.join(errors[:5])}). Read them first.")
    msgs = MG.run_messages()
    errors = [r["message"]["message_id"] for r in msgs["messages"] if "error" in r]
    if errors:
        sys.exit(f"Stopped: {len(errors)} messages need the model ({', '.join(errors[:5])}). Read them first.")
    as_of = N.snapshot_dates()[-1]
    results = {"claim_verdicts": verdicts, "inbox": inbox, "network": {as_of: N.run(as_of)},
               "months": {m: money.month_run(m) for m in money.L4_MONTHS},
               "messages": {r["message"]["message_id"]: r for r in msgs["messages"]}}
    blob = {"fingerprint": saved.fingerprint(), "built": datetime.now().strftime("%d-%m-%Y %H:%M"), "results": D.plain(results)}
    raw = json.dumps(blob, ensure_ascii=False, separators=(",", ":")).encode()
    saved.FILE.parent.mkdir(exist_ok=True)
    saved.FILE.write_bytes(gzip.compress(raw, mtime=0))
    print(f"Wrote {saved.FILE.relative_to(ROOT)}: {len(verdicts)} verdicts, {len(inbox)} emails, network on {as_of}, "
          f"{len(results['months'])} months, {len(results['messages'])} messages; {len(raw) // 1024} KB raw, {saved.FILE.stat().st_size // 1024} KB saved; "
          f"fingerprint {blob['fingerprint']}; {time.perf_counter() - t0:.0f} s")


if __name__ == "__main__":
    main()
