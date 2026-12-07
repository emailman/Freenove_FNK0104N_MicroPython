# This file is executed on every boot (including wake-boot from deepsleep)
#import esp
#esp.osdebug(None)
#import webrepl
#webrepl.start()

# Turn the display's backlight off at every boot. The panel keeps its last picture across a
# reset (its GRAM isn't cleared), so without this a stopped script's last screen stays lit and
# looks like it's still running. Display scripts turn the backlight back on themselves
# (backlight_pin=41, active-high).
from machine import Pin
Pin(41, Pin.OUT, value=0)
del Pin
