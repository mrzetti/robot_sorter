import argparse
import sys
import os
import time
import datetime
import threading
from contextlib import closing
import cv2
import numpy as np
import psycopg2
from Cam_dev import Cam_dev, video
from db_config import connect_postgres
from pydexarm import Dexarm

# ===============================================================================
# KONFIGURATION
# ===============================================================================

# DB Polling
DB_POLL_INTERVAL = 2

# Wartezeiten (Sekunden)
SCAN_WAIT_TIME = 0.2
ARM_MOVE_WAIT = 0.3
PICKUP_WAIT_TIME = 0.3
DROP_WAIT_TIME = 0.3
RESET_WAIT_TIME = 0.2

# Sweep-Konfiguration (E-Achsen-Sweep)
SWEEP_E_START = 100
SWEEP_E_END = -250
SWEEP_E_STEP = 15
SWEEP_DWELL_MS = 200
SWEEP_X = 0
SWEEP_Y = 330
SWEEP_Z = 60
SWEEP_CENTER_STEPS = 3
PRESCAN_DWELL_MS = 0
PRESCAN_E_STEP = 50

# YOLO Erkennungs-Toleranzen
YOLO_MIN_CONF = 0.85
YOLO_MIN_AREA = 3000
YOLO_MAX_AGE = 2.5
YOLO_HISTORY_SIZE = 40

# Container-Erkennungs-Toleranzen
CONTAINER_MAX_X_OFFSET = 0.55
CONTAINER_MIN_CONF = 0.85

# YOLO Kamera
YOLO_SOURCE = 1
YOLO_WEIGHTS = os.getenv("ROBOSIM_YOLO_WEIGHTS", r"d:/train4/weights/best.pt")

# Grid-Kamera (Bild vom Spielfeld)
GRID_CAMERA_INDEX = 2
GRID_CAMERA_WIDTH = 800
GRID_CAMERA_HEIGHT = 600
GRID_TILE_W = 200
GRID_TILE_H = 200
GRID_IMAGE_DIR = os.getenv("ROBOSIM_GRID_IMAGE_DIR", r"C:\Users\robosim\Models\RoboSim_LNDTv42_42_6\images")

# Wuerfel-Erkennung am Bandende (Quelle 0, 640x480)
# Der Wuerfel faehrt im Bild von links nach rechts.
# BAND_ROI_X1 legt die Stoppposition fest: groesser = Band stoppt spaeter.
BAND_ROI_X1 = 600
BAND_ROI_X2 = 640
BAND_ROI_Y1 = 0
BAND_ROI_Y2 = 240
BAND_MIN_PIXELS = 800       # Mindestgroesse der Wuerfelflaeche in Pixeln
BAND_STABLE_FRAMES = 3      # so viele Bilder hintereinander muss die Farbe gleich sein
BAND_TIMEOUT_S = 60         # danach gilt: kein Wuerfel angekommen
BAND_FLUSH_FRAMES = 5       # alte Kamerabilder vor der Erkennung verwerfen

# Gelb: gemessen Wuerfel V=241, Palette V=170, daher Grenze V 206
BAND_COLORS = {
    "red":    {"h": [(0, 10), (170, 180)], "s_min": 100, "v_min": 50},
    "yellow": {"h": [(24, 38)],            "s_min": 50,  "v_min": 206},
    "green":  {"h": [(40, 77)],            "s_min": 50,  "v_min": 50},
    "blue":   {"h": [(100, 124)],          "s_min": 50,  "v_min": 50},
}
GRID_TO_BAND_COLOR = {"rot": "red", "gelb": "yellow", "grün": "green", "blau": "blue"}

# ===============================================================================
# YOLO Import
# ===============================================================================
YOLO_AVAILABLE = False
try:
    import torch
    from ultralytics import YOLO
    YOLO_AVAILABLE = True
    print(f"[INFO] YOLO verfuegbar (Torch {torch.__version__})")
except Exception as e:
    YOLO_AVAILABLE = False
    print(f"[WARNUNG] YOLO nicht verfuegbar: {e}")

# ===============================================================================
# GLOBALS
# ===============================================================================
status = True
yolo_detections = []
yolo_lock = threading.Lock()
_yolo_model = None

