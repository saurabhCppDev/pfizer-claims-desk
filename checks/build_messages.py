"""Build messages/real_messages.json: the real situations in the case pack, as the tool's second inbox.

    .venv/Scripts/python.exe checks/build_messages.py        (needs pdftotext on PATH; run once, commit the JSON)

Two sources, copied as they are, nothing reworded:
  - 05_inbox_export.pdf: the Commercial Operations shared mailbox, 1 Aug to 16 Oct 2026 (plus one refiled message).
    Every message from the export: stockists, C&F agents, colleagues, circulars and notices alike.
  - voice-transcripts/*.txt: six WhatsApp voice notes and call recordings, transcribed and translated to English in
    the pack. The language each was spoken in comes from the pack's transcription check file.
The model reads these the way it reads claim emails (agent/email_reader.py, read_message); code answers them.
"""
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT.parent / "data-pack"
OUT = ROOT / "messages" / "real_messages.json"

HEAD = re.compile(r"^From: (?P<from>.*?) To: (?P<to>.*?)(?: Cc: (?P<cc>.*?))? Date: (?P<date>\w{3} \d{1,2} \w{3} \d{4}, \d{2}:\d{2}) "
                  r"Subject: (?P<subject>.*)$")
CODE = re.compile(r"\s*\((STK\d{4}|CF-[A-Z]\d{2})\)\s*$")
NOISE = re.compile(r"^(Fictional teaching material.*|Page \d+ of \d+|Pfizer Limited .{1,3} Confidential|CE-SNK-EXP-02)$")


def inbox() -> list[dict]:
    text = subprocess.run(["pdftotext", str(PACK / "05_inbox_export.pdf"), "-"], capture_output=True, check=True,
                          text=True, encoding="utf-8", errors="replace").stdout
    out, page, cur = [], 1, None
    for line in text.splitlines():
        line = line.strip()
        m_page = re.fullmatch(r"Page (\d+) of \d+", line)
        if m_page:
            page = int(m_page.group(1)) + 1
            continue
        m = HEAD.match(line)
        if m:
            cur = m.groupdict()
            code = CODE.search(cur["from"])
            when = datetime.strptime(cur["date"], "%a %d %b %Y, %H:%M")
            cur = {"message_id": f"MSG-{len(out) + 1:02d}", "channel": "email", "received_date": when.strftime("%d-%m-%Y"),
                   "received_time": when.strftime("%H:%M"), "from_name": CODE.sub("", cur["from"]).strip(),
                   "from_code": code.group(1) if code else "", "to": cur["to"], "cc": cur["cc"] or "",
                   "subject": cur["subject"].strip(), "body": [], "language": "English",
                   "source": f"05_inbox_export.pdf, page {page}"}
            out.append(cur)
            continue
        if cur is None or not line or NOISE.match(line):
            continue
        cur["body"].append(line)
    for m in out:
        m["body"] = "\n".join(m["body"])
        m["stockist_code"] = m["from_code"] if m["from_code"].startswith("STK") else ""     # the export names the code
    return out


def voice() -> list[dict]:
    check = json.loads((PACK / "voice-transcripts" / "ai_studio_code_combined.txt").read_text(encoding="utf-8"))
    language = {f["file_name"]: f["original_language"] for f in check["files"]}
    out = []
    for f in sorted((PACK / "voice-transcripts").glob("*.txt")):
        if f.name not in language:
            continue
        when = datetime.strptime(re.search(r"(20\d{6})", f.name).group(1), "%Y%m%d")
        audio = next((a.name for a in (PACK / "voice-notes").glob(f.stem + ".*")), "")
        call = f.name.startswith("CALL_REC")
        out.append({"channel": "call recording" if call else "WhatsApp voice note", "received_date": when.strftime("%d-%m-%Y"),
                    "received_time": "", "from_name": "", "from_code": "", "to": "", "cc": "",
                    "subject": "", "body": f.read_text(encoding="utf-8").strip(), "language": language[f.name],
                    "stockist_code": "", "source": f"voice-notes/{audio}, transcript voice-transcripts/{f.name}"})
    out.sort(key=lambda m: datetime.strptime(m["received_date"], "%d-%m-%Y"))
    for i, m in enumerate(out, 1):
        m["message_id"] = f"VOICE-{i:02d}"
    return out


def main():
    msgs = inbox() + voice()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"built_from": ["data-pack/05_inbox_export.pdf", "data-pack/voice-transcripts/*.txt"],
                               "messages": msgs}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {OUT.relative_to(ROOT)}: {sum(m['channel'] == 'email' for m in msgs)} emails, "
          f"{sum(m['channel'] != 'email' for m in msgs)} voice notes and calls")


if __name__ == "__main__":
    sys.exit(main())
