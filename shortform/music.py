import json
import re
import shutil
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from shortform.capcut import require
from shortform.progress import Beat, run_watched, slug

FADE_OUT = 0.8
# Anything quieter than this counts as silence
SILENCE = -60
# How far game sound must rise above its own average before the song dips
DUCK_ABOVE = 3
# Leaves room for the overshoot that AAC adds, up to 1.7dB in testing
PEAK = -3
YT_DLP = ["yt-dlp", "--ignore-config", "--no-playlist", "--js-runtimes", "node"]


class Song(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    file: str
    start: float = Field(ge=0)


class Track(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    title: str
    channel: str | None = None
    duration: float | None = None
    webpage_url: str | None = None
    url: str | None = None
    is_live: bool | None = None


class SearchResults(BaseModel):
    entries: list[Track]


def yt_dlp_json(*arguments: str) -> str:
    require(shutil.which("yt-dlp") is not None, "install yt-dlp first with: winget install yt-dlp")
    try:
        result = subprocess.run([*YT_DLP, "-J", *arguments], capture_output=True, stdin=subprocess.DEVNULL, timeout=90)
    except subprocess.TimeoutExpired:
        raise SystemExit("Stopped: yt-dlp did not answer for 90s") from None
    require(result.returncode == 0, f"yt-dlp failed: {result.stderr.decode(errors='replace').strip()[-800:]}")
    return result.stdout.decode()


def search(words: str) -> list[Track]:
    return SearchResults.model_validate_json(yt_dlp_json("--flat-playlist", "--", f"ytsearch5:{words}")).entries


def fetch(link: str, folder: Path, beat: Beat) -> Path:
    require(link.startswith(("https://", "http://")), "give a link to one song, or use search to find one")
    track = Track.model_validate_json(yt_dlp_json("-f", "bestaudio/best", "--", link))
    require(not track.is_live, "that link is a live stream, not a song")
    target = folder / f"{slug(f'{track.title} {track.id}')}.mp3"
    if target.is_file():
        return target
    folder.mkdir(exist_ok=True)
    download, partial = target.with_suffix(".download"), target.with_suffix(".partial.mp3")
    try:
        beat(f"Downloading {track.title}")
        run_watched([*YT_DLP, "--no-part", "--fixup", "never", "-f", "bestaudio/best", "-o", str(download).replace("%", "%%"), "--", link],
                    download, beat)
        beat("Converting to mp3")
        run_watched(["ffmpeg", "-v", "error", "-y", "-i", str(download), "-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", "320k",
                     str(partial)], partial, beat)
        partial.replace(target)
    finally:
        download.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)
    return target


# Average loudness in LUFS, or -inf for silence
def loudness(path: Path, start: float, seconds: float) -> float:
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-ss", f"{start:.6f}", "-t", f"{seconds:.6f}", "-i", str(path),
                             "-map", "0:a:0", "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                            capture_output=True, stdin=subprocess.DEVNULL, timeout=90)
    report = re.search(r"\{[^{}]*\}", result.stderr.decode(errors="replace"))
    require(result.returncode == 0 and report is not None, f"could not measure how loud {path.name} is")
    return float(json.loads(report.group())["input_i"])


# Sets the song against the game sound, and dips it by up to `duck` dB when the game gets loud
def add_song(start: float, seconds: float, song: float, game: float, level: float, duck: float) -> list[str]:
    require(song > SILENCE, "that part of the song is silent, pick another start")
    anchor = game if game > SILENCE else song - level
    threshold = min(1, max(0.001, 10 ** ((anchor + DUCK_ABOVE) / 20)))
    return [
        "[0:a]asplit[game][key]",
        f"[1:a:0]atrim=start={start:.6f}:duration={seconds:.6f},asetpts=PTS-STARTPTS,aresample=48000,"
        f"aformat=channel_layouts=stereo,volume={anchor + level - song:.2f}dB[song]",
        f"[song][key]sidechaincompress=threshold={threshold:.6f}:ratio=20:attack=10:release=300:mix={1 - 10 ** (-duck / 20):.4f},"
        f"afade=t=out:st={seconds - FADE_OUT:.6f}:d={FADE_OUT}[ducked]",
        "[game][ducked]amix=inputs=2:duration=first:normalize=0[aout]",
    ]


def master(mix: float, target: float) -> list[str]:
    gain = target - mix if mix > SILENCE else 0
    return [f"[0:a]volume={gain:.2f}dB,aresample=192000,alimiter=limit={PEAK}dB:level=false,aresample=48000[aout]"]
