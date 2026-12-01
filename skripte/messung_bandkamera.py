"""
Messskript fuer die Bandkamera: findet einen Wert, der gelben Wuerfel und Palette trennt.

WICHTIG: Vorher main.py beenden, sonst ist die Kamera belegt.
Start:   python messung_bandkamera.py          (Kamera 0, wie in main.py)
         python messung_bandkamera.py 1        (andere Kamera)

Bedienung im Kamerafenster:
  Mausklick   Messfeld auf diese Stelle setzen, x/y steht oben im Bild
  p           aktuelles Messfeld als PALETTE speichern
  g           aktuelles Messfeld als GELBER WUERFEL speichern
  b           aktuelles Messfeld als BAND speichern (optional)
  + / -       Messfeld groesser / kleiner
  q           beenden, Auswertung ausgeben

Ablauf: Band stehen lassen, Palette mit gelbem Wuerfel unter die Kamera legen,
auf die Palette klicken und p druecken, auf den Wuerfel klicken und g druecken.
Das Messfeld darf nur die eine Flaeche zeigen, also nicht ueber die Kante ragen.
Die Auswertung steht danach in der Konsole und in messwerte_bandkamera.txt.
"""
import sys
import cv2
import numpy as np

KAMERA = int(sys.argv[1]) if len(sys.argv) > 1 else 0
BREITE, HOEHE = 640, 480
FRAMES_PRO_PROBE = 15
AUSGABE = "messwerte_bandkamera.txt"
KANAELE = ("H", "S", "V")

