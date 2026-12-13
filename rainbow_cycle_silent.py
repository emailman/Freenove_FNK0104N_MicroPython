"""
Silent rainbow cycle for the Freenove FNK0104N's 3.5" display
(ST77922, 320x480, QSPI): a simplified rainbow_cycle.py without the tone.
The whole screen shows one solid rainbow color (red, orange, yellow, green,
blue, indigo, violet) for SECONDS_PER_STEP, then jumps to the next.
After violet, it starts again at red.

The screen is painted directly, as 12 full-width 320x40 bands
in native RGB565, refilled before every send
(tx_color() byte-swaps the buffer in place).
Each color change sends all 12 bands in one timer tick.

Runs from an LVGL timer, so the REPL stays free.
Call stop() from the REPL to stop the colors.
Requires the custom lvgl_micropython firmware --
see hello_world_display.py / README.md.
"""

import gc
import time

import micropython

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
# LVGL actually runs it ~30 times a second (the TaskHandler rate)
TICK_MS = 10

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
STEPS = len(RAINBOW)
_STEP_MS = int(SECONDS_PER_STEP * 1000)

qspi_bus = SPI.Bus(host=2, sck=12, quad_pins=(11, 13, 14, 9))
data_bus = lcd_bus.SPIBus(spi_bus=qspi_bus, dc=-1, cs=10,
                          freq=80_000_000, spi_mode=0, quad=True)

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
    # matches Freenove's documented LV_COLOR_16_SWAP=1
    rgb565_byte_swap=True,
)
display.init()
display.set_power(True)
display.set_backlight(100)

# Our own band buffer, separate from LVGL's frame buffer.
_band = data_bus.allocate_framebuffer(
    DISPLAY_WIDTH * BUFFER_ROWS * 2,
    lcd_bus.MEMORY_SPIRAM | lcd_bus.MEMORY_DMA
)

_start = time.ticks_ms()
_shown_step = -1


def _rgb565(c):
    """0xRRGGBB as native RGB565 (no byte swap -- the bus does that)."""
    return ((c >> 8) & 0xF800) | ((c >> 5) & 0x07E0) | ((c >> 3) & 0x001F)


_COLORS = [_rgb565(c) for c in RAINBOW]


@micropython.viper
def _fill(buf, n: int, color: int):
    """Sets the first n (even) 16-bit pixels of buf to color,
    two pixels per 32-bit write."""
    p = ptr32(buf)
    pair = color | (color << 16)
    i = 0
    n2 = n >> 1
    while i < n2:
        p[i] = pair
        i += 1


def _paint(color):
    """
    Paints the whole screen one color, band by band, synchronously.
    Safe to do from an LVGL timer:
    LVGL has waited for its own last flush before timers run.
    """

    # synchronous tx_color, no LVGL flush_ready callback
    data_bus.register_callback(None)
    try:
        for y in range(0, DISPLAY_HEIGHT, BUFFER_ROWS):
            # refill: tx_color() swaps it
            _fill(_band, DISPLAY_WIDTH * BUFFER_ROWS, color)
            y2 = y + BUFFER_ROWS - 1
            cmd = (
                display._set_memory_location(0, y,  # NOQA
                                               DISPLAY_WIDTH - 1,
                                             y2))
            data_bus.tx_color(cmd, _band, 0, y, DISPLAY_WIDTH - 1,
                              y2, display._rotation, True)  # NOQA
    finally:
        data_bus.register_callback(display._flush_ready_cb) # NOQA


def _tick(_timer):
    global _shown_step
    s = time.ticks_diff(time.ticks_ms(), _start) // _STEP_MS % STEPS
    if s != _shown_step:
        _paint(_COLORS[s])
        _shown_step = s


def stop():
    """Stops the color changes (set screen to black).
    Run this function from the REPL."""
    lv.screen_active().set_style_bg_color(lv.color_hex(RAINBOW[0]), 0)
    _timer.delete()


# Give LVGL's own screen nothing to draw over us:
# it renders the default screen once at start-up,
# and our first tick repaints it right after.
lv.screen_active().set_style_bg_color(lv.color_hex(RAINBOW[0]), 0)

_timer = lv.timer_create(_tick, TICK_MS, None)
task_handler = TaskHandler()

print("Rainbow cycle (silent) running.")
