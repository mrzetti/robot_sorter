import time
import sys
import threading
import cv2
import numpy as np
from statistics import mean, median
from collections import Counter


# ===============================================================================
# KONFIGURATION - HIER ALLES ANPASSEN!
# ===============================================================================

# Wartezeiten (in Sekunden)
SCAN_WAIT_TIME = 0           # Wartezeit an jeder Container-Position
ARM_MOVE_WAIT = 0            # LÄNGERE Wartezeit bis Arm WIRKLICH angekommen ist!
PICKUP_WAIT_TIME = 0         # Wartezeit bei Würfel-Aufnahme
DROP_WAIT_TIME = 0           # Wartezeit beim Würfel-Ablegen
RESET_WAIT_TIME = 0          # Wartezeit nach History-Reset
    
# YOLO Erkennungs-Toleranzen 
YOLO_MIN_CONF = 0.85           # Minimale YOLO Confidence
YOLO_MIN_AREA = 3000           # Minimale Fläche für Container
YOLO_MAX_AGE = 2.5             # Maximales Alter von Detections (Sekunden)
YOLO_HISTORY_SIZE = 40         # Anzahl gespeicherter Detections

# Container-Erkennungs-Toleranzen 
CONTAINER_MAX_X_OFFSET = 0.55  # Max X-Offset für Zentrierung (0.0-1.0)
CONTAINER_MIN_CONF = 0.85      # Min Confidence für Container-Match

# YOLO Kamera
YOLO_SOURCE = 1
YOLO_WEIGHTS = r"d:/train4/weights/best.pt"

# ===============================================================================


# ---------------------------------------
# WICHTIG: Torch/YOLO ZUERST importieren!
# ---------------------------------------
YOLO_AVAILABLE = False
YOLO_IMPORT_ERROR = None
try:
    import torch
    from ultralytics import YOLO
    YOLO_AVAILABLE = True
    print(f"[INFO] YOLO verfügbar (Torch {torch.__version__})")
except Exception as e:
    YOLO_AVAILABLE = False
    YOLO_IMPORT_ERROR = e
    print(f"[WARNUNG] YOLO nicht verfügbar: {e}")


# ---------------------------------------
# DANN erst die anderen Module
# ---------------------------------------
from Cam_dev import *
from Serial_tool import *
from pydexarm import Dexarm


# ---------------------------------------
# Global
# ---------------------------------------
status = True


# Container-Positionen: GREEN → YELLOW → BLUE → RED
container_positions = [
    {
        "name": "Container:in 1",
        "scan_x": 1.5,
        "scan_y": 243,
        "scan_z": 100,
        "scan_e": 0,
        "drop_x": 1.5,
        "drop_y": 243,
        "drop_z": 32,
        "drop_e": 0
    },
    {
        "name": "Container:in 2",
        "scan_x": 1.5,
        "scan_y": 243,
        "scan_z": 100,
        "scan_e": -90,
        "drop_x": 1.5,
        "drop_y": 243,
        "drop_z": 32,
        "drop_e": -90
    },
    {
        "name": "Container:in 3",
        "scan_x": 1.5,
        "scan_y": 243,
        "scan_z": 100,
        "scan_e": -180,
        "drop_x": 1.5,
        "drop_y": 243,
        "drop_z": 32,
        "drop_e": -180
    },
    {
        "name": "Container:in 4",
        "scan_x": 193,
        "scan_y": 142,
        "scan_z": 80,
        "scan_e": -190,
        "drop_x": 193,
        "drop_y": 142,
        "drop_z": 32,
        "drop_e": -190
    },
]


# ---------------------------------------
# Shared YOLO State
# ---------------------------------------
yolo_detections = []
yolo_lock = threading.Lock()


def clear_yolo_history():
    """Lösche YOLO-History (für frischen Scan)"""
    with yolo_lock:
        yolo_detections.clear()
        print("[YOLO] History gelöscht")


def get_best_container_by_color(target_color):
    """
    Sucht den besten Container einer bestimmten Farbe.
    ALLE FARBEN haben jetzt GLEICHE Toleranzen!
    """
    with yolo_lock:
        now = time.time()
        
        # Alle Container haben jetzt gleiche Toleranzen!
        max_x_offset = CONTAINER_MAX_X_OFFSET
        min_conf = CONTAINER_MIN_CONF
        max_age_s = YOLO_MAX_AGE
        
        candidates = []
        for t, name, x_off, y_off, conf in yolo_detections:
            age = now - t
            color = name.replace("container_", "")
            
            if age <= max_age_s and color == target_color and abs(x_off) <= max_x_offset and conf >= min_conf:
                candidates.append((t, color, conf, x_off, age))
        
        if not candidates:
            return None, 0, 0
        
        candidates.sort(key=lambda x: abs(x[3]))
        
        best = candidates[0]
        accuracy = (1 - abs(best[3])) * 100
        print(f"[MATCH] ✓ {target_color.upper()} gefunden: xoff={best[3]:+.3f} (~{accuracy:.0f}%), conf={best[2]:.2f}, age={best[4]:.2f}s")
        return best[1], best[2], best[3]


