"""Vorschau der Würfelerkennung ohne Anlagensteuerung."""

import argparse
from pathlib import Path


MODEL = Path(__file__).resolve().parents[1] / "training/pilot-v3-warmlicht/weights/best.pt"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera", type=int, default=1)
    args = parser.parse_args()
    if not MODEL.is_file():
        parser.exit(1, f"Würfelmodell fehlt: {MODEL}\n")

    from ultralytics import YOLO

    print(f"[VORSCHAU] Kamera {args.camera}, Warmlicht-Modell, Konfidenz 0,40")
    model = YOLO(str(MODEL))
    try:
        for _ in model.predict(
            source=args.camera, stream=True, imgsz=640, conf=0.40,
            device="cpu", show=True, save=False, verbose=False,
        ):
            pass
    except ConnectionError as error:
        parser.exit(1, f"Kamera {args.camera} liefert kein Bild: {error}\n")


if __name__ == "__main__":
    main()