messfeld = {"x": BREITE // 2, "y": HOEHE // 2, "groesse": 40}


def auf_klick(ereignis, x, y, flags, param):
    if ereignis == cv2.EVENT_LBUTTONDOWN:
        messfeld["x"], messfeld["y"] = x, y


def messfeld_grenzen(bild):
    h, w = bild.shape[:2]
    halb = messfeld["groesse"] // 2
    x1, x2 = max(messfeld["x"] - halb, 0), min(messfeld["x"] + halb, w)
    y1, y2 = max(messfeld["y"] - halb, 0), min(messfeld["y"] + halb, h)
    return x1, y1, x2, y2


def hsv_pixel(bild_bgr):
    """HSV-Pixel im Messfeld, gleiche Vorverarbeitung wie main.py."""
    hsv = cv2.medianBlur(cv2.cvtColor(bild_bgr, cv2.COLOR_BGR2HSV), 5)
    x1, y1, x2, y2 = messfeld_grenzen(hsv)
    return hsv[y1:y2, x1:x2].reshape(-1, 3)


def statistik(pixel):
    """Median sowie 5- und 95-Perzentil je Kanal."""
    return {
        k: {
            "p5": float(np.percentile(pixel[:, i], 5)),
            "median": float(np.median(pixel[:, i])),
            "p95": float(np.percentile(pixel[:, i], 95)),
        }
        for i, k in enumerate(KANAELE)
    }


def trennung(a, b):
    """Liefert je Kanal die Luecke zwischen zwei Proben (negativ = Ueberlappung)."""
    ergebnis = {}
    for k in KANAELE:
        if a[k]["median"] >= b[k]["median"]:
            hoch, tief, name_hoch = a[k], b[k], "gelb"
        else:
            hoch, tief, name_hoch = b[k], a[k], "palette"
        luecke = hoch["p5"] - tief["p95"]
        ergebnis[k] = {
            "luecke": luecke,
            "grenze": (hoch["p5"] + tief["p95"]) / 2,
            "hoeher": name_hoch,
        }
    return ergebnis


def zeile(name, s):
    return name.ljust(9) + "  ".join(
        f"{k}={s[k]['median']:5.0f} ({s[k]['p5']:.0f}-{s[k]['p95']:.0f})" for k in KANAELE
    )


def auswertung(proben):
    zeilen = ["Median je Kanal, in Klammern 5.-95. Perzentil", ""]
    for name, s in proben.items():
        zeilen.append(zeile(name, s))
    zeilen.append("")

    if "gelb" not in proben or "palette" not in proben:
        zeilen.append("Fuer die Trennung fehlen Proben: bitte p und g messen.")
        return "\n".join(zeilen)

    t = trennung(proben["gelb"], proben["palette"])
    zeilen.append("Trennung gelber Wuerfel / Palette:")
    for k in KANAELE:
        e = t[k]
        status = "trennt" if e["luecke"] > 0 else "ueberlappt"
        zeilen.append(
            f"  {k}: Luecke {e['luecke']:+.0f}, {status}, Grenze ca. {e['grenze']:.0f}, "
            f"hoeher ist: {e['hoeher']}"
        )

    bester = max(KANAELE, key=lambda k: t[k]["luecke"])
    e = t[bester]
    zeilen.append("")
    if e["luecke"] >= 10:
        wort = "trennt sicher"
    elif e["luecke"] > 0:
        wort = "trennt knapp, bitte bei anderem Licht wiederholen"
    else:
        wort = "kein einzelner Wert trennt beide"
    zeilen.append(f"Ergebnis: bester Kanal {bester}, Grenze ca. {e['grenze']:.0f} ({wort})")
    return "\n".join(zeilen)


def main():
    kamera = cv2.VideoCapture(KAMERA)
    if not kamera.isOpened():
        print(f"Kamera {KAMERA} laesst sich nicht oeffnen. Laeuft main.py noch?")
        return 1
    kamera.set(cv2.CAP_PROP_FRAME_WIDTH, BREITE)
    kamera.set(cv2.CAP_PROP_FRAME_HEIGHT, HOEHE)

    # Belichtung einschwingen lassen
    for _ in range(20):
        kamera.read()

    fenster = "Bandkamera: Klick=Messfeld  p=Palette  g=Gelb  b=Band  q=Ende"
    cv2.namedWindow(fenster)
    cv2.setMouseCallback(fenster, auf_klick)

    proben = {}
    tasten = {ord("p"): "palette", ord("g"): "gelb", ord("b"): "band"}

    while True:
        ok, bild = kamera.read()
        if not ok or bild is None:
            print("Kein Bild von der Kamera.")
            break

        s = statistik(hsv_pixel(bild))
        anzeige = bild.copy()
        x1, y1, x2, y2 = messfeld_grenzen(anzeige)
        cv2.rectangle(anzeige, (x1, y1), (x2, y2), (0, 255, 0), 2)
        text = (f"x={messfeld['x']} y={messfeld['y']}  H={s['H']['median']:.0f} "
                f"S={s['S']['median']:.0f} V={s['V']['median']:.0f}")
        cv2.putText(anzeige, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4)
        cv2.putText(anzeige, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        gespeichert = "gespeichert: " + (", ".join(proben) if proben else "-")
        cv2.putText(anzeige, gespeichert, (10, 56), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3)
        cv2.putText(anzeige, gespeichert, (10, 56), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
        cv2.imshow(fenster, anzeige)

        taste = cv2.waitKey(30) & 0xFF
        if taste == ord("q"):
            break
        if taste in (ord("+"), ord("=")):
            messfeld["groesse"] = min(messfeld["groesse"] + 10, 200)
        elif taste == ord("-"):
            messfeld["groesse"] = max(messfeld["groesse"] - 10, 10)
        elif taste in tasten:
            name = tasten[taste]
            sammlung = [hsv_pixel(bild)]
            for _ in range(FRAMES_PRO_PROBE - 1):
                ok, neu = kamera.read()
                if ok and neu is not None:
                    sammlung.append(hsv_pixel(neu))
            proben[name] = statistik(np.vstack(sammlung))
            cv2.imwrite(f"messung_{name}.jpg", anzeige)
            print(zeile(name, proben[name]))

    kamera.release()
    cv2.destroyAllWindows()

    bericht = auswertung(proben)
    print("\n" + bericht)
    with open(AUSGABE, "w", encoding="utf-8") as f:
        f.write(bericht + "\n")
    print(f"\nGespeichert in {AUSGABE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
