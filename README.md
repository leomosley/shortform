# Shortform

Cut a video in CapCut, then let this add the finished look: zoomed-out framing with blurred bars, vibrant colour, motion blur, music and a 60fps export.

## Setup

You need Windows, a graphics card that supports Vulkan, CapCut, [uv](https://docs.astral.sh/uv/) and [ffmpeg](https://ffmpeg.org/).

Create `local.json` in the repo with the folder that approved videos are copied to:

```json
{ "drive_folder": "G:/My Drive/videos" }
```

The first render downloads [RIFE](https://github.com/nihui/rife-ncnn-vulkan) (430MB), which makes the in-between frames for the motion blur.

## Use it

1. Cut the video in a 9:16 CapCut project and save it.
2. Open this repo in your agent and say "do 1216 (2)", using your project's name.
3. Watch the video and ask for changes, or approve it.

You can also run it yourself:

```
uv run -m shortform list
uv run -m shortform render "1216 (2)" --song "song.mp3" --song-start 8
uv run -m shortform approve "1216 (2)"
```

## What goes where

- `styles/`: the looks. Edit one or add a new one.
- `projects/`: one record per video with its cuts, style, tweaks and song.
- `music/` and `output/`: songs and finished videos. These stay on your PC.
- `.cache/`: RIFE and blurred clips. Safe to delete, but the next render will be slower.

## Limits

It works with one track of 1920x1080 clips, each up to 20 seconds, with plain cuts and Slow Fades. It stops if the project has overlays, text, music, speed changes, keyframes or effects.
