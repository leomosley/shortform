import argparse
import json
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from shortform.capcut import Clip, is_vertical, load, project_names, read_clips, read_overlays, require, unsupported
from shortform.music import Song, fetch, search
from shortform.progress import describe, end_progress, read_status, slug, start_progress, write_page
from shortform.render import Style, estimate, make_parts, render

ROOT = Path(__file__).parent.parent


class Cut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    recording: str
    start: float
    length: float
    fade_after: float


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    project: str
    style: str = "clean"
    tweaks: dict[str, Any] = {}
    song: Song | None = None
    cuts: list[Cut] = []
    approved: date | None = None
    drive_file: str | None = None


class Local(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    drive_folder: Path


def record_path(project: str) -> Path:
    return ROOT / "projects" / f"{slug(project)}.json"


def read_record(project: str) -> Record:
    path = record_path(project)
    if not path.is_file():
        return Record(project=project)
    record = Record.model_validate_json(path.read_text(encoding="utf-8"))
    require(record.project == project, f'{path.name} already belongs to "{record.project}"')
    return record


def save_record(record: Record) -> None:
    record_path(record.project).write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")


def read_style(record: Record) -> Style:
    path = ROOT / "styles" / f"{record.style}.json"
    require(path.is_file(), f'no style called "{record.style}"')
    return Style.model_validate({**json.loads(path.read_text(encoding="utf-8")), **record.tweaks})


def make_cut(clip: Clip) -> Cut:
    return Cut(recording=clip.source.name, start=clip.source_start, length=clip.length, fade_after=clip.fade_after)


def list_projects() -> None:
    vertical = {name: draft for name in project_names() if is_vertical(draft := load(name))}
    for name, draft in vertical.items():
        print(f"{name}: {'; '.join(unsupported(draft)) or 'ready'}")


def search_songs(words: str) -> None:
    for track in search(words):
        length = f"{int(track.duration // 60)}:{int(track.duration % 60):02}" if track.duration else "unknown length"
        print(f"{track.title} | {track.channel or 'unknown'} | {length} | {track.url}")


def fetch_song(link: str) -> None:
    print(f"Saved: {fetch(link, ROOT / 'music', lambda step: print(step, flush=True) if step else None).name}")


def render_project(project: str, style: str | None, song: str | None, song_start: float) -> None:
    saved = read_record(project)
    changes = {
        **({"style": style} if style else {}),
        **({"song": Song(file=song, start=song_start)} if song else {}),
    }
    clips = read_clips(project)
    record = saved.model_copy(update={**changes, "cuts": [make_cut(c) for c in clips], "approved": None})
    target = ROOT / "output" / f"{slug(project)}.mp4"
    look = read_style(record)
    parts = make_parts(clips, look)
    beat = start_progress(project, estimate(parts, look))
    try:
        render(parts, read_overlays(project), look, record.song, ROOT / "music", target, beat)
    except BaseException as error:
        end_progress(project, "stopped", str(error).removeprefix("Stopped: ") or type(error).__name__)
        raise
    save_record(record)
    end_progress(project, "finished", str(target))
    print(f"Finished: {target}")


def show_status(project: str) -> None:
    status = read_status(project)
    print(describe(status))
    print(f"Progress page: {write_page(status)}")


def approve_project(project: str) -> None:
    video, settings = ROOT / "output" / f"{slug(project)}.mp4", ROOT / "local.json"
    require(record_path(project).is_file() and video.is_file(), f'render "{project}" first')
    require(settings.is_file(), 'create local.json with {"drive_folder": "..."} first')
    folder = Local.model_validate_json(settings.read_text(encoding="utf-8")).drive_folder
    require(folder.is_dir(), "the Drive folder in local.json does not exist, check Google Drive is running")
    copied = shutil.copy2(video, folder / f"{project} re-edit.mp4")
    save_record(read_record(project).model_copy(update={"approved": date.today(), "drive_file": Path(copied).name}))
    print(f"Copied to {copied}")


def main() -> None:
    # Song titles can hold characters the Windows console can't print
    sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="shortform")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show 9:16 CapCut projects")
    making = commands.add_parser("render", help="render a CapCut project")
    making.add_argument("project")
    making.add_argument("--style")
    making.add_argument("--song", help="file name inside music/")
    making.add_argument("--song-start", type=float, default=0)
    commands.add_parser("search", help="find songs to fetch").add_argument("words")
    commands.add_parser("fetch", help="download a song into music/ as an mp3").add_argument("link")
    commands.add_parser("approve", help="copy a finished video to Drive").add_argument("project")
    commands.add_parser("status", help="show how a render is going").add_argument("project")
    options = vars(parser.parse_args())
    actions = {"list": list_projects, "search": search_songs, "fetch": fetch_song, "render": render_project,
               "approve": approve_project, "status": show_status}
    actions[options.pop("command")](**options)


main()
