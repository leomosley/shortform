import math
from collections.abc import Callable
from pathlib import Path

from PIL import Image
from pydantic import BaseModel, ConfigDict

from shortform.capcut import Overlay, require

# Copies of the picture averaged together to make one smeared frame
SMEAR_COPIES = 15


# Where the picture is at one moment of its entrance, in pixels away from its resting place
class Pose(BaseModel):
    model_config = ConfigDict(frozen=True)
    x: float = 0
    y: float = 0
    smear_x: float = 0
    smear_y: float = 0
    brightness: float = 1
    visible: bool = True


# Drops in from above and bounces, using CapCut's own curve
def swing_bottom(progress: float, seconds: float) -> Pose:
    turn = 2 * math.pi / 0.3
    angle, decay = (progress - 0.075) * turn, math.exp(-7 * progress)
    bounce = decay * math.sin(angle)
    speed = decay * (turn * math.cos(angle) - 7 * math.sin(angle))
    return Pose(x=-54 * bounce, y=960 * bounce, smear_y=abs(9.8 / seconds * speed))


# x, smear and brightness for each frame, measured from a CapCut export
FLASH_SHAKE = [
    (0, 48, 0.83), (0, 48, 1.43), (-7, 48, 1.9), (-24, 17, 1.45), (-20, 28, 1.65), (6, 14, 1.5), (18, 14, 1.44),
    (8, 4, 1.25), (1, 2, 1.2), (-1, 0, 1.17), (-2, 0, 1.12), (0, 0, 1.08), (0, 0, 1.04),
]


def flash_shake(progress: float, seconds: float) -> Pose:
    frame = round(progress * 27)
    if frame == 0:
        return Pose(visible=False)
    if frame > len(FLASH_SHAKE):
        return Pose()
    x, smear, brightness = FLASH_SHAKE[frame - 1]
    return Pose(x=x, smear_x=smear, brightness=brightness)


ENTRANCES: dict[str, Callable[[float, float], Pose]] = {"Swing Bottom": swing_bottom, "Flash Shake": flash_shake}


def poses(overlay: Overlay, fps: int) -> list[Pose]:
    if overlay.entrance is None:
        return [Pose()]
    move, seconds = ENTRANCES[overlay.entrance], overlay.entrance_length
    return [*(move(frame / fps / seconds, seconds) for frame in range(math.ceil(seconds * fps))), Pose()]


def draw(picture: Image.Image, center: tuple[float, float], pose: Pose, zoom: float, size: tuple[int, int]) -> Image.Image:
    blank = Image.new("RGBa", size)
    if not pose.visible:
        return blank.convert("RGBA")
    smeared = pose.smear_x or pose.smear_y
    steps = [i / (SMEAR_COPIES - 1) - 0.5 for i in range(SMEAR_COPIES)] if smeared else [0]
    frame = blank
    for count, step in enumerate(steps, 1):
        copy = blank.copy()
        copy.paste(picture, (round(center[0] + (pose.x + step * pose.smear_x) * zoom - picture.width / 2),
                             round(center[1] + (pose.y + step * pose.smear_y) * zoom - picture.height / 2)))
        frame = Image.blend(frame, copy, 1 / count)
    *colors, alpha = frame.convert("RGBA").split()
    return Image.merge("RGBA", [*(c.point(lambda v: min(255, round(v * pose.brightness))) for c in colors), alpha])


# Overlays shrink towards the middle with the gameplay, so they stay on the same part of the game's display
def draw_overlay(overlay: Overlay, gameplay_height: int, size: tuple[int, int], fps: int, folder: Path) -> Path:
    require(overlay.image.is_file(), f"the overlay picture {overlay.image.name} is missing")
    width, height = size
    zoom = gameplay_height / height
    picture = Image.open(overlay.image).convert("RGBA")
    fit = min(width / picture.width, height / picture.height) * overlay.scale * zoom
    picture = picture.convert("RGBa").resize((round(picture.width * fit), round(picture.height * fit)), Image.Resampling.LANCZOS)
    center = (width / 2 * (1 + overlay.x * zoom), height / 2 * (1 - overlay.y * zoom))
    folder.mkdir(parents=True)
    for number, pose in enumerate(poses(overlay, fps)):
        draw(picture, center, pose, zoom, size).save(folder / f"{number:03}.png", compress_level=1)
    return folder / "%03d.png"


def add_overlays(overlays: list[Overlay], first_input: int, fps: int, source: str, target: str) -> list[str]:
    names = [source, *(f"over{i}" for i in range(1, len(overlays))), target]
    steps = [(f"[{first_input + i}:v]settb=1/{fps},setpts=N+{round(o.start * fps)},"
              f"scale=out_color_matrix=bt709:out_range=tv,format=yuva420p[picture{i}]",
              f"[{names[i]}][picture{i}]overlay=enable='between(n,{round(o.start * fps)},{round((o.start + o.length) * fps) - 1})'"
              f"[{names[i + 1]}]") for i, o in enumerate(overlays)]
    return [line for step in steps for line in step]