def get_all_visible_containers():
    """Debug: Zeigt ALLE sichtbaren Container an."""
    with yolo_lock:
        now = time.time()
        
        visible = []
        for t, name, x_off, y_off, conf in yolo_detections:
            age = now - t
            if age <= YOLO_MAX_AGE and "container_" in name:
                color = name.replace("container_", "")
                visible.append((color, conf, x_off, age))
        
        return visible


# ---------------------------------------
# Robot init
# ---------------------------------------
print("Initialisiere Roboterarme...")
dexarm2 = Dexarm(port="COM4")
dexarm = Dexarm(port="COM3")

print("Fahre Arme in Startposition...")
dexarm2.move_to(0, 300, 0, 0)
time.sleep(1.0)
dexarm.move_to(0, 300, 0, 0)
time.sleep(1.0)

print("Stoppe Förderband...")
dexarm.conveyor_belt_stop()
time.sleep(0.5)


# ---------------------------------------
# HSV camera (Source 0)
# ---------------------------------------
print("Öffne HSV-Kamera (Source 0)...")
video.open(0, 640, 480)

data_color = {
    "red": {"pos": [-330, 80], "num": 0, "min": 0, "max": 10, "alt_min": 170, "alt_max": 180},
    "green": {"pos": [-270, 80], "num": 0, "min": 35, "max": 77},
    "blue": {"pos": [-210, 80], "num": 0, "min": 100, "max": 124},
    "yellow": {"pos": [-270, 130], "num": 0, "min": 24, "max": 34},
}


# ---------------------------------------
# YOLO thread (Source 1)
# ---------------------------------------
_yolo_model = None


def _norm_offset_xy(box_xywh, w, h):
    """Berechnet normalisierte X/Y Offsets (-1 bis +1)"""
    cx = float(box_xywh[0].item())
    cy = float(box_xywh[1].item())
    x = (cx - w / 2) / (w / 2)
    y = (cy - h / 2) / (h / 2)
    return x, y


def yolo_thread():
    global status, _yolo_model, yolo_detections
    if not YOLO_AVAILABLE:
        return

    print(f"[YOLO] Lade Model: {YOLO_WEIGHTS}")
    _yolo_model = YOLO(YOLO_WEIGHTS)
    
    print(f"[YOLO] Starte Stream von Source {YOLO_SOURCE}")

    for r in _yolo_model.predict(source=YOLO_SOURCE, stream=True, show=True, conf=0.84, iou=0.9, verbose=False):
        if not status:
            break

        h, w = r.orig_shape
        now = time.time()

        frame_detections = []

        for box in r.boxes:
            name = r.names[int(box.cls[0])]
            conf = float(box.conf[0].item())

            xyxy = box.xyxy[0].tolist()
            bw = xyxy[2] - xyxy[0]
            bh = xyxy[3] - xyxy[1]
            area = float(bw * bh)

            if "container" in name and conf >= YOLO_MIN_CONF and area >= YOLO_MIN_AREA:
                x_off, y_off = _norm_offset_xy(box.xywh[0], w, h)
                x_off = -x_off
                frame_detections.append((now, name, x_off, y_off, conf))

        with yolo_lock:
            yolo_detections.extend(frame_detections)
            if len(yolo_detections) > YOLO_HISTORY_SIZE:
                yolo_detections = yolo_detections[-YOLO_HISTORY_SIZE:]


# ---------------------------------------
# HSV logic
# ---------------------------------------
def recogn_area_hsv(img):
    size = 80
    img_half_w = 240
    img_half_h = 320

    img = cv2.medianBlur(img, 5)

    hsv_h, hsv_s, hsv_v = [], [], []

    for i in range(img_half_w - size, img_half_w + size):
        hsv_h.append(img[img_half_h, i][0])
        hsv_s.append(img[img_half_h, i][1])
        hsv_v.append(img[img_half_h, i][2])

    for i in range(img_half_h - size, img_half_h + size):
        hsv_h.append(img[i, img_half_w][0])
        hsv_s.append(img[i, img_half_w][1])
        hsv_v.append(img[i, img_half_w][2])

    hsv = hsv_h

    h_data = {
        "aver_val": mean(hsv),
        "max_val": max(hsv),
        "min_val": min(hsv),
        "mid_val": median(hsv),
        "mum_val": int(np.argmax(np.bincount(hsv))),
        "data_group": Counter(hsv),
        "len": len(Counter(hsv)),
    }

    avg_saturation = mean(hsv_s)
    avg_value = mean(hsv_v)

    relevant_pixels = sum(1 for h in hsv if h_data["min_val"] <= h <= h_data["max_val"])
    pixel_ratio = relevant_pixels / len(hsv)

    return h_data, avg_saturation, avg_value, pixel_ratio