dexarm = None   # COM3 - Hauptarm + Foerderband
dexarm2 = None  # COM4 - Sortierarm


# ===============================================================================
# DATENBANK
# ===============================================================================
def connectsql():
    try:
        return connect_postgres()
    except psycopg2.Error as e:
        print(f"[DB] Verbindung fehlgeschlagen: {e}")
        return None


def init_db():
    conn = connectsql()
    if not conn:
        raise RuntimeError("Keine Verbindung zur RoboSim-Datenbank")
    with closing(conn), conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS container_order (
                id SERIAL PRIMARY KEY,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                red INTEGER, green INTEGER, blue INTEGER, yellow INTEGER
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS commands (
                command VARCHAR(255),
                completed BOOLEAN DEFAULT FALSE,
                time VARCHAR(50)
            )
        """)
    print("[DB] Tabellen bereit")


def insert_command(command):
    conn = connectsql()
    if not conn:
        return
    try:
        with conn, conn.cursor() as cur:
            sql = 'INSERT INTO commands (command, completed, "time") VALUES (%s, %s, NOW())'
            cur.execute(sql, (command, False))
        print(f"[DB] Command eingefuegt: {command}")
    except Exception as e:
        print(f"[DB] INSERT Fehler: {e}")
    finally:
        conn.close()


def save_drop_command(position_nr):
    insert_command(f"wuerfel einsortiert_{position_nr}")


def save_container_order(order_dict):
    conn = connectsql()
    if not conn:
        return
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO container_order (red, green, blue, yellow) VALUES (%s, %s, %s, %s)",
        (order_dict.get("red"), order_dict.get("green"),
         order_dict.get("blue"), order_dict.get("yellow"))
    )
    conn.commit()
    cur.close()
    conn.close()
    print(f"[DB] Container-Reihenfolge gespeichert: {order_dict}")


def fetch_next_field_command():
    conn = connectsql()
    if not conn:
        return None, None
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT command, "time" FROM commands
                WHERE command ~ '^Feld_[0-9]+$'
                  AND completed = FALSE
                ORDER BY "time" ASC
                LIMIT 1
            """)
            row = cur.fetchone()
            if row:
                return row[0], row[1]
        return None, None
    except Exception as e:
        print(f"[DB] Poll-Fehler: {e}")
        return None, None
    finally:
        conn.close()


