---
name: shortform
description: Turn an already cut 9:16 CapCut project into a finished video with the saved style, motion blur and music. Use when asked to "do", render, re-edit or restyle a CapCut project, change a finished video, check on a render, or approve one.
---

# Shortform

Run commands from the repo root.

1. If the project name is unclear, run `uv run -m shortform list`. Only projects marked `ready` can be rendered.
2. Read the project's record in `projects/` if there is one. It holds the style, tweaks and song used last time.
3. Render in the background, because it takes a few minutes:
   `uv run -m shortform render "1216 (2)"`
   - Add music with `--song "file.mp3" --song-start 8`. The file must be in `music/`. If it isn't, get it as described below.
   - The look is `clean` unless you pick another, such as `--style vibrant`.
4. Show progress as described below.
5. Look at a few frames of `output/<name>.mp4`, then show the user the video.
6. For changes, edit `tweaks` in the record using the same keys as the style file, then render again. For example, `"tweaks": { "motion_blur": { "amount": 1 } }`. If the user wants the change on every video, edit the style file instead.
7. Only when the user approves the video:
   - Run `uv run -m shortform approve "1216 (2)"` to copy it to Drive.
   - Commit the record, plus the style if it changed, and push.

If a command prints `Stopped:`, tell the user why and what to change in CapCut. Don't work around it.

## Music

- If the user gives a link, run `uv run -m shortform fetch "https://..."`. It saves an mp3 in `music/` and prints its file name.
- If they only name a song, run `uv run -m shortform search "artist title"` and fetch the clear match. If there isn't one, or they only describe a mood, show the results and let them choose.
- If the song may be copyrighted, tell the user once that platforms can mute or claim the video.
- Levels are measured on every render, so never edit the mp3 to change its volume. Change these keys instead, in `tweaks` for one video or in the style for all:
  - `music_level`: how many dB louder the song is than the game sound. Lower it if the music drowns out the game.
  - `music_duck`: the most the song dips, in dB, when the game gets loud. 0 turns it off.
  - `loudness`: how loud the whole video is, in LUFS.

## Showing progress

- Right after starting a render, run `uv run -m shortform status "1216 (2)"`. It prints the real progress and the path of a progress page.
- Show that page in chat once, with `html_render` in T3 Code. It moves by itself, so don't send messages for each step.
- The page is only an estimate. When the user asks how it's going, run `status` again and answer from that.
- Message the user only when the render finishes, stops, needs a decision, or runs well past its estimate. In that last case, show a fresh page.
- The render stops itself if a step writes nothing for 90 seconds. When a render stops, look into it straight away. Don't wait for the user to ask.