def find_color(data, avg_saturation, avg_value, pixel_ratio):
    MIN_SATURATION = 50
    MIN_VALUE = 50
    MIN_PIXEL_RATIO = 0.05
    MIN_SATURATION_RED = 100

    if avg_saturation < MIN_SATURATION or avg_value < MIN_VALUE:
        return None
    if pixel_ratio < MIN_PIXEL_RATIO:
        return None

    for color_key, color_data in data_color.items():
        if color_key == "red":
            ok_h = (
                color_data["min"] <= data["mum_val"] <= color_data["max"]
                or ("alt_min" in color_data and color_data["alt_min"] <= data["mum_val"] <= color_data["alt_max"])
            )
            if ok_h and avg_saturation >= MIN_SATURATION_RED:
                return color_key
        else:
            if color_data["min"] <= data["mum_val"] <= color_data["max"]:
                return color_key
    return None


# ---------------------------------------
# Container-Scan und Drop
# ---------------------------------------
def find_and_drop_cube(cube_color):
    """
    Dreht Arm zu allen 4 Container-Positionen: GREEN → YELLOW → BLUE → RED
    Timer startet NUR NACH vollständiger Arm-Bewegung!
    """
    print(f"\n[SCAN] Suche {cube_color.upper()} Container...")
    #print(f"[SCAN] Reihenfolge: GREEN → YELLOW → BLUE → RED")
    print(f"[CONFIG] Arm-Bewegungszeit: {ARM_MOVE_WAIT}s, Scan-Zeit: {SCAN_WAIT_TIME}s")
    
    for idx, pos in enumerate(container_positions):
        print(f"\n{'='*70}")
        print(f"[POS {idx+1}/4] {pos['name'].upper()}")
        print(f"{'='*70}")
        
        # Lösche History VOR Bewegung
        clear_yolo_history()
        
        # Starte Bewegung
        print(f"[MOVE] Starte Bewegung zu {pos['name'].upper()}...")
        print(f"       X={pos['scan_x']}, Y={pos['scan_y']}, Z={pos['scan_z']}, E={pos['scan_e']}°")
        
        move_start = time.time()
        dexarm2.move_to(pos["scan_x"], pos["scan_y"], pos["scan_z"], pos["scan_e"])
        
        dexarm2.dealy_ms(800)


        # WARTE LANGE genug bis Arm WIRKLICH angekommen ist!
        print(f"[MOVE] Warte {ARM_MOVE_WAIT}s bis Arm VOLLSTÄNDIG angekommen ist...")
        
        # Warte in Schritten und zeige Fortschritt
        for i in range(int(ARM_MOVE_WAIT * 2)):  # Alle 0.5s
            time.sleep(0.5)
            elapsed = (i + 1) * 0.5
            remaining = ARM_MOVE_WAIT - elapsed
            if remaining > 0:
                print(f"       ... {elapsed:.1f}s / {ARM_MOVE_WAIT}s (noch {remaining:.1f}s)")
        
        move_duration = time.time() - move_start
        print(f"[MOVE] ✓ Arm angekommen nach {move_duration:.2f}s")
        
        # JETZT ERST: YOLO-Scan starten!
        print(f"\n[SCAN] ⏱️  STARTE JETZT {SCAN_WAIT_TIME}s YOLO-Scan...")
        scan_start = time.time()
        
        # Warte SCAN_WAIT_TIME und zeige Fortschritt
        for i in range(int(SCAN_WAIT_TIME * 2)):  # Alle 0.5s
            time.sleep(0.5)
            elapsed = (i + 1) * 0.5
            remaining = SCAN_WAIT_TIME - elapsed
            if remaining > 0:
                print(f"       ... {elapsed:.1f}s / {SCAN_WAIT_TIME}s (noch {remaining:.1f}s)")
        
        scan_duration = time.time() - scan_start
        print(f"[SCAN] ✓ Scan fertig nach {scan_duration:.2f}s")
        
        total_time = move_duration + scan_duration
        print(f"[TIME] Gesamt für {pos['name'].upper()}: {total_time:.2f}s")
        
        # Debug: YOLO-Ergebnisse
        all_visible = get_all_visible_containers()
        if all_visible:
            print(f"\n[DEBUG] {len(all_visible)} Detections:")
            for color, conf, x_off, age in all_visible:
                accuracy = (1 - abs(x_off)) * 100
                ok = "✓" if conf >= CONTAINER_MIN_CONF and abs(x_off) <= CONTAINER_MAX_X_OFFSET else "✗"
                print(f"        {ok} {color.upper():6s} | {accuracy:.0f}% | conf={conf:.2f} | age={age:.1f}s")
        else:
            print(f"\n[DEBUG] ⚠️ KEINE Container sichtbar!")
        
        # Suche passenden Container
        container_color, conf, x_off = get_best_container_by_color(target_color=cube_color)
        
        if container_color and container_color == cube_color:
            accuracy = (1 - abs(x_off)) * 100
            print(f"\n[✓✓✓] {cube_color.upper()} GEFUNDEN! ({accuracy:.0f}%, {conf*100:.0f}%)")
            
            # SOFORT Ablegen
            print(f"[DROP] Fahre zu Drop-Position...")
            dexarm2.move_to(pos["drop_x"], pos["drop_y"], pos["drop_z"], pos["drop_e"])
            time.sleep(DROP_WAIT_TIME)
            dexarm2.air_picker_stop()
            
            print(f"[DROP] ✓ Würfel abgelegt!")
            return True
        else:
            if container_color:
                print(f"\n[✗] Falsch: {container_color.upper()} ≠ {cube_color.upper()}")
            else:
                print(f"\n[✗] Kein {cube_color.upper()} gefunden")
    
    print(f"\n[FEHLER] ⚠️ Kein {cube_color.upper()} gefunden!")
    return False


