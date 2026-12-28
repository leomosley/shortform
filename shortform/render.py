import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from shortform.blur import Footage, MotionBlur, blur, count_frames, cut, install_blur
from shortform.capcut import Clip, Overlay, require
from shortform.music import Song, add_song, loudness, master
from shortform.overlay import add_overlays, draw_overlay
from shortform.progress import Beat, run_watched

WIDTH, HEIGHT = 1080, 1920
# Rough seconds of work for each second of video, used for the time estimate
BLUR_COST, EXPORT_COST, FIXED_COST = 4.5, 2, 15

type Curve = list[tuple[float, float]]

FLAT: Curve = [(0, 0), (1, 1)]


class Style(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    fps: int = Field(ge=24, le=60)
    gameplay_height: int = Field(ge=608, le=HEIGHT, multiple_of=2)
    bar_blur: float = Field(gt=0)
    saturation: float = Field(ge=0, le=3)
    sharpen: float = Field(ge=0, le=2)
    curve: Curve = Field(min_length=2)
    # Tints, applied before the main curve
    red: Curve = Field(default=FLAT, min_length=2)
    green: Curve = Field(default=FLAT, min_length=2)
    blue: Curve = Field(default=FLAT, min_length=2)
    motion_blur: MotionBlur
    # LUFS for the whole video, then dB for the song against the game sound and its dip
    loudness: float = Field(ge=-30, le=-9)
    music_level: float = Field(ge=-20, le=20)
    music_duck: float = Field(ge=0, le=20)


class Part(BaseModel):
    model_config = ConfigDict(frozen=True)
    footage: Footage
    at: int
    frames: int
    lead: int
    half_before: int
    half_after: int
    volume: float
    sound_fade_in: float
    sound_fade_out: float

    @property
    def first(self) -> int:
        return self.lead - self.half_before

    @property
    def last(self) -> int:
        return self.lead + self.frames + self.half_after


def make_part(clip: Clip, fade_before: float, style: Style) -> Part:
    fps = style.fps
    at = round(clip.start * fps)
    frames = round((clip.start + clip.length) * fps) - at
    half_before, half_after = (round(fade * fps / 2) for fade in (fade_before, clip.fade_after))
    # Extra footage either side of the cut, for fades to overlap and blur to settle
    handle = max(fps // 2, half_before + fps // 10, half_after + fps // 10)
    lead = min(handle, int(clip.source_start * fps))
    require(lead >= half_before, f"{clip.source.name} starts too early for the fade before it, trim its start a little")
    require(half_before + half_after <= frames, "a clip is shorter than the fades around it")
    footage = Footage(source=clip.source, start=clip.source_start - lead / fps, length=(frames + lead + handle) / fps,
                      fps=fps, blur=style.motion_blur)
    return Part(footage=footage, at=at, frames=frames, lead=lead, half_before=half_before, half_after=half_after,
                volume=clip.volume, sound_fade_in=clip.sound_fade_in, sound_fade_out=clip.sound_fade_out)


def make_parts(clips: list[Clip], style: Style) -> list[Part]:
    fades_before = [0, *(c.fade_after for c in clips)]
    return [make_part(clip, before, style) for clip, before in zip(clips, fades_before)]


def estimate(parts: list[Part], style: Style) -> float:
    waiting = {p.footage.blurred: p.footage.length for p in parts if not p.footage.blurred.is_file()}
    return FIXED_COST + BLUR_COST * sum(waiting.values()) + EXPORT_COST * sum(p.frames for p in parts) / style.fps


# Clips up to each fade are joined first, then the joined sections are faded together
def sections(parts: list[Part]) -> tuple[list[int], list[range]]:
    breaks = [i + 1 for i, p in enumerate(parts) if p.half_after]
    return breaks, [range(a, b) for a, b in zip([0, *breaks], [*breaks, len(parts)])]


def join_video(parts: list[Part], fps: int) -> list[str]:
    breaks, groups = sections(parts)
    trims = [f"[{i}:v]fps={fps},tpad=stop_mode=clone:stop_duration=1,settb=1/{fps},setpts=N,"
             f"trim=start_frame={p.first}:end_frame={p.last},setpts=N[v{i}]" for i, p in enumerate(parts)]
    joined = [f"{''.join(f'[v{i}]' for i in group)}concat=n={len(group)}:v=1:a=0,settb=1/{fps},fps={fps}[s{n}]"
              for n, group in enumerate(groups)]
    fades = [f"[{'s0' if n == 1 else f'f{n - 1}'}][s{n}]xfade=transition=fade:duration={2 * parts[b].half_before / fps:.6f}:"
             f"offset={(parts[b].at - parts[b].half_before) / fps:.6f}[f{n}]" for n, b in enumerate(breaks, 1)]
    return [*trims, *joined, *fades, f"[{f'f{len(breaks)}' if breaks else 's0'}]null[cut]"]


def sound_fades(part: Part, fps: int) -> str:
    out_at = (part.last - part.first) / fps - part.sound_fade_out
    fade_in = f",afade=t=in:d={part.sound_fade_in:.6f}" if part.sound_fade_in else ""
    fade_out = f",afade=t=out:st={out_at:.6f}:d={part.sound_fade_out:.6f}" if part.sound_fade_out else ""
    return fade_in + fade_out


def join_sound(parts: list[Part], fps: int) -> list[str]:
    breaks, groups = sections(parts)
    trims = [f"[{i}:a]aresample=48000,apad=pad_dur=1,atrim=start={p.first / fps:.6f}:duration={(p.last - p.first) / fps:.6f},"
             f"asetpts=PTS-STARTPTS,volume={p.volume}{sound_fades(p, fps)}[a{i}]" for i, p in enumerate(parts)]
    joined = [f"{''.join(f'[a{i}]' for i in group)}concat=n={len(group)}:v=0:a=1[s{n}]" for n, group in enumerate(groups)]
    fades = [f"[{'s0' if n == 1 else f'f{n - 1}'}][s{n}]acrossfade=d={2 * parts[b].half_before / fps:.6f}[f{n}]"
             for n, b in enumerate(breaks, 1)]
    return [*trims, *joined, *fades, f"[{f'f{len(breaks)}' if breaks else 's0'}]anull[aout]"]


def points(curve: Curve) -> str:
    return "'" + " ".join(f"{x:g}/{y:g}" for x, y in curve) + "'"


def look(style: Style, target: str) -> list[str]:
    curves = f"master={points(style.curve)}:r={points(style.red)}:g={points(style.green)}:b={points(style.blue)}"
    return [
        f"[cut]curves={curves},eq=saturation={style.saturation},unsharp=5:5:{style.sharpen},split[p][q]",
        f"[p]scale=-2:{HEIGHT}:flags=lanczos,crop={WIDTH}:{HEIGHT},gblur=sigma={style.bar_blur}[bars]",
        f"[q]scale=-2:{style.gameplay_height}:flags=lanczos,crop={WIDTH}:{style.gameplay_height}[gameplay]",
        f"[bars][gameplay]overlay=0:{(HEIGHT - style.gameplay_height) // 2},format=yuv420p[{target}]",
    ]


def ffmpeg(files: list[Path], graph: list[str], options: list[str], target: Path, beat: Beat) -> None:
    inputs = [arg for file in files for arg in ("-i", str(file))]
    run_watched(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(graph), *options, str(target)], target, beat)


def sound_seconds(path: Path) -> float:
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                                          "stream=duration", "-of", "csv=p=0", str(path)], text=True).strip().strip(","))


