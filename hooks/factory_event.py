"""Content Factory hook: log what Claude Code does to reel files.

Runs on PostToolUse and Stop. Reads the hook JSON on stdin and appends one line
to data/events.jsonl (or FACTORY_LOG). Privacy rule: a tool step is logged ONLY
when it touches a reel day folder (YYYY-MM-DD-film or YYYY-MM-DD-scripts), so
nothing else you do with Claude reaches the log. Never blocks and never fails
the tool call.
"""
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.environ.get("FACTORY_LOG") or os.path.join(ROOT, "data", "events.jsonl")

REELS = re.compile(r"(?:^|[\\/\"])(\d{4}-\d{2}-\d{2})-(film|scripts)(?=[\\/\"]|$)", re.I)
NUM = re.compile(r"(?:build_|plan_|work-|final[\\/]+|raw[\\/]+|scripts[\\/]+|film[\\/]+)(\d{2})(?=[-_.])", re.I)


def reel_of(text):
    m = REELS.search(text)
    if not m:
        return None, False
    rest = text[m.start():]
    n = NUM.search(rest)
    if not n:
        # cd into the film folder, then a bare "build_04_x.py" etc.
        n = re.search(r"\b(?:build|plan)_(\d{2})", rest)
    return (f"{m.group(1)}/{n.group(1)}" if n else None), True


def describe(tool, inp):
    base = lambda p: os.path.basename(str(p or "").replace("\\", "/"))
    if tool in ("Bash", "PowerShell"):
        cmd = str(inp.get("command", ""))
        kind = "render" if re.search(r"ffmpeg|remotion|build_\d|render", cmd, re.I) else "tool"
        if re.search(r"gate", cmd, re.I):
            kind = "gate"
        return (inp.get("description") or cmd.splitlines()[0] if cmd else tool), kind
    if tool in ("Edit", "Write", "NotebookEdit"):
        return f"Editing {base(inp.get('file_path'))}", "edit"
    if tool == "Read":
        return f"Reading {base(inp.get('file_path'))}", "read"
    if tool in ("Glob", "Grep"):
        return f"Searching {inp.get('pattern', '')}", "read"
    return tool, "tool"


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return
    event = data.get("hook_event_name", "")
    sid = str(data.get("session_id", ""))[:6]
    row = {"at": round(time.time(), 2), "agent": "claude", "session": sid}
    if event == "Stop":
        row.update(kind="turn_end", reel=None, text="")
    else:
        inp = data.get("tool_input") or {}
        blob = json.dumps(inp, ensure_ascii=False)
        reel, touches = reel_of(blob)
        if not touches:
            return  # privacy: not a reel file, never logged
        text, kind = describe(data.get("tool_name", ""), inp)
        row.update(kind=kind, reel=reel, text=str(text)[:140])
        p = inp.get("file_path") or ""
        if p and REELS.search(p):
            row["path"] = p
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
