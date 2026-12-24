import html
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from shortform.capcut import require

CACHE = Path(__file__).parent.parent / ".cache"
PAGE = Path(__file__).parent / "progress.html"
STALL_SECONDS = 90

type Beat = Callable[[str | None], None]


class Status(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    project: str
    state: Literal["running", "finished", "stopped"]
    step: str
    started: float
    updated: float
    estimate: float


def slug(project: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", project.lower()).strip("-")


def status_path(project: str) -> Path:
    return CACHE / "progress" / f"{slug(project)}.json"


def save_status(status: Status) -> None:
    path = status_path(status.project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(status.model_dump_json(indent=2), encoding="utf-8")


def read_status(project: str) -> Status:
    path = status_path(project)
    require(path.is_file(), f'"{project}" has not been rendered with progress yet')
    return Status.model_validate_json(path.read_text(encoding="utf-8"))


# The returned function records a new step, or just that the current one is still alive
def start_progress(project: str, estimate: float) -> Beat:
    lock, started, steps = threading.Lock(), time.time(), ["Starting"]

    def beat(step: str | None) -> None:
        with lock:
            if step:
                steps.append(step)
                print(step, flush=True)
            save_status(Status(project=project, state="running", step=steps[-1], started=started,
                               updated=time.time(), estimate=estimate))

    beat(None)
    return beat


def end_progress(project: str, state: Literal["finished", "stopped"], step: str) -> None:
    save_status(read_status(project).model_copy(update={"state": state, "step": step, "updated": time.time()}))


def describe(status: Status) -> str:
    now = time.time()
    if status.state != "running":
        return f"{status.state}: {status.step}"
    if now - status.updated > STALL_SECONDS:
        return f"not running any more, last seen {round(now - status.updated)}s ago at: {status.step}"
    left = status.started + status.estimate - now
    remaining = f"about {max(1, round(left / 60))} min left" if left > 0 else "running past its estimate"
    return f"running: {status.step}, {remaining}"


def write_page(status: Status) -> Path:
    path = status_path(status.project).with_suffix(".html")
    values = {"PROJECT": html.escape(status.project), "STARTED": str(round(status.started * 1000)),
              "ESTIMATE": str(round(status.estimate * 1000))}
    page = PAGE.read_text(encoding="utf-8")
    for name, value in values.items():
        page = page.replace("{{" + name + "}}", value)
    path.write_text(page, encoding="utf-8")
    return path


def kill_tree(process: subprocess.Popen) -> None:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)


# Stops the render if the output file goes too long without growing
def run_watched(command: list[str], output: Path, beat: Beat, stall_seconds: float = STALL_SECONDS) -> None:
    output.unlink(missing_ok=True)
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        size, grew = -1, time.monotonic()
        try:
            while process.poll() is None:
                beat(None)
                current = output.stat().st_size if output.is_file() else -1
                if current != size:
                    size, grew = current, time.monotonic()
                require(time.monotonic() - grew < stall_seconds,
                        f"{Path(command[0]).stem} wrote nothing for {stall_seconds:g}s while making {output.name}")
                time.sleep(0.5)
        finally:
            if process.poll() is None:
                kill_tree(process)
        log.seek(0)
        message = log.read().decode(errors="replace").strip()[-800:]
    require(process.returncode == 0 and output.is_file(), f"{Path(command[0]).stem} failed: {message}")
