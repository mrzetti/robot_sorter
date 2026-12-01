"""Einzelbilder der benannten Windows-Kamera auf den Arbeitsbereich zuschneiden."""

import argparse
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from PIL import Image, ImageFilter, ImageStat

from dataset import SPLITS, session_path

CAMERA = "UGREEN Camera 2K"
WIDTH, HEIGHT = 2560, 1440
ROI = (1010, 484, 780, 450)


def add_capture_arguments(parser):
    parser.add_argument("--split", choices=SPLITS, default="train")
    parser.add_argument("--session", default="zuhause-pilot")
    parser.add_argument("--camera", default=CAMERA)
    parser.add_argument(
        "--roi", type=int, nargs=4, metavar=("X", "Y", "BREITE", "HÖHE"), default=ROI
    )


def capture(directory, camera, roi):
    x, y, w, h = roi
    if min(x, y) < 0 or min(w, h) < 3 or x + w > WIDTH or y + h > HEIGHT:
        raise ValueError(f"Ausschnitt außerhalb von {WIDTH} × {HEIGHT}.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise ValueError("FFmpeg ist nicht im PATH verfügbar.")
    with TemporaryDirectory() as temporary:
        previews = Path(temporary)
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error",
            "-f", "dshow", "-video_size", f"{WIDTH}x{HEIGHT}",
            "-framerate", "30", "-vcodec", "mjpeg", "-i", f"video={camera}",
            "-ss", "3.5", "-vf", f"crop={w}:{h}:{x}:{y}:exact=1,fps=2",
            "-frames:v", "3", "-q:v", "2", str(previews / "foto-%02d.jpg"),
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"Zeitüberschreitung beim Lesen von {camera}.") from exc
        photos = sorted(previews.glob("foto-*.jpg"))
        if result.returncode or not photos:
            detail = result.stderr.decode(errors="replace").strip()
            raise ValueError(f"Kein Kamerabild von {camera}. {detail}")
        sharpest = max(photos, key=sharpness)
        return store_photo(directory, sharpest.read_bytes())


def sharpness(photo):
    with Image.open(photo) as image:
        # Die Bildkante selbst würde den Schärfewert verfälschen.
        gray = image.convert("L")
        edges = gray.filter(ImageFilter.FIND_EDGES)
        interior = edges.crop((1, 1, edges.width - 1, edges.height - 1))
        return ImageStat.Stat(interior).stddev[0]


def store_photo(directory, jpeg):
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    photo = directory / f"{stamp}-{uuid4().hex[:8]}.jpg"
    temporary = photo.with_suffix(".tmp")
    try:
        temporary.write_bytes(jpeg)
        temporary.replace(photo)
    finally:
        temporary.unlink(missing_ok=True)
    return photo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_capture_arguments(parser)
    args = parser.parse_args()
    try:
        print(capture(session_path(args.split, args.session), args.camera, args.roi))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Fehler: {exc}\n")


if __name__ == "__main__":
    main()
