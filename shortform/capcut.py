import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

DRAFTS = Path(os.environ["LOCALAPPDATA"]) / "CapCut/User Data/Projects/com.lveditor.draft"
SECOND = 1_000_000
FADES = {"Slow Fade"}
ENTRANCES = {"Swing Bottom", "Flash Shake"}
MUTED = 1
UNCROPPED = {
    "upper_left_x": 0, "upper_left_y": 0, "upper_right_x": 1, "upper_right_y": 0,
    "lower_left_x": 0, "lower_left_y": 1, "lower_right_x": 1, "lower_right_y": 1,
}
# Bookkeeping CapCut adds to every clip, none of it changes the picture or sound
PLAIN_MATERIALS = {
    "videos", "canvases", "transitions", "material_animations", "placeholder_infos", "speeds",
    "sound_channel_mappings", "material_colors", "vocal_separations", "beats", "time_marks", "audio_fades",
}


class Clip(BaseModel):
    model_config = ConfigDict(frozen=True)
    source: Path
    source_start: float
    start: float
    length: float
    volume: float
    fade_after: float
    sound_fade_in: float = 0
    sound_fade_out: float = 0


# A picture on top of the video, such as a kill feed line. x and y run from -1 to 1, with 0 in the middle
class Overlay(BaseModel):
    model_config = ConfigDict(frozen=True)
    image: Path
    start: float
    length: float
    x: float
    y: float
    scale: float
    entrance: str | None
    entrance_length: float


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"Stopped: {message}")


def project_names() -> list[str]:
    return sorted(p.parent.name for p in DRAFTS.glob("*/draft_content.json"))


def load(name: str) -> dict[str, Any]:
    path = DRAFTS / name / "draft_content.json"
    require(path.is_file(), f'no CapCut project called "{name}"')
    return json.loads(path.read_text(encoding="utf-8"))


def is_vertical(draft: dict[str, Any]) -> bool:
    canvas = draft["canvas_config"]
    return canvas["width"] * 16 == canvas["height"] * 9


def unsupported(draft: dict[str, Any]) -> list[str]:
    tracks = [t for t in draft["tracks"] if t["segments"]]
    materials = draft["materials"]
    photos = {v["id"]: v for v in materials["videos"] if v["type"] == "photo"}
    main, layers = tracks[:1], tracks[1:]
    clips = [s for t in main for s in t["segments"]]
    pictures = [s for t in layers for s in t["segments"]]
    segments = [*clips, *pictures]
    picture_refs = {ref for s in pictures for ref in s["extra_material_refs"]}
    animations = [(m["id"] in picture_refs, a) for m in materials["material_animations"] for a in m["animations"]]
    extras = sorted(k for k, v in materials.items() if isinstance(v, list) and v and k not in PLAIN_MATERIALS)
    ends = [0, *(s["target_timerange"]["start"] + s["target_timerange"]["duration"] for s in clips)]
    problems = {
        "it is not 9:16": not is_vertical(draft),
        "it has no clips": not segments,
        "it has text, music or video on another track": any(s["material_id"] not in photos for s in pictures),
        f"it uses {', '.join(extras)}": bool(extras),
        "it has a muted, hidden or locked track":
            any(t["attribute"] != 0 for t in main) or any(t["attribute"] not in (0, MUTED) for t in layers),
        "it has a hidden clip": any(not s["visible"] for s in segments),
        "it has speed changes": any(s["speed"] != 1 or s["reverse"] for s in segments),
        "it has keyframes": any(s["common_keyframes"] for s in segments),
        "it has clip animations": any(not on_picture for on_picture, _ in animations),
        f"an overlay's animation is not {' or '.join(sorted(ENTRANCES))}": any(
            on_picture and (a["type"] != "in" or a["name"] not in ENTRANCES) for on_picture, a in animations),
        "it has a photo in the main track": any(s["material_id"] in photos for s in clips),
        "it has a moved clip": any(any(s["clip"]["transform"].values()) for s in clips if s["clip"]),
        "it has a rotated, flipped or see-through clip or overlay": any(is_altered(s["clip"]) for s in segments),
        "it has a stretched or cropped overlay": any(
            s["clip"]["scale"]["x"] != s["clip"]["scale"]["y"] or photos[s["material_id"]]["crop"] != UNCROPPED
            for s in pictures if s["material_id"] in photos),
        "it has a transition that is not Slow Fade": any(t["name"] not in FADES for t in materials["transitions"]),
        "it has gaps between clips": any(
            abs(s["target_timerange"]["start"] - end) > 2 for s, end in zip(clips, ends)),
    }
    return [message for message, found in problems.items() if found]


def is_altered(clip: dict[str, Any] | None) -> bool:
    if clip is None:
        return False
    return any([clip["rotation"], *clip["flip"].values(), clip["alpha"] != 1])


def load_supported(name: str) -> dict[str, Any]:
    draft = load(name)
    problems = unsupported(draft)
    require(not problems, f'"{name}" can\'t be rendered yet because {"; ".join(problems)}')
    return draft


def read_overlays(name: str) -> list[Overlay]:
    draft = load_supported(name)
    paths = {v["id"]: Path(v["path"]) for v in draft["materials"]["videos"]}
    entrances = {m["id"]: a for m in draft["materials"]["material_animations"] for a in m["animations"]}
    layers = [t["segments"] for t in draft["tracks"] if t["segments"]][1:]

    def read(segment: dict[str, Any]) -> Overlay:
        entrance = next((entrances[ref] for ref in segment["extra_material_refs"] if ref in entrances), None)
        return Overlay(
            image=paths[segment["material_id"]],
            start=segment["target_timerange"]["start"] / SECOND,
            length=segment["target_timerange"]["duration"] / SECOND,
            x=segment["clip"]["transform"]["x"],
            y=segment["clip"]["transform"]["y"],
            scale=segment["clip"]["scale"]["x"],
            entrance=entrance["name"] if entrance else None,
            entrance_length=entrance["duration"] / SECOND if entrance else 0,
        )

    return [read(s) for segments in layers for s in segments]


def read_clips(name: str) -> list[Clip]:
    draft = load_supported(name)
    paths = {v["id"]: Path(v["path"]) for v in draft["materials"]["videos"]}
    fades = {t["id"]: t["duration"] / SECOND for t in draft["materials"]["transitions"]}
    sound_fades = {f["id"]: f for f in draft["materials"].get("audio_fades", [])}

    def sound_fade(segment: dict[str, Any], side: str) -> float:
        return sum(sound_fades[ref][side] for ref in segment["extra_material_refs"] if ref in sound_fades) / SECOND

    segments = next(t["segments"] for t in draft["tracks"] if t["segments"])
    clips = [Clip(
        source=paths[s["material_id"]],
        source_start=s["source_timerange"]["start"] / SECOND,
        start=s["target_timerange"]["start"] / SECOND,
        length=s["target_timerange"]["duration"] / SECOND,
        volume=s["volume"],
        fade_after=sum(fades.get(ref, 0) for ref in s["extra_material_refs"]),
        sound_fade_in=sound_fade(s, "fade_in_duration"),
        sound_fade_out=sound_fade(s, "fade_out_duration"),
    ) for s in segments]
    missing = sorted({c.source.name for c in clips if not c.source.is_file()})
    require(not missing, f"these recordings are missing: {', '.join(missing)}")
    require(clips[-1].fade_after == 0, "the last clip has a fade with nothing after it")
    return clips
