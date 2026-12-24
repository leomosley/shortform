import hashlib
import json
import subprocess
import urllib.request
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from shortform.capcut import require
from shortform.progress import CACHE, Beat, run_watched

BLUR = CACHE / "blur" / "blur-cli.exe"
BLUR_URL = "https://github.com/f0e/blur/releases/download/v2.45/blur-Windows-Installer-x64.exe"
BLUR_SHA256 = "fe9c30fefae035c4edb1ef22fea2792e0cf69cccdf952f864f5305a61f40892b"
CLIPS = CACHE / "clips"
# In-between frames made for each second of video, 16 for every frame at 60fps
INTERPOLATED_FPS = 960
# Raise this when cutting or blurring changes, so old saved clips are not reused
CLIP_VERSION = 2


class MotionBlur(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    amount: float = Field(gt=0, le=2)


class Footage(BaseModel):
    model_config = ConfigDict(frozen=True)
    source: Path
    start: float
    length: float
    fps: int
    blur: MotionBlur

    def key(self) -> list[str | int]:
        info = self.source.stat()
        return [CLIP_VERSION, self.source.name, info.st_size, info.st_mtime_ns, f"{self.start:.6f}", f"{self.length:.6f}", self.fps]

    @property
    def cut(self) -> Path:
        return CLIPS / f"cut-{digest(self.key())}.mp4"

    @property
    def blurred(self) -> Path:
        return CLIPS / f"blur-{digest([*self.key(), INTERPOLATED_FPS, self.blur.amount])}.mp4"


def digest(key: list) -> str:
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]


def install_blur(beat: Beat) -> None:
    if BLUR.is_file():
        return
    CACHE.mkdir(exist_ok=True)
    installer = CACHE / "blur-installer.exe"
    beat("Downloading Blur (170MB, first run only)")
    with urllib.request.urlopen(BLUR_URL, timeout=60) as reply, installer.open("wb") as file:
        while block := reply.read(1 << 20):
            file.write(block)
            beat(None)
    beat("Installing Blur")
    require(hashlib.sha256(installer.read_bytes()).hexdigest() == BLUR_SHA256, "the Blur download is not the expected file")
    subprocess.run([str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/NOICONS",
                    f"/DIR={BLUR.parent}"], check=True, timeout=300)
    installer.unlink()
    require(BLUR.is_file(), "Blur did not install")


def check_source(source: Path) -> None:
    report = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", str(source)]))
    video = next((s for s in report["streams"] if s["codec_type"] == "video"), {})
    require((video.get("width"), video.get("height")) == (1920, 1080), f"{source.name} is not 1920x1080")
    require(any(s["codec_type"] == "audio" for s in report["streams"]), f"{source.name} has no sound")


def count_frames(path: Path) -> int:
    return int(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                        "stream=nb_frames", "-of", "csv=p=0", str(path)], text=True).strip().strip(","))


def cut(footage: Footage, beat: Beat) -> None:
    if footage.cut.is_file():
        return
    check_source(footage.source)
    CLIPS.mkdir(parents=True, exist_ok=True)
    partial = footage.cut.with_suffix(".partial.mp4")
    run_watched(["ffmpeg", "-v", "error", "-y", "-ss", f"{footage.start:.6f}", "-i", str(footage.source),
                 "-t", f"{footage.length:.6f}", "-map", "0:v:0", "-map", "0:a:0", "-vf", f"fps={footage.fps}:start_time=0",
                 "-c:v", "libx264", "-preset", "fast", "-crf", "8", "-pix_fmt", "yuv420p", "-colorspace", "bt709",
                 "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", "320k", str(partial)], partial, beat)
    partial.replace(footage.cut)


def blur(footage: Footage, beat: Beat) -> None:
    if footage.blurred.is_file():
        return
    settings = {"blur": "true", "blur amount": footage.blur.amount, "blur output fps": footage.fps, "blur weighting": "equal",
                "blur gamma": 2.2, "interpolate": "true", "interpolated fps": INTERPOLATED_FPS, "interpolation method": "svp",
                "deduplicate": "true", "deduplicate method": "svp", "encode preset": "h264", "quality": 10, "preview": "false",
                "gpu decoding": "true", "gpu interpolation": "true", "gpu encoding": "false"}
    config = footage.blurred.with_suffix(".cfg")
    config.write_text("[blur v2.45]\n\n" + "".join(f"{k}: {v}\n" for k, v in settings.items()), encoding="utf-8")
    partial = footage.blurred.with_suffix(".partial.mp4")
    run_watched([str(BLUR), "-i", str(footage.cut), "-o", str(partial), "-c", str(config)], partial, beat)
    missing = count_frames(footage.cut) - count_frames(partial)
    require(0 <= missing <= 1, f"Blur changed the length of a clip from {footage.source.name} by {missing} frames")
    partial.replace(footage.blurred)
    config.unlink()
