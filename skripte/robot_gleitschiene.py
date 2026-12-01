import time
import sys
import threading
import cv2
import numpy as np
import psycopg2
from statistics import mean, median
from collections import Counter
from Cam_dev import *
from Serial_tool import *
from pydexarm import Dexarm
import pymssql
from datetime import datetime
import json
from db_config import DB_PASSWORD, external_db_credentials

db_name_extern = "simrob"
db_name_lokal = "robosim"

status = True
sql_command = None
last_timestamp = None

def ensure_table_exists():
    # Extern
    try:
        conn_extern = pymssql.connect(
            **external_db_credentials(),
            database=db_name_extern,
            port=1433
        )
        cursor_extern = conn_extern.cursor()
        cursor_extern.execute("""
            IF NOT EXISTS (SELECT * FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'commands_table')
            BEGIN
                CREATE TABLE commands_table (
                    id INT IDENTITY(1,1) PRIMARY KEY,
                    command NVARCHAR(255),
                    created_at DATETIME DEFAULT GETDATE()
                )
            END
        """)
        conn_extern.commit()
        print("✅ Tabelle extern erstellt.")
    except Exception as e:
        print(f"❌ Fehler extern: {e}")
    finally:
        if 'conn_extern' in locals():
            conn_extern.close()

    # Lokal
    try:
        conn_lokal = psycopg2.connect(
            host="localhost",
            port=5431,
            user="postgres",
            password=DB_PASSWORD,
            database=db_name_lokal
        )
        cursor_lokal = conn_lokal.cursor()
        cursor_lokal.execute("""
            CREATE TABLE IF NOT EXISTS commands_table (
                id SERIAL PRIMARY KEY,
                command TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn_lokal.commit()
        print("✅ Tabelle lokal erstellt.")
    except Exception as e:
        print(f"❌ Fehler lokal: {e}")
    finally:
        if 'conn_lokal' in locals():
            conn_lokal.close()



def insert_command(command_text):
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    ALWAYS_ALLOW_DUPLICATES = {"DROP", "PALETTE LEGO", "Prozess Ende"}
    
    def is_duplicate_last(conn, table, colname, value):
        try:
            cursor = conn.cursor()
            cursor.execute(f"SELECT {colname} FROM {table} ORDER BY created_at DESC LIMIT 1")
            row = cursor.fetchone()
            return row and row[0] == value
        except Exception as e:
            print(f"⚠️ Fehler bei Duplikatsprüfung: {e}")
            return False

    # --- EXTERNE DB ---
    try:
        conn_extern = pymssql.connect(
            **external_db_credentials(),
            database=db_name_extern,
            port=1433
        )
        if command_text in ALWAYS_ALLOW_DUPLICATES or not is_duplicate_last(conn_extern, "commands_table", "command", command_text):
            cursor = conn_extern.cursor()
            cursor.execute("INSERT INTO commands_table (command, created_at) VALUES (%s, %s)", (command_text, timestamp))
            conn_extern.commit()
            print(f"✅ Extern gespeichert: {command_text}")
            cursor.close()
        else:
            print(f"⏩ Externer Befehl übersprungen (doppelt): {command_text}")
        conn_extern.close()
    except Exception as e:
        print(f"❌ Fehler bei externer DB: {e}")

    # --- LOKALE DB ---
    try:
        conn_lokal = psycopg2.connect(
            host="localhost",
            port=5431,
            user="postgres",
            password=DB_PASSWORD,
            database=db_name_lokal
        )
        if command_text in ALWAYS_ALLOW_DUPLICATES or not is_duplicate_last(conn_lokal, "commands_table", "command", command_text):
            cursor = conn_lokal.cursor()
            cursor.execute("INSERT INTO commands_table (command, created_at) VALUES (%s, %s)", (command_text, timestamp))
            conn_lokal.commit()
            print(f"✅ Lokal gespeichert: {command_text}")
            cursor.close()
        else:
            print(f"⏩ Lokaler Befehl übersprungen (doppelt): {command_text}")
        conn_lokal.close()
    except Exception as e:
        print(f"❌ Fehler bei lokaler DB: {e}")
    finally:
        if 'conn_lokal' in locals():
            conn_lokal.close()


def get_last_color_command():
    query = """
        SELECT command FROM commands_table 
        WHERE command NOT IN ('FOERDERBAND START', 'FOERDERBAND STOP')
        ORDER BY created_at DESC
    """

    # Versuche zuerst extern
    try:
        conn_extern = pymssql.connect(
            **external_db_credentials(),
            database=db_name_extern,
            port=1433
        )
        cursor_extern = conn_extern.cursor()
        cursor_extern.execute("SELECT TOP 1 * FROM (" + query + ") AS sub")
        row = cursor_extern.fetchone()
        conn_extern.close()
        if row:
            return row[0]
    except Exception as e:
        print(f"⚠️ Fehler bei externer Abfrage: {e}")

    # Fallback: lokal
    try:
        conn_lokal = psycopg2.connect(
            host="localhost",
            port=5431,
            user="postgres",
            password=DB_PASSWORD,
            database=db_name_lokal
        )
        cursor_lokal = conn_lokal.cursor()
        cursor_lokal.execute(query + " LIMIT 1")
        row = cursor_lokal.fetchone()
        conn_lokal.close()
        if row:
            return row[0]
    except Exception as e:
        print(f"⚠️ Fehler bei lokaler Abfrage: {e}")

    return None

def fetch_commands_loop():
    global sql_command, last_timestamp
    query = "SELECT command, created_at FROM commands_table ORDER BY created_at DESC"

    def process_row(row):
        global sql_command, last_timestamp
        command, timestamp = row
        if last_timestamp is None or timestamp > last_timestamp:
            sql_command = command
            last_timestamp = timestamp
            print(f"🔄 SQL-Befehl aktualisiert: {sql_command} (Zeit: {last_timestamp})")

    while True:
        try:
            # EXTERN zuerst
            conn_extern = pymssql.connect(
                **external_db_credentials(),
                database=db_name_extern,
                port=1433
            )
            cursor_extern = conn_extern.cursor()
            cursor_extern.execute("SELECT TOP 1 command, created_at FROM commands_table ORDER BY created_at DESC")
            row = cursor_extern.fetchone()
            conn_extern.close()
            if row:
                process_row(row)
        except Exception as e:
            print(f"⚠️ Fehler bei EXTERN: {e}")
            try:
                # Fallback: LOKAL
                conn_lokal = psycopg2.connect(
                    host="localhost",
                    port=5431,
                    user="postgres",
                    password=DB_PASSWORD,
                    database=db_name_lokal
                )
                cursor_lokal = conn_lokal.cursor()
                cursor_lokal.execute(query + " LIMIT 1")
                row = cursor_lokal.fetchone()
                conn_lokal.close()
                if row:
                    process_row(row)
            except Exception as e2:
                print(f"⚠️ Fehler bei LOKAL: {e2}")

        time.sleep(2)


x, y, z = 0, 300, 0

g = 0  # Gleitschiene

# 🎛 Dexarm Initialisierung (COM4 für 2. Roboter)
dexarm2 = Dexarm(port="COM4")
dexarm2.move_to(0, 300, 0, 0)

# 🎨 Farben mit HSV-Bereich und Positionen
data_color = {
    "red": {"pos": [-330, 80], "num": 0, "min": 0, "max": 10, "alt_min": 170, "alt_max": 180},
    "green": {"pos": [-270, 80], "num": 0, "min": 35, "max": 77},
    "blue": {"pos": [-210, 80], "num": 0, "min": 100, "max": 124},
    "yellow": {"pos": [-270, 130], "num": 0, "min": 24, "max": 34},
}

def recogn_area_hsv(img):
    """Berechnet den Durchschnitts-HSV-Wert des Bildbereichs mit Rauschfilterung."""
    size = 80
    img_half_w = 240
    img_half_h = 320

    # Rauschunterdrückung mit Median-Blur
    img = cv2.medianBlur(img, 5)

    hsv_h = []
    hsv_s = []
    hsv_v = []
    
    for i in range(img_half_w - size, img_half_w + size):
        hsv_h.append(img[img_half_h, i][0])  # Farbton (H)
        hsv_s.append(img[img_half_h, i][1])  # Sättigung (S)
        hsv_v.append(img[img_half_h, i][2])  # Helligkeit (V)
    
    for i in range(img_half_h - size, img_half_h + size):
        hsv_h.append(img[i, img_half_w][0])
        hsv_s.append(img[i, img_half_w][1])
        hsv_v.append(img[i, img_half_w][2])

    hsv = hsv_h  # Für bisherigen Farbwert-Check

    h_data = {
        'aver_val': mean(hsv),
        'max_val': max(hsv),
        'min_val': min(hsv),
        'mid_val': median(hsv),
        'mum_val': int(np.argmax(np.bincount(hsv))),
        'data_group': Counter(hsv),
        'len': len(Counter(hsv))
    }

    # Berechne Durchschnitt für Sättigung und Helligkeit
    avg_saturation = mean(hsv_s)
    avg_value = mean(hsv_v)

    # Prüfe, wie viele Pixel in den relevanten Farbtonbereich fallen
    relevant_pixels = sum(1 for h in hsv if h_data['min_val'] <= h <= h_data['max_val'])
    pixel_ratio = relevant_pixels / len(hsv)  # Verhältnis der relevanten Pixel zur Gesamtzahl

    return h_data, avg_saturation, avg_value, pixel_ratio

# 🔹 Farbenerkennung
def find_color(data, avg_saturation, avg_value, pixel_ratio):
    """Ermittelt die Farbe basierend auf HSV-Werten, mit zusätzlicher Mindest-Sättigung für Rot."""
    MIN_SATURATION = 50  # Mindest-Sättigung für alle Farben
    MIN_VALUE = 50       # Mindest-Helligkeit für alle Farben
    MIN_PIXEL_RATIO = 0.05  # Mindestens 5% der Pixel müssen zur Farbe passen
    MIN_SATURATION_RED = 100  # 🔴 Höhere Mindest-Sättigung für Rot (Vermeidung von Rauscherkennung)

    if avg_saturation < MIN_SATURATION or avg_value < MIN_VALUE:
        return None  # Kein gesättigter farbiger Würfel erkannt

    if pixel_ratio < MIN_PIXEL_RATIO:
        return None  # Zu wenige Pixel der gewünschten Farbe → keine Farbe erkannt

    for color_key, color_data in data_color.items():
        if color_key == "red":
            # Rot hat zwei Farbton-Bereiche (0-10 und 170-180), aber benötigt höhere Sättigung
            if (color_data['min'] <= data['mum_val'] <= color_data['max'] or
               ('alt_min' in color_data and color_data['alt_min'] <= data['mum_val'] <= color_data['alt_max'])):
                if avg_saturation >= MIN_SATURATION_RED:  # 🚀 Neu: Rot braucht höhere Sättigung!
                    return color_key
                else:
                    return None  # Falls Sättigung zu gering ist, kein Rot erkennen

        else:
            if color_data['min'] <= data['mum_val'] <= color_data['max']:
                return color_key

    return None

# 🔹 Robotersteuerung basierend auf Farbe
def move_robot(color):
    print(f"🎨 {color.upper()} erkannt – Roboter wird gesteuert")
    insert_command("FOERDERBAND STOP")
    time.sleep(2)

    last = get_last_color_command()
    if last == color.upper():
        print(f"✅ Farbe validiert: {color.upper()}")
    else:
        if last and last.upper() in ["ROT", "GELB", "GRUEN", "BLAU"]:
            print(f"❌ Falsche Farbe erkannt: {last} → überschrieben mit {color.upper()}")
        else:
            print(f"🆕 Neue Farbe erkannt: {color.upper()}")
        insert_command(color.upper())

    dexarm2.move_to(-22, 342, 58, 125)
    #dexarm2.air_picker_pick()
    dexarm2.move_to(-22, 342, -5, 125)
    #time.sleep(1)
    #dexarm2.air_picker_place()
    dexarm2.air_picker_pick()
    dexarm2.move_to(-22, 342, 58, 125)

    # Zielposition basierend auf Farbe
    if color == "red":
        dexarm2.move_to(1.5, 243, 26, -180)
    elif color == "green":
        dexarm2.move_to(1.5, 243, 26, 0)
    elif color == "blue":
        dexarm2.move_to(193, 142, 31.5, -190)
    elif color == "yellow":
        dexarm2.move_to(1.5, 243, 26, -90)

    #dexarm2.air_picker_pick()
    #time.sleep(1)
    dexarm2.air_picker_stop()
    insert_command("DROP")
    dexarm2.move_to(0, 300, 0, 0)

    #Palette auf LEGO-Car legen
    dexarm2.move_to(-22, 344, 58, 125)
    #dexarm2.air_picker_pick()
    dexarm2.move_to(-22, 344, -35, 125)
    #dexarm2.air_picker_place()
    #time.sleep(1)
    dexarm2.air_picker_pick()
    dexarm2.move_to(-22, 344, 120, 125)
    dexarm2.move_to(-121, 215, 120, 188)
    dexarm2.move_to(-121, 215, -5, 188)
    dexarm2.move_to(-125, 215, -5, 188)
    dexarm2.move_to(-117, 215, -5, 188)
    dexarm2.move_to(-121, 215, -5, 188)
    #dexarm2.air_picker_pick()
    time.sleep(1)
    dexarm2.air_picker_stop()
    insert_command("PALETTE LEGO")
    dexarm2.move_to(-121, 215, 120, 188)
    dexarm2.move_to(-121, 215, 120, 125)
    dexarm2.move_to(0, 300, 0, 0)
    insert_command("Prozess Ende")

# 🔹 Haupt-Farberkennungsprozess
def recogn_main():
    global status
    while status:
        img = video.get_img(0)

        # Umwandlung des Bildes in den HSV-Farbraum
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        data, avg_saturation, avg_value, pixel_ratio = recogn_area_hsv(hsv)

        # Bestimmung der erkannten Farbe
        tar_key = find_color(data, avg_saturation, avg_value, pixel_ratio)

        # 🔹 Haupt-Farberkennungsprozess
def recogn_main():
    global status
    last_color = None  # Speichert die letzte erkannte Farbe (None für keine Farbe)

    while status:
        img = video.get_img(0)

        # Umwandlung des Bildes in den HSV-Farbraum
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        data, avg_saturation, avg_value, pixel_ratio = recogn_area_hsv(hsv)

        # Bestimmung der erkannten Farbe
        tar_key = find_color(data, avg_saturation, avg_value, pixel_ratio)

        # Wenn sich der Zustand geändert hat, erst dann eine neue Ausgabe machen
        if tar_key != last_color:
            last_color = tar_key  # Speichere die neue Farbe (oder None)
            if tar_key:
                print(f"🎨 Farbe erkannt: {tar_key}")
                move_robot(tar_key)
            else:
                print("⚪ Keine Farbe erkannt")  # Nur einmal ausgeben, wenn sich der Zustand ändert

        cv2.imshow("Farbenerkennung", hsv)
        cv2.waitKey(30)

        time.sleep(0.1)

# 🔹 Hauptprogramm starten
if __name__ == "__main__":
    ensure_table_exists()

    video.open(0, 640, 480)

    threading.Thread(target=fetch_commands_loop, daemon=True).start()

    recogn_thread = threading.Thread(target=recogn_main)
    recogn_thread.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("⚠️ Beende Programm...")
        status = False
        sys.exit()

    finally:
    # Stoppt das Förderband, wenn das Programm beendet wird (unabhängig von Fehlern oder Abbrüchen)
        dexarm2.air_picker_stop()
        dexarm2.move_to(0, 300, 0, 0)
