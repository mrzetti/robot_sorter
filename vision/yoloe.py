"""YOLOE-26n-seg für Maskenvorschläge und das Training auf Würfeln."""

import argparse
from contextlib import chdir
import os
from pathlib import Path

from dataset import LABEL_SUFFIXES, ROOT, SOURCE, encode_segments, inventory, polygon_area

WEIGHTS = ROOT / "datensatz" / "modelle" / "yoloe-26n-seg.pt"
PROMPTS = ("red cube", "yellow cube", "green cube", "blue cube")


def propose(args):
    import cv2
    from ultralytics import YOLOE

    confirmed, draft = LABEL_SUFFIXES["segment"]
    photos = args.photos or [path for _, path, _ in inventory(SOURCE, "segment")]
    candidates = [
        path.resolve()
        for path in photos
        if not path.with_suffix(confirmed).exists()
        and not path.with_suffix(draft).exists()
    ]
    if not candidates:
        print("Keine neuen Bilder für Maskenvorschläge.")
        return
    for photo in candidates:
        if not photo.is_file() or photo.suffix.lower() != ".jpg":
            raise ValueError(f"JPG-Aufnahme erwartet: {photo}")

    model = YOLOE(str(args.weights))
    model.set_classes(list(PROMPTS))
    for result in model.predict(
        source=[str(photo) for photo in candidates], stream=True, imgsz=args.imgsz,
        conf=args.conf, retina_masks=True, device=args.device, verbose=False,
    ):
        height, width = result.orig_shape
        segments = []
        descriptions = []
        if result.masks is not None:
            for index, score, contour in zip(
                result.boxes.cls.tolist(), result.boxes.conf.tolist(), result.masks.xy, strict=True
            ):
                if len(contour) < 3:
                    continue
                simplified = cv2.approxPolyDP(contour, epsilon=1.5, closed=True).reshape(-1, 2)
                points = list(dict.fromkeys(map(tuple, simplified.tolist())))
                if len(points) >= 3 and polygon_area(points) > 1:
                    segments.append((int(index), points))
                    descriptions.append(f"{PROMPTS[int(index)]} {score:.2f}")
        photo = Path(result.path)
        target = photo.with_suffix(draft)
        try:
            with target.open("x", encoding="utf-8") as output:
                output.write(encode_segments(segments, width, height))
        except FileExistsError:
            print(f"{photo.name}: vorhandener Entwurf")
            continue
        print(f"{photo.name}: {', '.join(descriptions) or 'keine Maske'}")


def train(args):
    from ultralytics import YOLOE
    from ultralytics.models.yolo.yoloe import YOLOEPESegTrainer

    if args.batch < 1:
        raise ValueError("Die Batchgröße muss mindestens 1 sein.")
    model = YOLOE(str(args.weights))
    model.train(
        trainer=YOLOEPESegTrainer, data=str(args.data.resolve()), device=args.device,
        imgsz=args.imgsz, epochs=args.epochs, batch=args.batch, nbs=args.batch, workers=0,
        degrees=25, scale=0.25, hsv_h=0, hsv_s=0.20, hsv_v=0.30, mosaic=0.15,
        close_mosaic=min(10, args.epochs // 3), patience=12,
        project=str(args.project.resolve()), name=args.name,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    proposal = commands.add_parser("vorschlagen", help="Polygon-Entwürfe für neue Aufnahmen erstellen")
    proposal.add_argument("photos", type=Path, nargs="*")
    proposal.add_argument("--conf", type=float, default=0.15)
    training = commands.add_parser("trainieren", help="Exportierten Segmentierungsdatensatz feintrainieren")
    training.add_argument("data", type=Path, metavar="DATA.YAML")
    training.add_argument("--epochs", type=int, default=60)
    training.add_argument("--batch", type=int, default=8)
    training.add_argument("--project", type=Path, default=ROOT / "training")
    training.add_argument("--name", default="wuerfel-yoloe26n")
    for command, function in ((proposal, propose), (training, train)):
        command.add_argument("--weights", type=Path, default=WEIGHTS)
        command.add_argument("--device", default=None)
        command.add_argument("--imgsz", type=int, default=768)
        command.set_defaults(function=function)
    args = parser.parse_args()
    try:
        os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / ".venv" / "ultralytics-config"))
        args.weights = args.weights.resolve()
        if args.command == "vorschlagen":
            args.photos = [photo.resolve() for photo in args.photos]
        else:
            args.data = args.data.resolve()
            args.project = args.project.resolve()
        # Ultralytics lädt zusätzliche Gewichte relativ zum Arbeitsordner.
        args.weights.parent.mkdir(parents=True, exist_ok=True)
        with chdir(args.weights.parent):
            args.function(args)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Fehler: {exc}\n")


if __name__ == "__main__":
    main()
