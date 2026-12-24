# Shortform

Turns a CapCut project that is already cut into a finished 9:16 video. To make a video, use the skill in `.claude/skills/shortform/SKILL.md`.

- This repo is public. Never commit videos, songs, `local.json`, email addresses, full local paths or Drive links.
- Never write to CapCut's files. `capcut.py` only reads them.
- The cuts, order, lengths and fades belong to the user. Never change them.
- If a project uses something the renderer can't do, stop and say so. Never drop it silently.
- Looks belong in `styles/`, one-off changes in a record's `tweaks`. Neither belongs in the code.
- Run every long command through `run_watched`, so a hung step stops the render instead of waiting forever.
- After changing `blur.py` or `render.py`, re-render a project and look at the result.
