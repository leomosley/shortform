import hashlib
import json
import shutil
import subprocess
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from shortform.capcut import require

CACHE = Path(__file__).parent.parent / ".cache"
RIFE_NAME = "rife-ncnn-vulkan-20221029-windows"
RIFE = CACHE / RIFE_NAME / "rife-ncnn-vulkan.exe"
RIFE_URL = f"https://github.com/nihui/rife-ncnn-vulkan/releases/download/20221029/{RIFE_NAME}.zip"
RIFE_SHA256 = "d8e4d772d26cd8006ef0ad0bc82eb191b53c68677d1ae2f42506d74cbbbea606"

W, H = 1920, 1080
SAME_FRAME = 0.2
TAIL = 0.6
# Averaging in linear light makes bright streaks behave like a real camera
TO_LINEAR = ((np.arange(256) / 255) ** 2.2).astype(np.float32)
TO_GAMMA = (np.linspace(0, 1, 65536) ** (1 / 2.2) * 255 + 0.5).astype(np.uint8)


class MotionBlur(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    samples: int = Field(ge=2, le=32)
    shutter: float = Field(gt=0, le=1)


def install_rife() -> None:
    if RIFE.is_file():
        return
    CACHE.mkdir(exist_ok=True)
    archive = CACHE / "rife.zip"
    print("Downloading RIFE (430MB, first run only)", flush=True)
    urllib.request.urlretrieve(RIFE_URL, archive)
    with archive.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    require(digest == RIFE_SHA256, "the RIFE download does not match the expected file")
    with zipfile.ZipFile(archive) as contents:
        contents.extractall(CACHE)
    archive.unlink()


def check_source(source: Path) -> None:
    report = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", str(source)]))
    video = next((s for s in report["streams"] if s["codec_type"] == "video"), {})
    require((video.get("width"), video.get("height")) == (W, H), f"{source.name} is not {W}x{H}")
    require(any(s["codec_type"] == "audio" for s in report["streams"]), f"{source.name} has no sound")


# Saves each new frame and skips repeats, which would otherwise make the blur flicker
def extract(source: Path, start: float, length: float, fps: int, folder: Path) -> tuple[list[int], int]:
    reader = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-ss", f"{start:.6f}", "-i", str(source), "-t", f"{length:.6f}", "-map", "0:v:0",
         "-vf", f"fps={fps},scale=in_color_matrix=bt709", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        stdout=subprocess.PIPE)
    kept, previous, count = [], None, 0
    while len(raw := reader.stdout.read(W * H * 3)) == W * H * 3:
        frame = np.frombuffer(raw, np.uint8).reshape(H, W, 3)
        small = cv2.resize(frame[200:800, 460:1460], (250, 150), interpolation=cv2.INTER_AREA).astype(np.float32)
        if previous is None or np.abs(small - previous).mean() >= SAME_FRAME:
            cv2.imwrite(str(folder / f"{len(kept):08d}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 98])
            kept.append(count)
            previous = small
        count += 1
    require(reader.wait() == 0 and count > 0, f"could not read {source.name} at {start:.2f}s")
    return kept, count


def expose(files: list[Path]) -> bytes:
    total = np.zeros((H, W, 3), np.float32)
    for file in files:
        total += TO_LINEAR[cv2.imread(str(file))]
    return TO_GAMMA[(np.clip(total / len(files), 0, 1) * 65535).astype(np.uint16)].tobytes()


def bake(source: Path, start: float, length: float, fps: int, blur: MotionBlur, target: Path) -> None:
    work = CACHE / "work" / target.stem
    shutil.rmtree(work, ignore_errors=True)
    unique, between = work / "in", work / "out"
    unique.mkdir(parents=True)
    between.mkdir()
    kept, count = extract(source, start, length, fps, unique)
    subprocess.run(
        [str(RIFE), "-i", str(unique), "-o", str(between), "-n", str(len(kept) * blur.samples), "-m", "rife-v4.6",
         "-j", "4:3:4", "-f", "%08d.jpg"], check=True, capture_output=True, cwd=RIFE.parent)
    images = sorted(between.glob("*.jpg"))
    assert len(images) == len(kept) * blur.samples
    times = np.interp(np.arange(len(images)) / blur.samples, np.arange(len(kept)), kept)

    def shutter_window(t: int) -> list[Path]:
        inside = np.flatnonzero(np.abs(times - t + 1e-4) <= blur.shutter / 2)
        chosen = inside if len(inside) else [int(np.abs(times - t).argmin())]
        return [images[i] for i in chosen]

    partial = work / target.name
    writer = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
         "-ss", f"{start:.6f}", "-t", f"{length:.6f}", "-i", str(source), "-map", "0:v", "-map", "1:a:0",
         "-vf", f"scale=out_color_matrix=bt709:out_range=tv,tpad=stop_mode=clone:stop_duration={TAIL}",
         "-af", f"apad=pad_dur={TAIL}", "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p",
         "-g", "30", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
         "-c:a", "aac", "-b:a", "320k", str(partial)], stdin=subprocess.PIPE)
    cv2.setNumThreads(1)
    with ThreadPoolExecutor(10) as pool:
        for begin in range(0, count, 40):
            batch = range(begin, min(begin + 40, count))
            for data in pool.map(lambda t: expose(shutter_window(t)), batch):
                writer.stdin.write(data)
    writer.stdin.close()
    assert writer.wait() == 0
    partial.replace(target)
    shutil.rmtree(work)


# Reuses finished clips, so changing only the colour or music skips the slow part
def blurred_clip(source: Path, start: float, length: float, fps: int, blur: MotionBlur) -> Path:
    info = source.stat()
    key = json.dumps([source.name, info.st_size, info.st_mtime_ns, f"{start:.6f}", f"{length:.6f}", fps, blur.model_dump()])
    target = CACHE / "clips" / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}.mp4"
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        install_rife()
        check_source(source)
        bake(source, start, length, fps, blur, target)
    return target
