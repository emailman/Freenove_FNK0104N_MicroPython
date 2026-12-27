# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

MicroPython scripts for the Freenove FNK0104N (ESP32-S3 board, onboard 3.5" 320x480 QSPI
display with integrated I2C touch). Not a conventional software project — no package
manager, build system, linter, or test suite. "Development" means editing a `.py` file here
and running it on physical hardware over a REPL connection (WebREPL or serial/`mpremote`);
there is no way to run or test any of this without the board attached. See `README.md` for
the file-by-file overview, pin reference, and known limitations — this file focuses on the
architecture behind the display/touch drivers, which spans multiple files and isn't obvious
from any one of them.

## Why a custom firmware, and what that constrains

Stock MicroPython has no `lvgl`/`lcd_bus`/`i2c` modules. Display- and touch-related code here
runs on a custom-built `lvgl_micropython` firmware (build command in `README.md`), built from
a separate clone of that project — not part of this repo. Two things follow from that:

- **`st77922.py`, `_st77922_init.py`, and `st77922_touch.py` are loose files on the board's
  filesystem, not frozen into the firmware binary.** MicroPython loads the filesystem copy
  over any frozen module of the same name, so editing these and re-pushing them is enough for
  iteration — no firmware rebuild needed unless something genuinely baked into firmware
  itself needs to change (board config, or a *frozen* framework module).
- **Loose files are compiled at import time, which costs real RAM** — unlike frozen modules
  (`pointer_framework`, `_indev_base`, `i2c`, `touch_cal_data`, etc., which the firmware
  build's `generate_manifest` always freezes, regardless of build flags). `hello_world_display.py`
  deliberately imports `i2c`/`st77922_touch` *after* the display's `esp_lcd` bus is already
  initialized, not at the top of the file — importing them earlier adds enough transient
  memory pressure to starve `esp_lcd_new_panel_io_spi`'s allocation from the ESP32-S3's small
  internal (non-PSRAM) DMA-capable memory pool, which fails with `ESP_ERR_NO_MEM`. Keep this
  ordering (loose-file imports after display init) when adding new hardware-facing code.

This project also adds its own C module to that build: `mp3` (Helix MP3 decoder, used by
`mp3player.py`). Its source is in `firmware_mods/`, not in the WSL clone's git history, so
re-apply it (steps in `firmware_mods/README.md`) after re-cloning or resetting the clone.
MP3 playback details are in the `fnk0104n-audio` skill.

To put MicroPythonOS back on the board (flash, reinstall `mpos_apps/`, restore prefs), follow
the `fnk0104n-mpos-reflash` skill. To put this project's lvgl_micropython image back (flash,
push the drivers and the MP3 player), follow the `fnk0104n-lvgl-reflash` skill. To put the XiaoZhi
AI voice assistant on it, follow the `fnk0104n-xiaozhi-reflash` skill. While XiaoZhi runs, the
board is on COM11 just as in download mode, so seeing COM11 doesn't prove it is ready to flash.

## Display driver architecture (`st77922.py`)

Structurally a copy of `lvgl_micropython`'s own `st77916.py` driver (same chip family, same
QSPI wire protocol — 1-wire opcode `0x02` for command/param writes, 4-wire opcode `0x32` for
pixel data). The only genuinely panel-specific piece is the init command table in
`_st77922_init.py`, picked up automatically by
`display_driver_framework.DisplayDriver.init()` via the `f'_{class_name.lower()}_init'`
naming convention — so `_st77922_init.py` and the `ST77922` class name are coupled by that
naming convention, not an explicit import.

Two behaviors are overridden from the generic `display_driver_framework` base class, both
required for correctness on real hardware (not stylistic choices):

- `_set_memory_location`/`_dummy_set_memory_location` are overridden because the generic
  base class sends raw, unmodified CASET/RASET/RAMWR bytes that bypass this panel's quad-SPI
  opcode wrapper — silently corrupting every window-set/pixel push if left as-is.
- The demo passes a **partial** framebuffer (`BUFFER_ROWS = 40` rows, not the full 480) via
  `frame_buffer1=`, matching Freenove's own chunk size. A full 320x480 buffer overflows the
  same internal DMA-transaction resource pool mentioned above. This also switches LVGL to
  `DISPLAY_RENDER_MODE.PARTIAL`, which is why `_set_memory_location` needs to be called fresh
  on every chunk flush rather than once.

Hardware MADCTL rotation doesn't behave correctly on this panel (Freenove's own C++ code works
around this with a manual software pixel-shuffle in `Fill_Colors()` for landscape, rotations
1/3). `ST77922Landscape` (used by `ntp_clock.py`) is this project's own from-scratch port of
that same idea — see "Landscape support" below and the `fnk0104n-landscape` skill.

## Landscape support (`ST77922Landscape`)

