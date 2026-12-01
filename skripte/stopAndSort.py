import time
import sys
import threading
import cv2
import numpy as np
from statistics import mean, median
from collections import Counter
import psycopg2
from db_config import DB_PASSWORD


# ===============================================================================
# KONFIGURATION - HIER ALLES ANPASSEN!
# ===============================================================================

# PostgreSQL Verbindung
DB_HOST = "localhost"
DB_PORT = 5431
DB_NAME = "robosim"
DB_USER = "postgres"

# Wartezeiten (in Sekunden)
SCAN_WAIT_TIME = 0.2         # Wartezeit an jeder Container-Position
ARM_MOVE_WAIT = 0.3          # LÄNGERE Wartezeit bis Arm WIRKLICH angekommen ist!
PICKUP_WAIT_TIME = 0.3       # Wartezeit bei Würfel-Aufnahme
DROP_WAIT_TIME = 0.3         # Wartezeit beim Würfel-Ablegen
RESET_WAIT_TIME = 0.2        # Wartezeit nach History-Reset

# Sweep-Konfiguration (E-Achsen-Sweep statt fester Container-Positionen)
SWEEP_E_START = 100          # Start E-Position
SWEEP_E_END = -250           # End E-Position
SWEEP_E_STEP = 15            # Schrittweite in Grad
SWEEP_DWELL_MS = 200        # Wartezeit (ms) an jeder Position
SWEEP_X = 0                  # Feste X-Position während Sweep
SWEEP_Y = 330                # Feste Y-Position während Sweep
SWEEP_Z = 60                 # Feste Z-Position während Sweep
SWEEP_CENTER_STEPS = 3       # Nach erster Erkennung: so viele Schritte weiter zum Zentrieren
PRESCAN_DWELL_MS = 0       # Wartezeit (ms) beim Pre-Scan (schneller als Drop-Sweep)
PRESCAN_E_STEP = 50          # Schrittweite beim Pre-Scan (groesser = schneller)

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




