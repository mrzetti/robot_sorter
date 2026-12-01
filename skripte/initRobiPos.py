import sys
import time
from pydexarm import Dexarm

dexarm = Dexarm(port="COM3")
dexarm.conveyor_belt_stop()

dexarm.move_to(0, 315, 80, 0)

sys.exit()