`ST77922Landscape` presents LVGL a logical 480x320 canvas and remaps every flush by hand onto the
physical portrait panel. **Never send a narrow-CASET/full-RASET window to this panel** (it
renders green noise; see the column-alignment rule below). The full history of the three
stacked landscape fixes (viper rotation, the full-panel staging buffer, ghosting, in-place byte
swap) is in the `fnk0104n-landscape` skill: load it before touching `ST77922Landscape` or any
landscape script.

### Write windows must be 8-pixel column aligned (`ST77922._round_area_cb`)

Found with `sound_meter.py`, whose `lv.chart` in CIRCULAR mode only invalidates a thin vertical
strip per point: the chart area filled with snow in plain portrait mode. A raw-window test on
hardware (no LVGL; black windows sent onto a white screen) showed which windows render
correctly:

| Window columns | Width | Result |
|---|---|---|
| 0..319, 0..159, 160..319, 64..127, 0..7 | multiple of 8 | clean |
| various x | 2, 6 or 38 | green, sometimes noisy |
| 0..318 | 319 | green |

Height made no difference: a single 6x40 window failed too. Before this, portrait scripts mostly
got away with it because their redraws were full-width or happened to be aligned.
`ST77922.__init__` now registers an `lv.EVENT.INVALIDATE_AREA` handler that rounds every
invalidated area out to 8-pixel column boundaries (`x1 &= ~7`, `x2 |= 7`) before LVGL renders
it. This fixes every script that uses the driver, and it costs almost nothing. Keep it.

## Touch driver architecture (`st77922_touch.py`)

Touch is a **separate I2C peripheral** from the QSPI display bus (own pins, own address —
see `README.md`), not exposed through the display's QSPI commands, despite being physically
integrated into the same panel. Built on `lvgl_micropython`'s `pointer_framework.PointerDriver`
base class (the same framework its bundled touch drivers like `cst816s.py` use) — that base
class handles all LVGL indev registration/click-detection/calibration; this driver only needs
to implement `_get_coords()` returning `(state, x, y)` or `None`.

The one non-obvious hardware quirk, worth knowing before touching this file again: **this
chip will not clear its "With Coord." status bit (register `0x0010`, and the physical INT
pin with it) until the host reads through to the last register of the last supported
coordinate slot** — i.e. the *entire* `7 * max_points`-byte point-data block from
`TOUCH_POINT0`, even though this driver only uses point 0. Reading fewer bytes (e.g. just the
one point actually used) leaves the chip reporting "touched" forever, even long after the
finger lifts. This was first found by directly polling raw registers and the INT pin on
hardware, and is now also confirmed against Sitronix's own protocol spec
(`Datasheet/ST77922_TDDI_Interface_Protocol_V01.00.pdf`, pulled from Freenove's GitHub repo,
kept locally but **not committed to this repo** — it's marked confidential, so `.gitignore`
excludes the `Datasheet/` folder — see its Reporting Table section) — `st77922_touch.py`'s
module docstring cites the exact wording. `_get_coords()` always reads the full block for
this reason.

That same datasheet documents one more register bit this driver now acts on: `0x0010` bit 7
is `RstChip` ("notifies host that the touch controller should be reset") — `_get_coords()`
calls `hw_reset()` when it sees this set, which the original Freenove C++ source doesn't
handle either.

## Combining audio with the display/touch stack, and drawing to the panel directly

Render-cost measurements (which widgets let audio keep up alongside LVGL, why LVGL is too slow
for animation across many small areas) and the rules for writing to the panel yourself (8 px
column alignment, native RGB565, the in-place byte swap, slicing `tx_color()` buffers, spreading
big writes across ticks) are in the `fnk0104n-render-cost` skill: load it before writing an
animated, direct-draw, or combined audio+UI script. Audio-only gotchas are in the
`fnk0104n-audio` skill.

## Audio under MicroPythonOS (MPOS)

MPOS's own players (`AudioManager.player()`, `WAVStream`/`MP3Stream`) are wrong for this board
in two ways, both found with `mpos_apps/edu.ericm.mp3player` (2026-12-10):

- **They lose the right channel.** The ES8311 plays only the left I2S slot, and MPOS sends
  stereo as is. Play stereo through that app's `downmix.py`, which opens mono I2S and averages
  L+R.
- **Their volume has only 6 dB steps.** It is a right shift (`_VOLUME_TO_SHIFT`), so 50-99 all
  sound the same, and it can't raise a quiet file. The codec is held at 0 dB, so all volume is
  software. `downmix.py` runs the stream at volume 100 and applies its own gain instead
  (0.4 dB per step, plus a per-track boost from loudness tags for quiet albums).

Details, measurements and the tag formats are in the `fnk0104n-audio` skill.

## HTTPS on the board

MicroPython's `requests` sends HTTP/1.0, which some APIs refuse, and one TLS request blocks for
seconds. The workarounds (`flight_tracker.py`'s own `http_get()`, running requests on a
`_thread`) are in the `fnk0104n-https` skill: load it before writing code that calls a web API.
The MPOS Flights app (`mpos_apps/edu.ericm.flights`) uses the same `http_get()` and thread, with
MPOS's own WiFi; the MPOS-specific points are in that skill too.

