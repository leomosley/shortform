import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from shortform.blur import MotionBlur, blurred_clip
from shortform.capcut import Clip, require

WIDTH, HEIGHT = 1080, 1920
MUSIC_FADE_OUT = 0.8


class Style(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    fps: int = Field(ge=24, le=60)
    gameplay_height: int = Field(ge=608, le=HEIGHT, multiple_of=2)
    bar_blur: float = Field(gt=0)
    saturation: float = Field(ge=0, le=3)
    sharpen: float = Field(ge=0, le=2)
    curve: list[tuple[float, float]] = Field(min_length=2)
    motion_blur: MotionBlur


class Song(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    file: str
    start: float = Field(ge=0)
    volume: float = Field(gt=0, le=2)


class Part(BaseModel):
    model_config = ConfigDict(frozen=True)
    path: Path
    at: int
    frames: int
    lead: float
    half_before: float
    half_after: float
    volume: float


def make_part(clip: Clip, fade_before: float, style: Style) -> Part:
    fps = style.fps
    at = round(clip.start * fps)
    frames = round((clip.start + clip.length) * fps) - at
    half_before, half_after = (round(fade * fps / 2) / fps for fade in (fade_before, clip.fade_after))
    # Extra footage either side of the cut, for fades to overlap and blur to settle
    handle = max(0.5, half_before + 0.1, half_after + 0.1)
    lead = min(handle, clip.source_start)
    require(lead >= half_before, f"{clip.source.name} starts too early for the fade before it, trim its start a little")
    require(half_before + half_after <= frames / fps, "a clip is shorter than the fades around it")
    path = blurred_clip(clip.source, clip.source_start - lead, frames / fps + lead + handle, fps, style.motion_blur)
    return Part(path=path, at=at, frames=frames, lead=lead, half_before=half_before, half_after=half_after,
                volume=clip.volume)


def trim(index: int, part: Part, fps: int) -> list[str]:
    window = (f"start={part.lead - part.half_before:.6f}:"
              f"duration={part.frames / fps + part.half_before + part.half_after:.6f}")
    return [
        f"[{index}:v]fps={fps},tpad=stop_mode=clone:stop_duration=1,trim={window},setpts=PTS-STARTPTS,settb=1/{fps}[v{index}]",
        f"[{index}:a]aresample=48000,apad=pad_dur=1,atrim={window},asetpts=PTS-STARTPTS,volume={part.volume}[a{index}]",
    ]


# Clips up to each fade are joined first, then the joined sections are faded together
def join(parts: list[Part], fps: int) -> list[str]:
    breaks = [i + 1 for i, p in enumerate(parts) if p.half_after]
    sections = [range(a, b) for a, b in zip([0, *breaks], [*breaks, len(parts)])]
    joined = [
        f"{''.join(f'[v{i}][a{i}]' for i in section)}concat=n={len(section)}:v=1:a=1[jv{n}][ja{n}];"
        f"[jv{n}]settb=1/{fps},fps={fps}[sv{n}]"
        for n, section in enumerate(sections)
    ]
    fades = [
        f"[{'sv0' if n == 1 else f'fv{n - 1}'}][sv{n}]xfade=transition=fade:duration={2 * parts[b].half_before:.6f}:"
        f"offset={parts[b].at / fps - parts[b].half_before:.6f}[fv{n}];"
        f"[{'ja0' if n == 1 else f'fa{n - 1}'}][ja{n}]acrossfade=d={2 * parts[b].half_before:.6f}[fa{n}]"
        for n, b in enumerate(breaks, 1)
    ]
    last = len(breaks)
    names = (f"fv{last}", f"fa{last}") if last else ("sv0", "ja0")
    return [*joined, *fades, f"[{names[0]}]null[cut]", f"[{names[1]}]anull[game]"]


def look(style: Style) -> list[str]:
    curve = " ".join(f"{x:g}/{y:g}" for x, y in style.curve)
    return [
        f"[cut]curves=all='{curve}',eq=saturation={style.saturation},unsharp=5:5:{style.sharpen},split[p][q]",
        f"[p]scale=-2:{HEIGHT}:flags=lanczos,crop={WIDTH}:{HEIGHT},gblur=sigma={style.bar_blur}[bars]",
        f"[q]scale=-2:{style.gameplay_height}:flags=lanczos,crop={WIDTH}:{style.gameplay_height}[gameplay]",
        f"[bars][gameplay]overlay=0:{(HEIGHT - style.gameplay_height) // 2},format=yuv420p[vout]",
    ]


def sound(song: Song | None, index: int, seconds: float) -> list[str]:
    if song is None:
        return ["[game]anull[aout]"]
    return [
        f"[{index}:a:0]atrim=start={song.start}:duration={seconds:.6f},asetpts=PTS-STARTPTS,aresample=48000,"
        f"volume={song.volume},afade=t=out:st={seconds - MUSIC_FADE_OUT:.6f}:d={MUSIC_FADE_OUT}[song]",
        "[game][song]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:level=false[aout]",
    ]


def render(clips: list[Clip], style: Style, song: Song | None, music: Path, target: Path) -> None:
    require(song is None or (music / song.file).is_file(), f"put {song.file if song else ''} in the music folder first")
    parts = []
    for number, (clip, before) in enumerate(zip(clips, [0, *(c.fade_after for c in clips)]), 1):
        print(f"Clip {number} of {len(clips)}", flush=True)
        parts.append(make_part(clip, before, style))
    seconds = (parts[-1].at + parts[-1].frames) / style.fps
    graph = [line for i, p in enumerate(parts) for line in trim(i, p, style.fps)]
    graph += [*join(parts, style.fps), *look(style), *sound(song, len(parts), seconds)]
    files = [p.path for p in parts] + ([music / song.file] if song else [])
    target.parent.mkdir(exist_ok=True)
    partial = target.with_suffix(".partial.mp4")
    print("Exporting", flush=True)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *(arg for f in files for arg in ("-i", str(f))),
         "-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]", "-r", str(style.fps),
         "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-profile:v", "high",
         "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
         "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-movflags", "+faststart", str(partial)], check=True)
    partial.replace(target)
