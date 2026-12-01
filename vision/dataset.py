"""Aufnahmen prüfen und als Ultralytics-Datensatz exportieren."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "datensatz" / "aufnahmen"
SPLITS = ("train", "val", "test")
CLASSES = ("cube_red", "cube_yellow", "cube_green", "cube_blue")
LABEL_SUFFIXES = {"detect": (".txt", ".draft"), "segment": (".seg", ".seg-draft")}
WARM_LIGHT = {
    "warmlicht-leicht": (1.12, 1.00, 0.86),
    "warmlicht-stark": (1.24, 0.98, 0.75),
}


def session_path(split, session, source=SOURCE):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", session):
        raise ValueError("Serienname: Kleinbuchstaben und Zahlen, getrennt durch Bindestriche.")
    for other in SPLITS:
        if other != split and (source / other / session).exists():
            raise ValueError(f"Serie {session} ist bereits in {other}.")
    return source / split / session


def label_rows(path):
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            index, x, y, w, h = line.split()
            index = int(index)
            x, y, w, h = map(float, (x, y, w, h))
        except ValueError as exc:
            raise ValueError(f"{path}:{number}: Klasse und vier Koordinaten erwartet.") from exc
        if not (
            0 <= index < len(CLASSES)
            and 0 < w <= 1 and 0 < h <= 1
            and w / 2 - 1e-6 <= x <= 1 - w / 2 + 1e-6
            and h / 2 - 1e-6 <= y <= 1 - h / 2 + 1e-6
        ):
            raise ValueError(f"{path}:{number}: Klasse oder Box außerhalb des gültigen Bereichs.")
        rows.append((index, x, y, w, h))
    return rows


def encode_boxes(boxes, width, height):
    return "".join(
        f"{index} {(x1 + x2) / (2 * width):.8f} {(y1 + y2) / (2 * height):.8f} "
        f"{(x2 - x1) / width:.8f} {(y2 - y1) / height:.8f}\n"
        for index, x1, y1, x2, y2 in boxes
    )


def polygon_area(points):
    edges = zip(points, (*points[1:], points[0]))
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in edges)) / 2


def segment_rows(path):
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            category, *coordinates = line.split()
            index = int(category)
            values = [float(value) for value in coordinates]
        except ValueError as exc:
            raise ValueError(f"{path}:{number}: Klasse und Polygonkoordinaten erwartet.") from exc
        points = list(zip(values[::2], values[1::2]))
        if not (
            0 <= index < len(CLASSES)
            and len(values) >= 6
            and len(values) % 2 == 0
            and all(0 <= value <= 1 for value in values)
            and len(set(points)) == len(points)
            and polygon_area(points) > 1e-9
        ):
            raise ValueError(f"{path}:{number}: Ungültige Klasse oder ungültiges Polygon.")
        rows.append((index, points))
    return rows


def encode_segments(segments, width, height):
    rows = [
        f"{index} " + " ".join(f"{x / width:.8f} {y / height:.8f}" for x, y in points)
        for index, points in segments
    ]
    return "".join(f"{row}\n" for row in rows)


def inventory(source, task="detect"):
    records = []
    seen = {}
    suffix, _ = LABEL_SUFFIXES[task]
    read_labels = segment_rows if task == "segment" else label_rows
    for split in SPLITS:
        for image in sorted((source / split).glob("*/*.jpg")):
            session_path(split, image.parent.name, source)
            with Image.open(image) as original:
                if original.format != "JPEG":
                    raise ValueError(f"JPEG-Datei erwartet: {image}")
                original.load()
            digest = sha256(image.read_bytes()).digest()
            if digest in seen:
                raise ValueError(f"Identische Bilder: {seen[digest]} und {image}")
            seen[digest] = image
            label = image.with_suffix(suffix)
            rows = read_labels(label) if label.exists() else None
            records.append((split, image, rows))
    return records


def report(records):
    for split in SPLITS:
        entries = [(image, rows) for part, image, rows in records if part == split]
        pending = sum(rows is None for _, rows in entries)
        negatives = sum(rows == [] for _, rows in entries)
        counts = Counter(CLASSES[row[0]] for _, rows in entries for row in (rows or []))
        print(
            f"{split}: {len(entries)} Bilder in {len({p.parent for p, _ in entries})} Serien, "
            f"{pending} offen, {negatives} Negativbilder"
        )
        print("  " + ", ".join(f"{name}={counts[name]}" for name in CLASSES))


def export(records, output, task="detect", *, warm_light=False):
    if any(rows is None for _, _, rows in records):
        raise ValueError("Vor dem Export alle Aufnahmen prüfen und ihre Labels speichern.")
    for split in SPLITS[:2]:
        counts = {row[0] for part, _, rows in records if part == split for row in rows}
        missing = [name for index, name in enumerate(CLASSES) if index not in counts]
        if missing:
            raise ValueError(f"{split}: Es fehlen beschriftete Beispiele für {', '.join(missing)}.")

    output = output.resolve()
    if output.exists():
        raise ValueError(f"Exportziel existiert bereits: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    label_suffix, _ = LABEL_SUFFIXES[task]
    with TemporaryDirectory(dir=output.parent) as temporary:
        staged = Path(temporary) / "export"
        active = [split for split in SPLITS if any(part == split for part, _, _ in records)]
        for split in active:
            (staged / "images" / split).mkdir(parents=True)
            (staged / "labels" / split).mkdir(parents=True)
        if warm_light:
            for variant in WARM_LIGHT:
                (staged / "images" / "train" / variant).mkdir()
                (staged / "labels" / "train" / variant).mkdir()
        for split, image, _ in records:
            stem = f"{image.parent.name}__{image.stem}"
            image_target = staged / "images" / split / f"{stem}.jpg"
            label_target = staged / "labels" / split / f"{stem}.txt"
            label = image.with_suffix(label_suffix)
            shutil.copyfile(image, image_target)
            shutil.copyfile(label, label_target)
            if warm_light and split == "train":
                export_warm_variants(image, label, image_target, label_target)
        config = [f"path: {json.dumps(output.as_posix(), ensure_ascii=False)}"]
        config.extend(f"{split}: images/{split}" for split in active)
        config.append("names:")
        config.extend(f"  {index}: {name}" for index, name in enumerate(CLASSES))
        (staged / "data.yaml").write_text("\n".join(config) + "\n", encoding="utf-8")
        staged.rename(output)
    print(f"YOLO-Konfiguration: {output / 'data.yaml'}")
    if warm_light:
        training_count = sum(split == "train" for split, _, _ in records)
        print(f"{training_count * len(WARM_LIGHT)} Warmlicht-Varianten für train ergänzt.")


def export_warm_variants(image, label, image_target, label_target):
    with Image.open(image) as original:
        rgb = original.convert("RGB")
        for variant, gains in WARM_LIGHT.items():
            # RGB-Kanäle gewichten. Die Bildgeometrie und damit die Labels bleiben gleich.
            lut = [min(255, round(value * gain)) for gain in gains for value in range(256)]
            warm = rgb.point(lut)
            warm.save(image_target.parent / variant / image_target.name,
                      quality=95, subsampling=0, exif=original.getexif())
            shutil.copyfile(label, label_target.parent / variant / label_target.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--task", choices=LABEL_SUFFIXES, default="detect")
    parser.add_argument("--export", type=Path, metavar="ZIEL")
    parser.add_argument("--warmlicht", action="store_true", help="Zwei Warmlicht-Varianten pro Trainingsfoto exportieren")
    args = parser.parse_args()
    if args.warmlicht and not args.export:
        parser.error("--warmlicht braucht --export.")
    try:
        records = inventory(args.source, args.task)
        report(records)
        if args.export:
            export(records, args.export, args.task, warm_light=args.warmlicht)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Fehler: {exc}\n")


if __name__ == "__main__":
    main()