Both time the next poll from when the last result *arrived*, not from when the fetch started
(a fetch can take 8-11 s, which would otherwise start the next one at once). Their status line
counts down to that poll ("next update in Ns", rounded up) from the same timestamp
(`_last_fetch` / `self.last_fetch`), so it reaches 0 just as "Updating..." appears. Keep the
countdown and the scheduler on the same timestamp if either changes.

## Don't keep printing after `mpremote run` exits

Once `mpremote run` (or `exec`) returns, nothing reads the board's USB serial output, but
timers and threads started by the script keep running. A script that keeps calling `print()`
(e.g. a log line every update) eventually fills the serial output buffer, and the next
`print()` blocks forever. The whole app freezes and mpremote can't get back in
(`could not enter raw repl`) until a physical RESET. Seen with `flight_tracker.py`
(2026-11-12): it froze when started detached, but ran fine for minutes while a logger was
attached, and ran indefinitely once its per-update prints were gated behind `DEBUG = False`.
Printing at startup is fine. Repeated output belongs behind a debug flag, or on screen.

## LVGL Python binding quirks

This binding (generated for this specific firmware build) doesn't always put enums where
other LVGL binding docs/examples suggest. Confirmed by direct inspection of the generated
binding source (`lv_mp.c`) rather than assumption:

- Most enums are top-level `lv` attributes: `lv.EVENT.CLICKED`, `lv.STATE.*`,
  `lv.INDEV_TYPE.*`, `lv.DISPLAY_ROTATION.*`.
- Object flags are the exception — nested under the `obj` class itself, not the module:
  `lv.obj.FLAG.CLICKABLE`, not `lv.OBJ_FLAG.CLICKABLE`.

If a new `lv.SOMETHING` attribute error comes up, don't guess — grep the WSL
`lvgl_micropython` clone's generated
`lib/micropython/ports/esp32/build-ESP32_GENERIC_S3-SPIRAM_OCT/lv_mp.c` for the exact QSTR
registration to find where it actually lives.

**Rotated markers without `lv.line`.** `lv.line` crashed the board on the old
`lvgl_micropython` build (found with `flight_tracker.py`). The MPOS Flights app draws each
plane as an arrowhead that points along its track instead: one small ARGB8888 image per color,
built in Python as a `bytearray` (bytes in B, G, R, A order) and wrapped in
`lv.image_dsc_t({"header": {"magic": lv.IMAGE_HEADER_MAGIC, "w", "h", "stride": w * 4, "cf":
lv.COLOR_FORMAT.ARGB8888}, "data_size", "data"})`. Each `lv.image` gets `set_pivot(w // 2,
h // 2)` and `set_rotation(degrees * 10)`, which is clockwise, so a north-up image takes the
compass track directly. Keep the `bytearray` referenced (the descriptor doesn't own it). Confirmed
on screen under MPOS, 2026-12-11; not tried on the old build.

## Text sizing and fonts

The old `lvgl_micropython` build has only `font_montserrat_12/14/16`; a larger or monospace font
there means a firmware rebuild. The MicroPythonOS image has Montserrat 8–28 and the monospace
`font_unscii_8/16`. Enlarging labels with a centered `transform_scale`, the fixed-width character grid for
changing digits, and the stale-fragment invalidation gotcha are in the `fnk0104n-lvgl-text`
skill: load it before sizing text or displaying changing numbers.

## Hardware-state gotcha (not a code bug)

If a script run raises an exception or is interrupted before finishing, **hard-reset the
board (physical RESET button / power-cycle) before the next run**, not just after editing
code. The display's QSPI bus and `esp_lcd` panel-IO handle are native ESP-IDF resources that
a soft-reset/re-run (or a REPL Ctrl-D) does not reliably free. An aborted run can leave enough
of the small internal DMA-capable memory pool allocated that the *next* run's display init
fails with `ESP_ERR_NO_MEM` (`ValueError: 257`) even though the code itself is correct — this
has been mistaken for a real regression more than once during this project's development.

**`mpremote connect COM12 ...` only performs this same soft reset**, confirmed directly
(a variable set in one `mpremote` invocation is gone in the next) — it does not perform a real
hardware reset either, so it doesn't reliably free these native resources any better than a
plain re-run would. When driving the board via `mpremote` for iterative testing, do an
explicit `mpremote connect COM12 reset` (this one does force a real hardware reset) plus a few
seconds' settle delay before any script that constructs `SPI.Bus`/`SPIBus`/a display driver
from scratch — otherwise expect confusing failures (e.g. `SPI.Bus()` construction raising a
plain `TypeError` instead of anything display-related) from the previous run's still-held
resources, not a real regression in the new code.

The display panel's own GRAM is separate physical memory that persists across *any* ESP32
reset, so leftover content from a previous script can easily be mistaken for a new test's own
output unless the new script fills the entire screen itself.
