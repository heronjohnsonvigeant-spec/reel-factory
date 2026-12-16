# Content Factory

A live 3D factory floor for your reels. Every reel is a card that moves from station to station (Idea, Script, Filmed, Editing, Rendering, Review, Delivered, Posted) as real files show up. Little robots walk the floor while Claude Code (and Codex) work on each reel, and you can open any card to watch the latest cut right there.

Nothing is faked: a card moves only because a file exists, and a robot moves only because Claude Code really touched that reel.

## What you need
- Python 3.10 or newer
- [Claude Code](https://claude.com/claude-code) (for the robots; the board works without it)

## 1. Get it running (2 minutes)
```
git clone https://github.com/heronjohnsonvigeant-spec/reel-factory.git
cd reel-factory
pip install -r requirements.txt
python factory.py
```
Open http://127.0.0.1:8793. You'll see the sample day in `example/reels`.

## 2. Point it at your own reels
```
python factory.py --reels "C:/path/to/your/reels"
```
(or set the `FACTORY_REELS` environment variable). It only reads that folder, and it only listens on your own computer.

Name your folders and files like this, one folder pair per filming day:
```
reels/
  2026-01-01-scripts/
    01-factory-v1.txt        # script for reel 01 (NN-name-vN.txt)
    SLATE_2026-01-01.txt     # optional: lines like  #3: "Idea title"  show up at Idea
  2026-01-01-film/
    raw/01-factory.mp4       # raw take        -> Filmed
    build_01_factory.py      # any build_NN_ / plan_NN file -> Editing
    final/01-factory-v1.mp4  # finished cut    -> Review (click the card to watch it)
```
Mark the last two stations yourself:
```
python factory.py note 2026-01-01/01 delivered
python factory.py note 2026-01-01/01 posted
```

## 3. Make the robots move (Claude Code hook)
Add this to `.claude/settings.json` in the project where you edit reels, with the full path to this repo's `hooks/factory_event.py`. Set `FACTORY_LOG` to the same `data/events.jsonl` the board reads (by default `reel-factory/data/events.jsonl`) if you run Claude from another folder:
```json
{
  "hooks": {
    "PostToolUse": [
      { "matcher": "*", "hooks": [ { "type": "command", "command": "python /full/path/to/reel-factory/hooks/factory_event.py" } ] }
    ],
    "Stop": [
      { "hooks": [ { "type": "command", "command": "python /full/path/to/reel-factory/hooks/factory_event.py" } ] }
    ]
  }
}
```
The hook writes to `reel-factory/data/events.jsonl` (or `FACTORY_LOG`). It only logs steps that touch a reel day folder (`YYYY-MM-DD-film` or `YYYY-MM-DD-scripts`), so nothing else you do in Claude ends up in the log. It never blocks a tool call.

File changes that no Claude step explains get credited to the Codex robot, so if you use Codex too, it shows up on the floor on its own.

## Phone view (optional)
```
python factory.py --reels PATH --lan
```
prints a private link you can open on your phone on the same Wi-Fi.

---
Built by Heron. If you set it up, I'd love to see your floor.
