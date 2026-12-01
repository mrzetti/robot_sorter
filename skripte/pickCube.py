import sys
import time
import numpy as np
from pydexarm import Dexarm
import psycopg2
from datetime import datetime
from db_config import DB_PASSWORD

# Dexarm Initialisierung
dexarm = Dexarm(port="COM3")

def palette():
        if dexarm is None:
            print("DexArm nicht verfügbar für Palette.")
            return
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
            print(f"Fehler beim Palette-Nachlegen: {e}")


            
def get_field_coordinates(feld):
    # Eckpunkte des Gitters
    top_left     = np.array([80, 190])
    top_right    = np.array([-75, 190])
    bottom_left  = np.array([80, 305])
    bottom_right = np.array([-75, 305])

    rows = 3
    cols = 4

    # Feldnummer aus "Feld_X" extrahieren
    field_number = int(feld.strip().replace("Feld_", ""))
    # Rotierte Nummerierung (damit 1..12 korrekt ins Grid fallen)
    #rotated_field_number = 13 - field_number  

    r, c = divmod(field_number - 1, cols)

    # Interpolation Zeile
    left_interp  = top_left + (bottom_left - top_left) * ((r + 0.5) / rows)
    right_interp = top_right + (bottom_right - top_right) * ((r + 0.5) / rows)

    # Zellmitte interpolieren
    cell_center  = left_interp + (right_interp - left_interp) * ((c + 0.5) / cols)

    return cell_center
def connectsql():
    try:
            return psycopg2.connect(
                host="localhost",
                port=5431,
                user="postgres",
                password=DB_PASSWORD,
                database="robosim"
            )
    except Exception as e:
        print(f"❌ Lokale DB-Verbindung fehlgeschlagen: {e}")
        return None
    
def insert_command(command):
    conn = connectsql()
    if not conn:
        return
    try:
        with conn, conn.cursor() as cur:
            sql = 'INSERT INTO commands (command, completed, "time") VALUES (%s, %s, NOW())'
            cur.execute(sql, (command, False))
        print("✅ SQL-Befehl eingefügt")
    except Exception as e:
        print(f"❌ Fehler beim INSERT: {e}")
    finally:
        conn.close()

def main():
    # Argument einlesen
    palette()
    if len(sys.argv) < 2:
        print("Bitte Feld-Argument angeben, z.B.: python script.py Feld_3")
        sys.exit(1)

    feld = sys.argv[1]
    x, y = get_field_coordinates(feld)

    # Z-Werte & Drop-Positionen
    z_pick = -40
    z_safe = 80
    z_place = 70
    drop_x = -195
    drop_y = 120

    # Bewegungsabfolge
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

    sys.exit(0)

if __name__ == "__main__":
    main()


