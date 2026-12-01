import sys
import os
import time
import datetime
import cv2
import numpy as np
import psycopg2
from db_config import DB_PASSWORD

# ---------------------------------------------------------------------------
# Configuration (matches KNIME DB Connector #312)
# ---------------------------------------------------------------------------
DB_HOST = "localhost"
DB_PORT = 5431
DB_NAME = "robosim"
DB_USER = "postgres"

CAMERA_INDEX = 2
CAMERA_WIDTH = 800
CAMERA_HEIGHT = 600

TILE_W = 200
TILE_H = 200

IMAGE_DIR = r"C:\Users\robosim\Models\RoboSim_LNDTv42_42_6\images"
CAMDEV_PATH = r"C:\Users\robosim\Models\RoboSim_LNDTv42_42_6\skripte" 

POLL_INTERVAL_S = 10
MAX_ITERATIONS = 10000

# ---------------------------------------------------------------------------
# Camera helpers – try Cam_dev first, fall back to raw OpenCV
# ---------------------------------------------------------------------------
_use_camdev = False
try:
    if CAMDEV_PATH not in sys.path:
        sys.path.insert(0, CAMDEV_PATH)
    from Cam_dev import video
    _use_camdev = True
    print("[CAM] Using Cam_dev module")
except ImportError:
    print("[CAM] Cam_dev not available, using OpenCV directly")


def capture_image():
    """Capture a single frame and save it as a timestamped JPEG.
    Returns the file path of the saved image.
    Mirrors Python Script node #308 in the KNIME workflow.
    """
    os.makedirs(IMAGE_DIR, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    image_path = os.path.join(IMAGE_DIR, f"{timestamp}.jpg")

    if _use_camdev:
        video.open(CAMERA_INDEX, CAMERA_WIDTH, CAMERA_HEIGHT)
        frame = video.get_img(1)
    else:
        cap = cv2.VideoCapture(CAMERA_INDEX)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
        ret, frame = cap.read()
        cap.release()
        if not ret:
            frame = None

    if frame is None:
        raise RuntimeError("Kein Bild von Kamera erhalten")

    cv2.imwrite(image_path, frame)
    print(f"[IMG] Bild gespeichert: {image_path}")
    return image_path, frame


# ---------------------------------------------------------------------------
# Image processing – replaces MetaNodes #303 (Pixel) and #302 (Farbwerte)
# ---------------------------------------------------------------------------
def split_into_tiles(image):
    """Split an image into a grid of TILE_W x TILE_H tiles.
    Mirrors Splitter node #81 (annotation: 'Teilen in 12 Einzelbilder').
    Returns a list of (tile_index_0based, tile_bgr) tuples.
    """
    h, w = image.shape[:2]
    cols = w // TILE_W
    rows = h // TILE_H
    tiles = []
    for row in range(rows):
        for col in range(cols):
            y1 = row * TILE_H
            y2 = y1 + TILE_H
            x1 = col * TILE_W
            x2 = x1 + TILE_W
            tile = image[y1:y2, x1:x2]
            tiles.append(tile)
    return tiles


HSV_RANGES = {
    "rot":  {"min": 0, "max": 10, "alt_min": 170, "alt_max": 180},
    "gelb": {"min": 24, "max": 34},
    "grün": {"min": 35, "max": 77},
    "blau": {"min": 100, "max": 124},
}
MIN_SATURATION = 50
MIN_VALUE = 50


def tile_color_hsv(tile):
    """Detect the dominant colour of a tile using HSV hue analysis.
    Uses the same HSV ranges as stopAndSort.py which are proven to work
    on this camera hardware.
    """
    hsv = cv2.cvtColor(tile, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)

    avg_s = float(np.mean(s))
    avg_v = float(np.mean(v))

    if avg_s < MIN_SATURATION or avg_v < MIN_VALUE:
        return "leer"

    hue_mode = int(np.argmax(np.bincount(h.flatten())))

    for color_name, ranges in HSV_RANGES.items():
        if ranges["min"] <= hue_mode <= ranges["max"]:
            return color_name
        if "alt_min" in ranges and ranges["alt_min"] <= hue_mode <= ranges["alt_max"]:
            return color_name

    return "leer"


def process_image(image):
    """Full image-processing pipeline.
    Returns a list of dicts with keys 'Würfel' (colour) and 'Feld' (1-based).
    Mirrors: Splitter#81 → MetaNode#303 → MetaNode#302 → ColumnFilter#310
             → Sorter#345 → MathFormula#311
    """
    tiles = split_into_tiles(image)
    results = []
    for idx, tile in enumerate(tiles):
        color = tile_color_hsv(tile)
        b_ch, g_ch, r_ch = cv2.split(tile)
        r, g, b = float(np.mean(r_ch)), float(np.mean(g_ch)), float(np.mean(b_ch))
        results.append({
            "Würfel": color,
            "Feld": 12 - idx,       # MathFormula #311: $$ROWINDEX$$ + 1
            "Rot": round(r, 2),
            "Grün": round(g, 2),
            "Blau": round(b, 2),
        })
    return results


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
def get_connection():
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT,
        dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD,
    )



def write_cube_init(conn, results):
    """Write colour results to 'cube_init' (drop + recreate).
    Mirrors DB Writer (deprecated) #313:
      table = public.cube_init, columns = [Würfel, Feld], dropExisting = true.
    """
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
                (r["Würfel"], r["Feld"]),
            )
    conn.commit()
    print(f"[DB] cube_init geschrieben ({len(results)} Zeilen)")


def write_command(conn, command_text):
    """Insert a command row into 'commands'.
    Mirrors Table Creator (deprecated) #315 → Joiner#319 → Column Renamer#320
           → DB Writer (deprecated) #314.
    """
    now_str = datetime.datetime.now().isoformat()
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO public.commands (command, completed, "time") VALUES (%s, %s, %s)',
            (command_text, False, now_str),
        )
    conn.commit()
    print(f"[DB] Command geschrieben: '{command_text}'")



# ---------------------------------------------------------------------------
# Main loop – mirrors the Recursive Loop (nodes #325 / #326)
# ---------------------------------------------------------------------------

def main():
    print("[START] Bildverarbeitung")

    conn = get_connection()

    try:
        image_path, frame = capture_image()

        results = process_image(frame)

        write_cube_init(conn, results)

        write_command(conn, "update cube_init")

        print("[DONE] cube_init aktualisiert")

    except Exception as e:
        print(f"[ERROR] {e}")
        raise

    finally:
        conn.close()
   
if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[INFO] Abgebrochen durch Benutzer.")
    except Exception as e:
        print(f"\n[FATAL] {e}")
        import traceback
        traceback.print_exc()
