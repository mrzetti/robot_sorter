import sys
import time
from pydexarm import Dexarm

dexarm = Dexarm(port="COM3")

def palette():
        if dexarm is None:
            print("DexArm nicht verfügbar für Palette.")
            return
        try:
            dexarm.move_to(-192, 250, 66, 0)
            dexarm.move_to(-192, 250, 30, 0)
            dexarm.air_picker_pick()
            dexarm.move_to(-192, 250, 95, 0)
            dexarm.move_to(-228.5, 104.75, 49.75, 0)
            #insert_command("PALETTE FOERDERBAND")
            dexarm.air_picker_stop()
            dexarm.move_to(-40, 343, 115, 0)
        except Exception as e:
            print(f"Fehler beim Palette-Nachlegen: {e}")

palette()
sys.exit()