# ---------------------------------------
# Cube handling
# ---------------------------------------
def handle_cube(color):
    print(f"\n{'='*70}")
    print(f"[WÜRFEL] {color.upper()}")
    print(f"{'='*70}")

    dexarm.conveyor_belt_stop()
    time.sleep(0.2)

    print(f"\n[PICK] Greife Würfel...")
    dexarm2.move_to(-22, 342, 58, 125)
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.move_to(-22, 342, -5, 125)
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.air_picker_pick()
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.move_to(-22, 342, 58, 125)
    time.sleep(PICKUP_WAIT_TIME)
    print(f"[PICK] ✓ Aufgenommen")

    print(f"\n[RESET] Lösche YOLO-History...")
    clear_yolo_history()
    time.sleep(RESET_WAIT_TIME)

    success = find_and_drop_cube(color)
    
    if not success:
        print(f"\n[FALLBACK] Startposition...")
        dexarm2.move_to(0, 300, 50, 0)
        time.sleep(PICKUP_WAIT_TIME)
        dexarm2.air_picker_stop()
        time.sleep(DROP_WAIT_TIME)
    
    print(f"\n[HOME] Zurück...")
    dexarm2.move_to(0, 300, 0, 0)
    time.sleep(PICKUP_WAIT_TIME)
    
    clear_yolo_history()
    time.sleep(RESET_WAIT_TIME)
    
    print(f"[✓] {color.upper()} fertig!\n")


# ---------------------------------------
# Main loop
# ---------------------------------------
def recogn_main():
    global status

    if YOLO_AVAILABLE:
        print("\n[SYSTEM] Starte YOLO...")
        threading.Thread(target=yolo_thread, daemon=True).start()
        time.sleep(3)
        print("[SYSTEM] YOLO läuft")
    else:
        print("[WARNUNG] YOLO nicht verfügbar")

    print("[SYSTEM] Bereit!\n")
    print(f"[CONFIG] Arm-Bewegung: {ARM_MOVE_WAIT}s, Scan: {SCAN_WAIT_TIME}s")
    print(f"[CONFIG] Toleranz: xoff<={CONTAINER_MAX_X_OFFSET}, conf>={CONTAINER_MIN_CONF}\n")

    last_color = None

    while status:
        img = video.get_img(0)
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        data, avg_saturation, avg_value, pixel_ratio = recogn_area_hsv(hsv)

        tar_key = find_color(data, avg_saturation, avg_value, pixel_ratio)
        
        if tar_key != last_color:
            last_color = tar_key
            if tar_key:
                handle_cube(tar_key)

        cv2.imshow("Farbenerkennung (HSV)", hsv)
        cv2.waitKey(30)
        time.sleep(0.1)


def cleanup():
    global status
    print("\n[INFO] Beende...")
    status = False
    time.sleep(0.5)

    try:
        dexarm2.air_picker_stop()
    except:
        pass
    try:
        dexarm2.move_to(0, 300, 0, 0)
    except:
        pass
    try:
        dexarm.conveyor_belt_stop()
    except:
        pass
    try:
        video.close()
    except:
        pass

    cv2.destroyAllWindows()
    print("[INFO] Beendet.")


if __name__ == "__main__":
    try:
        recogn_main()
    except KeyboardInterrupt:
        print("\n[WARNUNG] Abbruch")
        cleanup()
    except Exception as e:
        print(f"\n[FEHLER] {e}")
        import traceback
        traceback.print_exc()
        cleanup()
    finally:
        sys.exit(0)