def mark_command_completed(command, time_val):
    conn = connectsql()
    if not conn:
        return
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                UPDATE commands SET completed = TRUE
                WHERE command = %s AND "time" = %s AND completed = FALSE
            """, (command, time_val))
        print(f"[DB] Command '{command}' als erledigt markiert")
    except Exception as e:
        print(f"[DB] UPDATE Fehler: {e}")
    finally:
        conn.close()


def fetch_grid_color(feld):
    """Farbe des Felds aus cube_init. None, wenn sie nicht lesbar ist."""
    conn = connectsql()
    if not conn:
        return None
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT "Würfel" FROM public.cube_init WHERE "Feld" = %s',
                        (int(feld.replace("Feld_", "")),))
            row = cur.fetchone()
            return row[0] if row else None
    except Exception as e:
        print(f"[DB] cube_init Lesefehler: {e}")
        return None
    finally:
        conn.close()


# ===============================================================================
# FELD-KOORDINATEN (3x4 Grid, Feld_1 bis Feld_12)
# ===============================================================================
def get_field_coordinates(feld):
    top_left     = np.array([80, 190])
    top_right    = np.array([-75, 190])
    bottom_left  = np.array([80, 305])
    bottom_right = np.array([-75, 305])

    rows, cols = 3, 4
    field_number = int(feld.strip().replace("Feld_", ""))
    r, c = divmod(field_number - 1, cols)

    left_interp  = top_left + (bottom_left - top_left) * ((r + 0.5) / rows)
    right_interp = top_right + (bottom_right - top_right) * ((r + 0.5) / rows)
    cell_center  = left_interp + (right_interp - left_interp) * ((c + 0.5) / cols)
    return cell_center


# ===============================================================================
# PALETTE AUFNEHMEN (dexarm / COM3)
# ===============================================================================
def palette():
    try:
        dexarm.move_to(-185, 290, 70, 0)
        dexarm.move_to(-185, 290, 30, 0)
        dexarm.air_picker_pick()
        dexarm.move_to(-185, 290, 70, 0)
        dexarm.move_to(-195, 120, 50, 0)
        insert_command("PALETTE FOERDERBAND")
        dexarm.air_picker_stop()
        dexarm.move_to(0, 315, 80, 0)
    except Exception as e:
        print(f"[PALETTE] Fehler: {e}")


# ===============================================================================
# WUERFEL AUS FELD AUFNEHMEN (dexarm / COM3)
# ===============================================================================
def pick_cube_from_field(feld):
    x, y = get_field_coordinates(feld)

    z_pick = -40
    z_safe = 80
    z_place = 70
    drop_x = -195
    drop_y = 120

    dexarm.move_to(x, y, z_safe, 0)
    dexarm.move_to(x, y, z_pick, 0)
    dexarm.air_picker_pick()
    dexarm.move_to(x, y, z_safe, 0)
    dexarm.move_to(-80, 300, z_safe, 0)
    dexarm.move_to(drop_x, drop_y, z_safe, 0)
    dexarm.move_to(drop_x, drop_y, z_place, 0)
    dexarm.air_picker_stop()
    dexarm.move_to(drop_x, drop_y, z_safe, 0)
    dexarm.move_to(0, 315, 80, 0)
    dexarm.conveyor_belt_backward(2000)
    insert_command("pallethold")


# ===============================================================================
# YOLO
# ===============================================================================
def clear_yolo_history():
    with yolo_lock:
        yolo_detections.clear()


def get_best_container_by_color(target_color):
    with yolo_lock:
        now = time.time()
        candidates = []
        for t, name, x_off, y_off, conf in yolo_detections:
            age = now - t
            color = name.replace("container_", "")
            if (age <= YOLO_MAX_AGE and color == target_color
                    and abs(x_off) <= CONTAINER_MAX_X_OFFSET
                    and conf >= CONTAINER_MIN_CONF):
                candidates.append((t, color, conf, x_off, age))

        if not candidates:
            return None, 0, 0

        candidates.sort(key=lambda x: abs(x[3]))
        best = candidates[0]
        accuracy = (1 - abs(best[3])) * 100
        print(f"[MATCH] {target_color.upper()} gefunden: "
              f"xoff={best[3]:+.3f} (~{accuracy:.0f}%), "
              f"conf={best[2]:.2f}, age={best[4]:.2f}s")
        return best[1], best[2], best[3]


def get_all_visible_containers():
    with yolo_lock:
        now = time.time()
        visible = []
        for t, name, x_off, y_off, conf in yolo_detections:
            age = now - t
            if age <= YOLO_MAX_AGE and "container_" in name:
                color = name.replace("container_", "")
                visible.append((color, conf, x_off, age))
        return visible


def _norm_offset_xy(box_xywh, w, h):
    cx = float(box_xywh[0].item())
    cy = float(box_xywh[1].item())
    x = (cx - w / 2) / (w / 2)
    y = (cy - h / 2) / (h / 2)
    return x, y


def yolo_thread():
    global yolo_detections
    print(f"[YOLO] Starte Stream von Source {YOLO_SOURCE}")

    for r in _yolo_model.predict(
        source=YOLO_SOURCE, stream=True, show=False,
        conf=0.84, iou=0.9, verbose=False
    ):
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


# ===============================================================================
# GRID-BILD (Kamera 2 - Spielfeld fotografieren + Farben in DB schreiben)
# ===============================================================================
GRID_HSV_RANGES = {
    "rot":  {"min": 0, "max": 10, "alt_min": 170, "alt_max": 180},
    "gelb": {"min": 24, "max": 34},
    "grün": {"min": 35, "max": 77},
    "blau": {"min": 100, "max": 124},
}
GRID_MIN_SATURATION = 50
GRID_MIN_VALUE = 50


def capture_grid_image():
    os.makedirs(GRID_IMAGE_DIR, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    image_path = os.path.join(GRID_IMAGE_DIR, f"{timestamp}.jpg")

    cam = Cam_dev(scan=False)
    try:
        cam.open(GRID_CAMERA_INDEX, GRID_CAMERA_WIDTH, GRID_CAMERA_HEIGHT)
        frame = cam.get_img(1) if cam.status else None
    finally:
        cam.close()

    if frame is None:
        print("[GRID] Kein Bild von Grid-Kamera erhalten")
        return None, None

    cv2.imwrite(image_path, frame)
    print(f"[GRID] Bild gespeichert: {image_path}")
    return image_path, frame


def split_into_tiles(image):
    h, w = image.shape[:2]
    cols = w // GRID_TILE_W
    rows = h // GRID_TILE_H
    tiles = []
    for row in range(rows):
        for col in range(cols):
            y1 = row * GRID_TILE_H
            y2 = y1 + GRID_TILE_H
            x1 = col * GRID_TILE_W
            x2 = x1 + GRID_TILE_W
            tiles.append(image[y1:y2, x1:x2])
    return tiles


def tile_color_hsv(tile):
    hsv = cv2.cvtColor(tile, cv2.COLOR_BGR2HSV)
    h_ch, s_ch, v_ch = cv2.split(hsv)

    avg_s = float(np.mean(s_ch))
    avg_v = float(np.mean(v_ch))
    if avg_s < GRID_MIN_SATURATION or avg_v < GRID_MIN_VALUE:
        return "leer"

    hue_mode = int(np.argmax(np.bincount(h_ch.flatten())))
    for color_name, ranges in GRID_HSV_RANGES.items():
        if ranges["min"] <= hue_mode <= ranges["max"]:
            return color_name
        if "alt_min" in ranges and ranges["alt_min"] <= hue_mode <= ranges["alt_max"]:
            return color_name
    return "leer"


def process_grid_image(image):
    tiles = split_into_tiles(image)
    results = []
    for idx, tile in enumerate(tiles):
        color = tile_color_hsv(tile)
        results.append({"Wuerfel": color, "Feld": 12 - idx})
    return results


def write_cube_init(results):
    conn = connectsql()
    if not conn:
        return
    try:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS public.cube_init")
            cur.execute("""
                CREATE TABLE public.cube_init (
                    "Würfel" VARCHAR(20),
                    "Feld"   INTEGER
                )
            """)
            for r in results:
                cur.execute(
                    'INSERT INTO public.cube_init ("Würfel", "Feld") VALUES (%s, %s)',
                    (r["Wuerfel"], r["Feld"]),
                )
        conn.commit()
        print(f"[GRID] cube_init geschrieben ({len(results)} Zeilen)")
    except Exception as e:
        print(f"[GRID] DB-Fehler: {e}")
    finally:
        conn.close()


def update_grid_snapshot():
    try:
        image_path, frame = capture_grid_image()
        if frame is None:
            return
        results = process_grid_image(frame)
        write_cube_init(results)
        insert_command("update cube_init")
        print("[GRID] Grid-Snapshot aktualisiert")
    except Exception as e:
        print(f"[GRID] Fehler: {e}")


# ===============================================================================
# CONTAINER PRE-SCAN
# ===============================================================================
def scan_container_order():
    print(f"\n[PRE-SCAN] Erkenne Container-Reihenfolge...")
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
    return order_dict
    


# ===============================================================================
# CONTAINER SWEEP + DROP
# ===============================================================================
def find_and_drop_cube(cube_color):
    print(f"\n[SCAN] Suche {cube_color.upper()} Container...")
    e_positions = []
    e = SWEEP_E_START
    while e >= SWEEP_E_END:
        e_positions.append(e)
        e -= SWEEP_E_STEP
    total_steps = len(e_positions)

    clear_yolo_history()
    dexarm2.move_to(SWEEP_X, SWEEP_Y, SWEEP_Z, SWEEP_E_START)
    dexarm2.dealy_ms(SWEEP_DWELL_MS)

    best_e = None
    best_x_off = None
    best_conf = None
    center_remaining = 0

    for idx, e_pos in enumerate(e_positions):
        if center_remaining > 0:
            print(f"[CENTER {SWEEP_CENTER_STEPS - center_remaining + 1}/{SWEEP_CENTER_STEPS}] E={e_pos}")
        else:
            print(f"[STEP {idx+1}/{total_steps}] E={e_pos}")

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
            print(f"\n[FOUND] {cube_color.upper()} best bei E={best_e} "
                  f"({accuracy:.0f}%, conf={best_conf*100:.0f}%)")
            dexarm2.move_to(SWEEP_X, SWEEP_Y, SWEEP_Z, best_e)
            dexarm2.dealy_ms(SWEEP_DWELL_MS)
            dexarm2.air_picker_stop()
            time.sleep(DROP_WAIT_TIME)
            print(f"[DROP] Wuerfel abgelegt!")
            return True

    if best_e is not None:
        accuracy = (1 - abs(best_x_off)) * 100
        print(f"\n[FOUND] {cube_color.upper()} best bei E={best_e} "
              f"({accuracy:.0f}%, conf={best_conf*100:.0f}%)")
        dexarm2.move_to(SWEEP_X, SWEEP_Y, SWEEP_Z, best_e)
        dexarm2.dealy_ms(SWEEP_DWELL_MS)
        dexarm2.air_picker_stop()
        time.sleep(DROP_WAIT_TIME)
        print(f"[DROP] Wuerfel abgelegt!")
        return True

    print(f"\n[FEHLER] Kein {cube_color.upper()} nach vollst. Sweep gefunden!")
    return False


# ===============================================================================
# PALETTE ZURUECKFUEHREN (dexarm2 / COM4)
# ===============================================================================
def return_pallet():
    dexarm2.move_to(-310, 140, 0, 155)
    dexarm2.move_to(-310, 140, -48, 167)
    dexarm2.air_picker_pick()
    dexarm2.move_to(-310, 140, 50, 167)
    dexarm2.move_to(-310, 30, 90, 167)
    dexarm2.move_to(-310, 30, 90, 195)
    dexarm2.move_to(-390, 10, 0, 195)
    time.sleep(1)
    dexarm2.air_picker_stop()
    insert_command("return_pallet")
    dexarm2.move_to(-390, 30, 90, 195)
    dexarm2.move_to(0, 330, 60, -250)


# ===============================================================================
# WUERFEL SORTIEREN (dexarm2 / COM4)
# ===============================================================================
def handle_cube(color):
    print(f"\n{'='*70}")
    print(f"[WUERFEL] {color.upper()}")
    print(f"{'='*70}")

    dexarm.conveyor_belt_stop()
    time.sleep(0.2)

    threading.Thread(target=update_grid_snapshot, daemon=True).start()

    container_order = scan_container_order()
    insert_command("reload_container")

    print(f"\n[PICK] Greife Wuerfel...")
    dexarm2.move_to(-330, 140, 0, 157)
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.move_to(-330, 140, -20, 157)
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.air_picker_pick()
    time.sleep(PICKUP_WAIT_TIME)
    dexarm2.move_to(-325, 140, 60, 157)
    time.sleep(PICKUP_WAIT_TIME)
    print(f"[PICK] Aufgenommen")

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

    clear_yolo_history()
    time.sleep(RESET_WAIT_TIME)
    print(f"[DONE] {color.upper()} fertig!\n")


# ===============================================================================
# WUERFEL-FARBE AM FOERDERBAND ERKENNEN
# ===============================================================================
def largest_blob(mask):
    """Groesste zusammenhaengende Flaeche und ihre rechte Kante im Messbereich."""
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count <= 1:
        return 0, 0
    idx = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    right = int(stats[idx, cv2.CC_STAT_LEFT] + stats[idx, cv2.CC_STAT_WIDTH])
    return int(stats[idx, cv2.CC_STAT_AREA]), right


def detect_cube_in_roi(img):
    """Liefert (Farbe, Pixel, rechte Kante im Bild) des groessten Wuerfels im Messbereich."""
    hsv = cv2.medianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2HSV), 5)
    roi = hsv[BAND_ROI_Y1:BAND_ROI_Y2, BAND_ROI_X1:BAND_ROI_X2]
    best_color, best_pixels, best_right = None, 0, 0
    for color, cfg in BAND_COLORS.items():
        mask = np.zeros(roi.shape[:2], np.uint8)
        for h_min, h_max in cfg["h"]:
            part = cv2.inRange(roi, (h_min, cfg["s_min"], cfg["v_min"]), (h_max, 255, 255))
            mask = cv2.bitwise_or(mask, part)
        pixels, right = largest_blob(mask)
        if pixels > best_pixels:
            best_color, best_pixels, best_right = color, pixels, right
    if best_pixels < BAND_MIN_PIXELS:
        return None, best_pixels, 0
    return best_color, best_pixels, BAND_ROI_X1 + best_right


def wait_for_cube():
    """Wartet auf einen Wuerfel im Messbereich. Eine leere Palette loest nichts aus."""
    print("[BAND] Warte auf Wuerfel...")
    for _ in range(BAND_FLUSH_FRAMES):
        video.get_img(0)

    start = time.time()
    last_color, stable = None, 0
    while status and time.time() - start < BAND_TIMEOUT_S:
        frame = video.get_img(0)
        if frame is None:
            last_color, stable = None, 0
            time.sleep(0.05)
            continue
        color, pixels, right_x = detect_cube_in_roi(frame)
        stable = stable + 1 if color and color == last_color else (1 if color else 0)
        last_color = color
        if stable >= BAND_STABLE_FRAMES:
            print(f"[BAND] Wuerfel erkannt: {color.upper()} ({pixels} Pixel, "
                  f"rechte Kante x={right_x}, X1={BAND_ROI_X1})")
            return color
        time.sleep(0.05)
    return None


# ===============================================================================
# GESAMTABLAUF FUER EIN FELD
# ===============================================================================
def process_field_command(feld, time_val):
    field_number = int(feld.replace("Feld_", ""))
    if field_number < 1 or field_number > 12:
        print(f"[FEHLER] Ungueltige Feldnummer: {field_number} (erlaubt: 1-12)")
        return

    print(f"\n{'#'*70}")
    print(f"[START] Verarbeite {feld}")
    print(f"{'#'*70}\n")

    # Farbe aus der Grid-Erkennung vor dem Greifen festhalten
    grid_color = fetch_grid_color(feld)
    print(f"[GRID] {feld}: {grid_color}")
    if grid_color == "leer":
        print(f"[FEHLER] {feld} ist laut cube_init leer, Abbruch.")
        mark_command_completed(feld, time_val)
        return
    expected = GRID_TO_BAND_COLOR.get(grid_color)

    # 1. Palette aufnehmen und auf Foerderband legen
    print("[SCHRITT 1/4] Palette aufnehmen...")
    palette()

    # 2. Wuerfel aus Feld aufnehmen, auf Foerderband legen, Band starten
    print(f"[SCHRITT 2/4] Wuerfel aus {feld} aufnehmen...")
    pick_cube_from_field(feld)

    # 3. Warten bis Wuerfel am Ende ankommt, Farbe per HSV erkennen
    print("[SCHRITT 3/4] Warte auf Wuerfel-Erkennung...")
    band_color = wait_for_cube()
    if band_color is None:
        dexarm.conveyor_belt_stop()
        print("[FEHLER] Kein Wuerfel angekommen, Band gestoppt. Palette bitte von Hand entnehmen.")
        mark_command_completed(feld, time_val)
        return

    color = expected or band_color
    if expected and band_color != expected:
        print(f"[WARNUNG] Grid={expected.upper()}, Band={band_color.upper()}: "
              f"sortiere nach Grid-Farbe {expected.upper()}")

    # 4. Wuerfel in richtigen Container einsortieren (Grid-Snapshot nach Foerderband-Stopp)
    print(f"[SCHRITT 4/4] Wuerfel sortieren ({color.upper()})...")
    handle_cube(color)

    # Palette zurueckfuehren
    print("[PALETTE] Palette zurueckfuehren...")
    return_pallet()

    # Feld-Befehl als erledigt markieren
    mark_command_completed(feld, time_val)

    print(f"\n[FERTIG] {feld} komplett abgearbeitet.\n")


# ===============================================================================
# CLEANUP
# ===============================================================================
def cleanup():
    global status
    print("\n[INFO] Beende...")
    status = False
    time.sleep(0.5)

    actions = [video.close]
    if dexarm is not None:
        actions.extend((dexarm.conveyor_belt_stop, dexarm.close))
    if dexarm2 is not None:
        actions.extend((dexarm2.air_picker_stop, lambda: dexarm2.move_to(0, 303, 60, -250), dexarm2.close))
    for action in actions:
        try:
            action()
        except Exception as error:
            print(f"[WARNUNG] Aufräumen fehlgeschlagen: {error}")

    print("[INFO] Beendet.")


# ===============================================================================
# MAIN
# ===============================================================================
def main(stop_requested=None):
    global dexarm, dexarm2, _yolo_model

    if stop_requested is None:
        stop_requested = threading.Event()

    print("=" * 70)
    print(" RoboSim - Vereinigtes Steuerungsskript")
    print("=" * 70)

    if stop_requested.is_set():
        return
    if not YOLO_AVAILABLE:
        raise RuntimeError("Ultralytics und PyTorch werden für die Zielbehälter-Erkennung benötigt.")
    if not os.path.isfile(YOLO_WEIGHTS):
        raise FileNotFoundError(f"Zielbehälter-Modell fehlt: {YOLO_WEIGHTS} (ROBOSIM_YOLO_WEIGHTS)")
    print(f"[YOLO] Lade Modell: {YOLO_WEIGHTS}")
    _yolo_model = YOLO(YOLO_WEIGHTS)
    container_classes = {f"container_{color}" for color in BAND_COLORS}
    if container_classes.isdisjoint(_yolo_model.names.values()):
        raise ValueError("Das Modell enthält keine unterstützten Zielbehälter-Klassen (container_*).")

    print("\n[INIT] Datenbank...")
    init_db()

    if stop_requested.is_set():
        return
    print("[INIT] HSV-Kamera (Source 0)...")
    video.open(0, 640, 480)
    if not video.status:
        raise RuntimeError("Bandkamera (Source 0) konnte nicht geöffnet werden.")

    if stop_requested.is_set():
        return
    print("[INIT] Roboterarme...")
    dexarm = Dexarm(port="COM3")
    dexarm2 = Dexarm(port="COM4")

    print("[INIT] Startposition...")
    dexarm2.move_to(0, 330, 60, -250)
    dexarm.move_to(0, 315, 80, 0)
    if stop_requested.wait(0.1):
        return

    print("[INIT] Starte YOLO...")
    threading.Thread(target=yolo_thread, daemon=True).start()
    if stop_requested.wait(3):
        return
    print("[INIT] YOLO laeuft")

    print("[INIT] Grid-Snapshot (Initialzustand)...")
    update_grid_snapshot()

    print(f"\n[SYSTEM] Bereit - warte auf Feld_X Befehle aus der Datenbank...")
    print(f"[SYSTEM] Polling-Intervall: {DB_POLL_INTERVAL}s\n")

    while not stop_requested.is_set():
        command, time_val = fetch_next_field_command()
        if stop_requested.is_set():
            break

        if command is not None:
            print(f"[DB] Neuer Befehl empfangen: {command}")
            print("[DB] Polling pausiert bis Ablauf abgeschlossen.")
            try:
                process_field_command(command, time_val)
            except Exception as e:
                print(f"[FEHLER] Bei Verarbeitung von {command}: {e}")
                import traceback
                traceback.print_exc()
            print("[DB] Polling wieder aktiv.\n")
        else:
            stop_requested.wait(DB_POLL_INTERVAL)


def stop_when_stdin_closes(stop_requested):
    # Avoid a buffered stdin lock at exit if the controller fails before Stop.
    os.read(sys.stdin.fileno(), 1)
    stop_requested.set()
    print("[SYSTEM] Stopp angefordert. Laufender Auftrag wird beendet.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stop-on-stdin-close", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    stop_requested = threading.Event()
    if args.stop_on_stdin_close:
        threading.Thread(target=stop_when_stdin_closes, args=(stop_requested,), daemon=True).start()
    try:
        main(stop_requested)
    except KeyboardInterrupt:
        print("\n[WARNUNG] Abbruch durch Benutzer")
    except Exception as e:
        print(f"\n[FEHLER] {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        cleanup()
