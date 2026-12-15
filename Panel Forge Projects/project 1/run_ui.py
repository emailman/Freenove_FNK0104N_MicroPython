"""
Launcher for the PanelForge-exported UI (ui.py / ui.json / uicreator_*.py) on the
Freenove FNK0104N: sets up the ST77922 display and touch the same way
hello_world_display.py does, then builds the exported UI with ui.create(). Clicking Sign in hides the keyboard
and clears the Email address and Password fields.

Kept separate from the exporter's main.py so re-exporting doesn't overwrite it and so
it doesn't run at every boot. Run with:  mpremote connect COM12 run run_ui.py
"""

import gc

import lvgl as lv
import lcd_bus
from machine import SPI

import st77922
from task_handler import TaskHandler

DISPLAY_WIDTH = 320
DISPLAY_HEIGHT = 480
BUFFER_ROWS = 40  # partial buffer; a full-screen one overflows the DMA pool

qspi_bus = SPI.Bus(host=2, sck=12, quad_pins=(11, 13, 14, 9))
data_bus = lcd_bus.SPIBus(spi_bus=qspi_bus, dc=-1, cs=10, freq=80_000_000, spi_mode=0, quad=True)

gc.collect()
frame_buffer = data_bus.allocate_framebuffer(
    DISPLAY_WIDTH * BUFFER_ROWS * 2, lcd_bus.MEMORY_SPIRAM | lcd_bus.MEMORY_DMA
)

display = st77922.ST77922(
    data_bus=data_bus,
    display_width=DISPLAY_WIDTH,
    display_height=DISPLAY_HEIGHT,
    frame_buffer1=frame_buffer,
    backlight_pin=41,
    backlight_on_state=st77922.STATE_HIGH,
    color_space=lv.COLOR_FORMAT.RGB565,
    rgb565_byte_swap=True,
)
display.init()
display.set_power(True)
display.set_backlight(100)

# Loose-file imports (touch driver, the large exported UI runtime) only after the
# display's esp_lcd bus is up, so their compile-time RAM use can't starve its allocation.
gc.collect()
import i2c
import st77922_touch

touch_i2c_bus = i2c.I2C.Bus(host=0, scl=39, sda=38, freq=100_000)
touch_device = i2c.I2C.Device(
    bus=touch_i2c_bus, dev_id=st77922_touch.I2C_ADDR, reg_bits=st77922_touch.BITS
)
touch = st77922_touch.ST77922Touch(device=touch_device, reset_pin=48, int_pin=47)

# The exported UI loads its own screen, designed on a 320x240 canvas. Paint the bottom
# layer (drawn under every screen, across the whole display) black so the rest of the
# 320x480 panel is cleared instead of showing leftover GRAM from earlier scripts.
bottom_layer = lv.layer_bottom()
bottom_layer.set_style_bg_color(lv.color_hex(0x000000), 0)
bottom_layer.set_style_bg_opa(lv.OPA.COVER, 0)

gc.collect()
import ui

app = ui.create()  # keep the reference: the UI owns its screens, timers and assets


# --- Sign in button: hide the keyboard and clear both text fields ------------------
# Widgets are looked up by the names given to them in PanelForge, not by widget ID:
# IDs get renumbered when the design is edited and re-exported.
def _find_widgets(path, wanted):
    """Map (kind, name) pairs from `wanted` to (screen index, widget ID) from ui.json."""
    import json

    with open(path) as f:
        document = json.load(f)
    found = {}

    def walk(node, screen):
        if isinstance(node, dict):
            base = node.get("base")
            if isinstance(base, dict):
                for kind in ("keyboard", "textarea", "button"):
                    key = (kind, base.get("name"))
                    if isinstance(node.get(kind), dict) and key in wanted:
                        found[key] = (screen, node.get("oid"))
            for value in node.values():
                walk(value, screen)
        elif isinstance(node, list):
            for value in node:
                walk(value, screen)

    for index, screen in enumerate(document["screens"]):
        walk(screen, index)
    missing = [name for _kind, name in wanted if (_kind, name) not in found]
    if missing:
        raise ValueError("Widgets not found in ui.json: " + ", ".join(missing))
    return found


KEYBOARD = ("keyboard", "Keyboard")
EMAIL = ("textarea", "Email address")
PASSWORD = ("textarea", "Password")
SIGN_IN = ("button", "Sign in")

_ids = _find_widgets("ui.json", (KEYBOARD, EMAIL, PASSWORD, SIGN_IN))
keyboard = app.get_object(*_ids[KEYBOARD])
email_field = app.get_object(*_ids[EMAIL])
password_field = app.get_object(*_ids[PASSWORD])
sign_in_button = app.get_object(*_ids[SIGN_IN])
del _ids
gc.collect()


def _on_sign_in(_event):
    keyboard.set_textarea(None)
    keyboard.add_flag(lv.obj.FLAG.HIDDEN)
    email_field.set_text("")
    password_field.set_text("")


sign_in_button.add_event_cb(_on_sign_in, lv.EVENT.CLICKED, None)

task_handler = TaskHandler()

gc.collect()
print("PanelForge UI running, free heap:", gc.mem_free())
