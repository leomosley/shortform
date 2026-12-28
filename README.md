# Shortform

Cut a video in CapCut, and this adds blurred bars, colour, motion blur and music, then exports it at 60fps.

## Setup

You need Windows, CapCut, [uv](https://docs.astral.sh/uv/), [ffmpeg](https://ffmpeg.org/) and, to download music, [yt-dlp](https://github.com/yt-dlp/yt-dlp). It has only been tested with an NVIDIA graphics card.

Create `local.json` in the repo with the folder for approved videos:

```json
{ "drive_folder": "G:/My Drive/videos" }
```

## Use it

1. Cut 1920x1080 clips on one track in a 9:16 CapCut project. Use only plain cuts and Slow Fades, with no text, music or effects. You can put pictures on the tracks above, such as a kill feed, with a Swing Bottom or Flash Shake entrance.
2. Open this repo in your agent and say "do 1216 (2)", using your project's name. To add music, name a song, paste a link, or put a file in `music/`. The levels are balanced for you.
3. Watch the video in `output/`, then ask for changes or approve it.

To change the look of every video, edit `styles/`.