# ---------------------------------------
# Datenbank
# ---------------------------------------
def init_db():
    conn = psycopg2.connect(host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS container_order (
            id SERIAL PRIMARY KEY,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            red INTEGER,
            green INTEGER,
            blue INTEGER,
            yellow INTEGER
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS commands (
            id SERIAL PRIMARY KEY,
            command VARCHAR(255),
            completed BOOLEAN DEFAULT FALSE,
            time VARCHAR(50)
        )
    """)
    conn.commit()
    cur.close()
    conn.close()
    print("[DB] Tabellen container_order und commands bereit")



def save_drop_command(position_nr):
    command = f"wuerfel einsortiert_{position_nr}"
    conn = psycopg2.connect(host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD)
    try:
        with conn, conn.cursor() as cur:
            sql = 'INSERT INTO commands (command, completed, "time") VALUES (%s, %s, NOW())'
            cur.execute(sql, (command, False))
        print(f"[DB] Command gespeichert: '{command}'")
    except Exception as e:
        print(f"[DB] Fehler beim INSERT: {e}")
    finally:
        conn.close()


def save_container_order(order_dict):
    conn = psycopg2.connect(host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO container_order (red, green, blue, yellow) VALUES (%s, %s, %s, %s)",
        (order_dict.get("red"), order_dict.get("green"), order_dict.get("blue"), order_dict.get("yellow"))
    )
    conn.commit()
    cur.close()
    conn.close()
    print(f"[DB] Container-Reihenfolge gespeichert: {order_dict}")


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
# DB init
# ---------------------------------------
print("Initialisiere Datenbank...")
init_db()


# ---------------------------------------
# Robot init
# ---------------------------------------
print("Initialisiere Roboterarme...")
dexarm2 = Dexarm(port="COM4")
dexarm = Dexarm(port="COM3")
#dexarm.move_to(0, 315, 80, 0)
#time.sleep(1.0)

#print("Stoppe Förderband...")
#dexarm.conveyor_belt_stop()
#time.sleep(0.5)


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

print("Fahre Arme in Startposition...")
dexarm2.move_to(0, 330, 60, -250)
time.sleep(0.1)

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

    for r in _yolo_model.predict(source=YOLO_SOURCE, stream=True, show=False, conf=0.84, iou=0.9, verbose=False):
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
# Pre-Scan: Container-Reihenfolge erkennen
# ---------------------------------------
def scan_container_order():
    """
    Schwenkt E-Achse von -250 nach 100 und erkennt per YOLO,
    welche Container in welcher Reihenfolge stehen.
    Schreibt das Ergebnis (Positionsnummer 1-4) in die DB.
    """
    print(f"\n[PRE-SCAN] Erkenne Container-Reihenfolge...")
    print(f"[PRE-SCAN] Sweep: E={SWEEP_E_END} -> E={SWEEP_E_START}, Step={PRESCAN_E_STEP}, Dwell={PRESCAN_DWELL_MS}ms")

    e_positions = []
    e = SWEEP_E_END
    while e <= SWEEP_E_START:
        e_positions.append(e)
        e += PRESCAN_E_STEP
    total_steps = len(e_positions)

    found_containers = {}

    for idx, e_pos in enumerate(e_positions):
        print(f"[PRE-SCAN {idx+1}/{total_steps}] E={e_pos}")

        clear_yolo_history()

        dexarm2.move_to(SWEEP_X, SWEEP_Y, SWEEP_Z, e_pos)
        dexarm2.dealy_ms(PRESCAN_DWELL_MS)

        visible = get_all_visible_containers()
        for color, conf, x_off, age in visible:
            if color not in found_containers or abs(x_off) < abs(found_containers[color][1]):
                found_containers[color] = (e_pos, x_off, conf)
                print(f"         {color.upper()}: E={e_pos}, xoff={x_off:+.3f}, conf={conf:.2f}")

    sorted_colors = sorted(found_containers.items(), key=lambda item: item[1][0])

    order_dict = {}
    print(f"\n[PRE-SCAN] Erkannte Reihenfolge:")
    for pos_nr, (color, (e_pos, x_off, conf)) in enumerate(sorted_colors, 1):
        order_dict[color] = pos_nr
        print(f"  Position {pos_nr}: {color.upper()} (E={e_pos})")

    if order_dict:
        save_container_order(order_dict)
    else:
        print("[PRE-SCAN] Keine Container erkannt!")

    print(f"[PRE-SCAN] Fertig.\n")

    return order_dict


# ---------------------------------------
# Container-Scan und Drop
# ---------------------------------------
def find_and_drop_cube(cube_color):
    """
    Schwenkt E-Achse von SWEEP_E_START bis SWEEP_E_END in SWEEP_E_STEP-Schritten.
    Nach erster Erkennung: noch SWEEP_CENTER_STEPS weiter schwenken, dann zur
    am besten zentrierten Position zurueckfahren und dort ablegen.
    """
    print(f"\n[SCAN] Suche {cube_color.upper()} Container...")
    print(f"[CONFIG] Sweep: E={SWEEP_E_START} -> E={SWEEP_E_END}, Step={SWEEP_E_STEP}, Dwell={SWEEP_DWELL_MS}ms, Center={SWEEP_CENTER_STEPS}")

    e_positions = []
    e = SWEEP_E_START
    while e >= SWEEP_E_END:
        e_positions.append(e)
        e -= SWEEP_E_STEP
    total_steps = len(e_positions)

    print(f"[MOVE] Fahre zu Start-Scan-Position (E={SWEEP_E_START})...")
    clear_yolo_history()
    dexarm2.move_to(SWEEP_X, SWEEP_Y, SWEEP_Z, SWEEP_E_START)
    dexarm2.dealy_ms(SWEEP_DWELL_MS)

    best_e = None
    best_x_off = None
    best_conf = None
    center_remaining = 0

    for idx, e_pos in enumerate(e_positions):
        step_num = idx + 1

        if center_remaining > 0:
            print(f"\n[CENTER {SWEEP_CENTER_STEPS - center_remaining + 1}/{SWEEP_CENTER_STEPS}] E={e_pos}")
        else:
            print(f"\n[STEP {step_num}/{total_steps}] E={e_pos}")

        clear_yolo_history()

        if idx > 0:
            dexarm2.move_to(SWEEP_X, SWEEP_Y, SWEEP_Z, e_pos)

        dexarm2.dealy_ms(SWEEP_DWELL_MS)

        container_color, conf, x_off = get_best_container_by_color(target_color=cube_color)

        if container_color and container_color == cube_color:
            if best_e is None or abs(x_off) < abs(best_x_off):
                best_e = e_pos
                best_x_off = x_off
                best_conf = conf
                accuracy = (1 - abs(x_off)) * 100
                print(f"       Neues Optimum: E={e_pos}, xoff={x_off:+.3f} ({accuracy:.0f}%), conf={conf:.2f}")

            if center_remaining == 0:
                print(f"[CENTER] Erste Erkennung bei E={e_pos}, starte Zentrierung...")
                center_remaining = SWEEP_CENTER_STEPS
            else:
                center_remaining -= 1
        else:
            all_visible = get_all_visible_containers()
            if all_visible:
                colors_seen = [f"{c[0]}({c[1]:.2f})" for c in all_visible]
                print(f"       Sichtbar: {', '.join(colors_seen)} (kein {cube_color})")
            else:
                print(f"       Keine Container sichtbar")

            if center_remaining > 0:
                center_remaining -= 1

        if center_remaining == 0 and best_e is not None:
            accuracy = (1 - abs(best_x_off)) * 100
            print(f"\n[FOUND] {cube_color.upper()} best bei E={best_e} ({accuracy:.0f}%, conf={best_conf*100:.0f}%)")

            print(f"[DROP] Fahre zu E={best_e}...")
            dexarm2.move_to(SWEEP_X, SWEEP_Y, SWEEP_Z, best_e)
            dexarm2.dealy_ms(SWEEP_DWELL_MS)
            dexarm2.air_picker_stop()
            time.sleep(DROP_WAIT_TIME)

            print(f"[DROP] Wuerfel abgelegt!")
            return True

    if best_e is not None:
        accuracy = (1 - abs(best_x_off)) * 100
        print(f"\n[FOUND] {cube_color.upper()} best bei E={best_e} ({accuracy:.0f}%, conf={best_conf*100:.0f}%)")

        print(f"[DROP] Fahre zu E={best_e}...")
        dexarm2.move_to(SWEEP_X, SWEEP_Y, SWEEP_Z, best_e)
        dexarm2.dealy_ms(SWEEP_DWELL_MS)
        dexarm2.air_picker_stop()
        time.sleep(DROP_WAIT_TIME)

        print(f"[DROP] Wuerfel abgelegt!")
        return True

    print(f"\n[FEHLER] Kein {cube_color.upper()} nach vollst. Sweep gefunden!")
    return False

def return_pallet():
    dexarm2.move_to(-310, 140, 0, 155)
    dexarm2.move_to(-310, 140, -45, 155)
    dexarm2.air_picker_pick()
    dexarm2.move_to(-310, 140, 50, 155)
    dexarm2.move_to(-310, 30, 90, 155)
    dexarm2.move_to(-310, 30, 90, 195)
    dexarm2.move_to(-390, 10, 0, 195)
    time.sleep(1)
    dexarm2.air_picker_stop()
    dexarm2.move_to(-390, 30, 90, 195)
    dexarm2.move_to(0, 300, 0, 0)

# ---------------------------------------
# Cube handling
# ---------------------------------------
def handle_cube(color):
    print(f"\n{'='*70}")
    print(f"[WÜRFEL] {color.upper()}")
    print(f"{'='*70}")

    dexarm.conveyor_belt_stop()
    time.sleep(0.2)

    container_order = scan_container_order()

    print(f"\n[PICK] Greife Würfel...")   
    dexarm2.move_to(-310, 140, 0, 150)
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.move_to(-310, 140, -15, 150)
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.air_picker_pick()
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.move_to(-310, 140, 60, 150)
    time.sleep(PICKUP_WAIT_TIME)
    print(f"[PICK] ✓ Aufgenommen")

    print(f"\n[RESET] Lösche YOLO-History...")
    clear_yolo_history()
    time.sleep(RESET_WAIT_TIME)

    success = find_and_drop_cube(color)

    if success:
        position_nr = container_order.get(color)
        if position_nr is not None:
            save_drop_command(position_nr)

    if not success:
        print(f"\n[FALLBACK] Startposition...")
        dexarm2.move_to(0, 300, 50, 0)
        time.sleep(PICKUP_WAIT_TIME)
        dexarm2.air_picker_stop()
        time.sleep(DROP_WAIT_TIME)
    
    print(f"\n[HOME] Zurueck zur Maximalposition...")

    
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
                return_pallet()
                status = False
                break

        time.sleep(0.1)

    cleanup()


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
        dexarm2.move_to(0, 303, 60, -250)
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