def mix_sound(parts: list[Part], style: Style, song: Song | None, music: Path, seconds: float, sound: Path, beat: Beat) -> None:
    game, mixed = sound.with_suffix(".game.wav"), sound.with_suffix(".mixed.wav")
    wav = ["-map", "[aout]", "-c:a", "pcm_f32le", "-ar", "48000"]
    ffmpeg([p.footage.cut for p in parts], join_sound(parts, style.fps), wav, game, beat)
    if song:
        file = music / song.file
        graph = add_song(song.start, seconds, loudness(file, song.start, seconds), loudness(game, 0, seconds),
                         style.music_level, style.music_duck)
        ffmpeg([game, file], graph, wav, mixed, beat)
    before = mixed if song else game
    ffmpeg([before], master(loudness(before, 0, seconds), style.loudness),
           ["-map", "[aout]", "-c:a", "aac", "-b:a", "320k", "-ar", "48000"], sound, beat)
    require(abs(sound_seconds(sound) - seconds) < 0.1, "the sound came out a different length from the video")
    game.unlink()
    mixed.unlink(missing_ok=True)


def render(parts: list[Part], overlays: list[Overlay], style: Style, song: Song | None, music: Path, target: Path,
           beat: Beat) -> None:
    require(song is None or (music / song.file).is_file(), f"put {song.file if song else ''} in the music folder first")
    target.parent.mkdir(exist_ok=True)
    frames = parts[-1].at + parts[-1].frames
    seconds = frames / style.fps
    require(song is None or sound_seconds(music / song.file) >= song.start + seconds,
            "the song ends before the video does, pick an earlier start or a longer song")
    footage = list({p.footage.cut: p.footage for p in parts}.values())
    sound, test, partial = (target.with_suffix(end) for end in (".sound.m4a", ".test.mp4", ".partial.mp4"))
    install_blur(beat)
    beat("Cutting clips")
    for piece in footage:
        cut(piece, beat)
    # A recording can end during a fade, where the last frame is held, but never during the clip itself
    for part in parts:
        require(count_frames(part.footage.cut) >= part.lead + part.frames - 1, f"{part.footage.source.name} ends before its clip does")

    # The sound and a short test come first, so a broken edit stops before the slow part
    beat("Mixing sound")
    cuts = [p.footage.cut for p in parts]
    mix_sound(parts, style, song, music, seconds, sound, beat)
    beat("Testing the picture")
    drawings = target.with_suffix(".overlays")
    shutil.rmtree(drawings, ignore_errors=True)
    pictures = [draw_overlay(o, style.gameplay_height, (WIDTH, HEIGHT), style.fps, drawings / str(i))
                for i, o in enumerate(overlays)]
    graph = [*join_video(parts, style.fps), *look(style, "graded" if overlays else "vout"),
             *add_overlays(overlays, len(parts), style.fps, "graded", "vout")]
    ffmpeg([*cuts, *pictures], graph, ["-map", "[vout]", "-frames:v", str(style.fps), "-c:v", "libx264", "-preset", "ultrafast"], test, beat)

    def blur_one(numbered: tuple[int, Footage]) -> None:
        beat(f"Blurring clip {numbered[0]} of {len(footage)}")
        blur(numbered[1], beat)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(blur_one, enumerate(footage, 1)))
    beat("Exporting")
    ffmpeg([*(p.footage.blurred for p in parts), *pictures, sound], graph,
           ["-map", "[vout]", "-map", f"{len(parts) + len(pictures)}:a", "-r", str(style.fps), "-c:v", "libx264", "-preset", "slow",
            "-crf", "16", "-profile:v", "high", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-c:a", "copy", "-movflags", "+faststart"], partial, beat)
    require(count_frames(partial) == frames, f"the video has {count_frames(partial)} frames instead of {frames}")
    partial.replace(target)
    sound.unlink()
    test.unlink()
    shutil.rmtree(drawings, ignore_errors=True)
