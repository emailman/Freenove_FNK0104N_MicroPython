"""
Silent rainbow cycle for the Freenove FNK0104N's 3.5" display
(ST77922, 320x480, QSPI), drawn by LVGL:
the plain-LVGL counterpart of rainbow_cycle_silent.py,
which paints the screen directly.
The whole screen shows one solid rainbow color
(red, orange, yellow, green, blue, indigo, violet)
for SECONDS_PER_STEP, then jumps to the next.
After violet, it starts again at red.

Each step just sets the active screen's background color;
LVGL redraws the whole screen (~150 ms of software rendering,
vs ~39 ms for the direct draw -- fine at one change every 2 s).

Runs from an LVGL timer, so the REPL stays free.
Call stop() from the REPL to stop the colors.
Requires the custom lvgl_micropython firmware --
see hello_world_display.py / README.md.
"""

import gc

import lvgl as lv
import lcd_bus
from machine import SPI

import st77922
from task_handler import TaskHandler

DISPLAY_WIDTH = 320
DISPLAY_HEIGHT = 480
# matches Freenove's own st77922_lcd_init buffer chunk size
BUFFER_ROWS = 40

SECONDS_PER_STEP = 2.0  # how long each color lasts

RAINBOW = (
    0x000000,  # black
    0xFF0000,  # red
    0xFF7F00,  # orange
    0xFFFF00,  # yellow
    0x00FF00,  # green
    0x0000FF,  # blue
    0x4B0082,  # indigo
    0x8F00FF,  # violet
)

qspi_bus = SPI.Bus(host=2, sck=12, quad_pins=(11, 13, 14, 9))
data_bus = lcd_bus.SPIBus(spi_bus=qspi_bus, dc=-1, cs=10, freq=80_000_000,
                          spi_mode=0, quad=True)

gc.collect()
frame_buffer = data_bus.allocate_framebuffer(
    DISPLAY_WIDTH * BUFFER_ROWS * 2,
    lcd_bus.MEMORY_SPIRAM | lcd_bus.MEMORY_DMA
)

display = st77922.ST77922(
    data_bus=data_bus,
    display_width=DISPLAY_WIDTH,
    display_height=DISPLAY_HEIGHT,
    frame_buffer1=frame_buffer,
    backlight_pin=41,
    backlight_on_state=st77922.STATE_HIGH,
    color_space=lv.COLOR_FORMAT.RGB565,
# matches Freenove's documented LV_COLOR_16_SWAP=1 for this panel
    rgb565_byte_swap=True,
)
display.init()
display.set_power(True)
display.set_backlight(100)

_screen = lv.screen_active()
_colors = [lv.color_hex(c) for c in RAINBOW]
_step = 0


def _show(step: int):
    _screen.set_style_bg_color(_colors[step], 0)
    _screen.set_style_bg_opa(lv.OPA.COVER, 0)


def _tick(_timer):
    global _step
    _step = (_step + 1) % len(_colors)
    _show(_step)


def stop():
    """Stops the color changes and set color to black,
        run this function from the REPL """
    _show(0)
    _timer.delete()


_show(0)
_timer = lv.timer_create(_tick, int(SECONDS_PER_STEP * 1000), None)
task_handler = TaskHandler()

print("Rainbow cycle (LVGL) running.")
