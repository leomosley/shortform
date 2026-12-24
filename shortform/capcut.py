import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

DRAFTS = Path(os.environ["LOCALAPPDATA"]) / "CapCut/User Data/Projects/com.lveditor.draft"
SECOND = 1_000_000
FADES = {"Slow Fade"}
# Motion blur needs about 1,000 temporary images for every second
MAX_CLIP_SECONDS = 20
# Bookkeeping CapCut adds to every clip, none of it changes the picture or sound
PLAIN_MATERIALS = {
    "videos", "canvases", "transitions", "material_animations", "placeholder_infos", "speeds",
    "sound_channel_mappings", "material_colors", "vocal_separations", "beats", "time_marks",
}


class Clip(BaseModel):
    model_config = ConfigDict(frozen=True)
    source: Path
    source_start: float
    start: float
    length: float
    volume: float
    fade_after: float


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
    segments = [s for t in tracks for s in t["segments"]]
    materials = draft["materials"]
    extras = sorted(k for k, v in materials.items() if isinstance(v, list) and v and k not in PLAIN_MATERIALS)
    ends = [0, *(s["target_timerange"]["start"] + s["target_timerange"]["duration"] for s in segments)]
    problems = {
        "it is not 9:16": not is_vertical(draft),
        "it has no clips": not segments,
        "it has more than one track (overlays, text or music)": len(tracks) > 1,
        f"it uses {', '.join(extras)}": bool(extras),
        "it has a muted, hidden or locked track": any(t["attribute"] != 0 for t in tracks),
        "it has a hidden clip": any(not s["visible"] for s in segments),
        "it has speed changes": any(s["speed"] != 1 or s["reverse"] for s in segments),
        "it has keyframes": any(s["common_keyframes"] for s in segments),
        "it has clip animations": any(a["animations"] for a in materials["material_animations"]),
        "it has a photo in it": any(v["type"] != "video" for v in materials["videos"]),
        "it has a moved, rotated, flipped or see-through clip": any(is_repositioned(s["clip"]) for s in segments),
        "it has a transition that is not Slow Fade": any(t["name"] not in FADES for t in materials["transitions"]),
        f"it has a clip longer than {MAX_CLIP_SECONDS}s": any(
            s["target_timerange"]["duration"] > MAX_CLIP_SECONDS * SECOND for s in segments),
        "it has gaps between clips": len(tracks) == 1 and any(
            abs(s["target_timerange"]["start"] - end) > 2 for s, end in zip(segments, ends)),
    }
    return [message for message, found in problems.items() if found]


def is_repositioned(clip: dict[str, Any] | None) -> bool:
    if clip is None:
        return False
    return any([*clip["transform"].values(), clip["rotation"], *clip["flip"].values(), clip["alpha"] != 1])


def read_clips(name: str) -> list[Clip]:
    draft = load(name)
    problems = unsupported(draft)
    require(not problems, f'"{name}" can\'t be rendered yet because {"; ".join(problems)}')
    paths = {v["id"]: Path(v["path"]) for v in draft["materials"]["videos"]}
    fades = {t["id"]: t["duration"] / SECOND for t in draft["materials"]["transitions"]}
    segments = next(t["segments"] for t in draft["tracks"] if t["segments"])
    clips = [Clip(
        source=paths[s["material_id"]],
        source_start=s["source_timerange"]["start"] / SECOND,
        start=s["target_timerange"]["start"] / SECOND,
        length=s["target_timerange"]["duration"] / SECOND,
        volume=s["volume"],
        fade_after=sum(fades.get(ref, 0) for ref in s["extra_material_refs"]),
    ) for s in segments]
    missing = sorted({c.source.name for c in clips if not c.source.is_file()})
    require(not missing, f"these recordings are missing: {', '.join(missing)}")
    require(clips[-1].fade_after == 0, "the last clip has a fade with nothing after it")
    return clips
