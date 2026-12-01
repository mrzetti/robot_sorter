import sys
import cv2
import datetime
from pydexarm import Dexarm
import os

camdev_path = r"C:\Users\robosim\knime-workspace\RoboSim\skripte"

# Dexarm
dexarm2 = Dexarm(port="COM3")
#dexarm2.go_home()
#dexarm2.conveyor_belt_stop()
#dexarm2.move_to(-185, 290, 70, 0)
#dexarm2.air_picker_stop()
#dexarm2.move_to(0, 300, 0, 0)

#dexarm2.move_to(-310, 140, 0, 155)
#dexarm2.move_to(-310, 140, -45, 155)
#dexarm2.air_picker_pick()
#dexarm2.move_to(-310, 140, 50, 155)
#dexarm2.move_to(-310, 30, 90, 155)
#dexarm2.move_to(-310, 30, 90, 195)
#dexarm2.move_to(-390, 10, 0, 195)
#time.sleep(1)
#dexarm2.air_picker_stop()
#dexarm2.move_to(-390, 30, 90, 195)
dexarm2.move_to(0, 315, 80, 0)