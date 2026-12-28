# Freenove FNK0104N Programs

MicroPython scripts for the [Freenove FNK0104N](https://store.freenove.com/products/fnk0104)
— an ESP32-S3 board with an onboard 3.5" 320x480 QSPI display (ST77922) that has an
integrated I2C capacitive touch controller.

Freenove only publishes an Arduino/C++ tutorial for this board's display and touch. Everything
display- or touch-related in this repo is a from-scratch MicroPython port of their C++
source (see `st77922.py` and `st77922_touch.py` for exactly which Freenove files each one is
ported from), running on the community
[lvgl_micropython](https://github.com/lvgl-micropython/lvgl_micropython) project instead of
stock MicroPython.

![hello_world_display.py running on the board](screenshot.jpg)

## Hardware

- Board: ESP32-S3-WROOM N8R8 (8MB flash, Octal PSRAM)
- Display: ST77922, 320x480, QSPI, portrait native orientation
- Touch: integrated capacitive controller on the display panel, but wired as its own,
  separate I2C peripheral (not exposed through the display's QSPI commands)
- Onboard extras: WS2812 (NeoPixel) RGB LED on GPIO 40. There is no plain onboard LED:
  GPIO 45 only goes to the "Extended IO" header (P3), so `led_blink.py` needs an external LED
  (see **External LED on GPIO 45** below)
- SD card (microSD, SDMMC 4-bit) and an ES8311 audio codec + speaker amp, for `music_player.py`

### Pin reference

| Function | Pins |
|---|---|
| Display (QSPI, SPI2_HOST @ 80MHz, mode 0) | `CS=10 BL=41(GPIO) SCLK=12 D0=11 D1=13 D2=14 D3=9` |
| Touch (I2C, addr `0x55`, 16-bit register addresses) | `SCL=39 SDA=38 RST=48 INT=47` |
| SD card (SDMMC, 4-bit)* | `CLK=5 CMD=4 D0=6 D1=7 D2=2 D3=3` |
| Audio: I2S to ES8311 DIN* | `BCK=18 WS=21 SD=15` (MCK=17 exists but is unused -- see `es8311.py`; used by `music_player.py`, `voice_recorder.py` and `rainbow_fade.py`) |
| Audio: I2S from ES8311 ADC (onboard MEMS mic)* | `DIN=16` (shares BCK/WS above; used by `voice_recorder.py`, `sound_meter.py` and `spectrum_analyzer.py`) |
| Audio: ES8311 control (I2C, addr `0x18`)* | `SCL=39 SDA=38` (shares the touch controller's bus) |
| Audio: speaker amp enable* | `GPIO 1` (active-LOW -- confirmed on hardware; docs.freenove.com didn't document polarity) |
| Onboard RGB LED (WS2812) | `GPIO 40` |
| Extended IO header (P3) | `1=3V3 2=GND 3=GPIO46 4=GPIO45` -- no onboard LED; wire an external one to GPIO 45 for `led_blink.py` |

\* SD card and audio pins are FNK0104N-specific values sourced from docs.freenove.com (see
`music_player.py`'s docstring for the exact chapter URLs) rather than from a Freenove source
file the way the display/touch pins were. Confirmed working on hardware; the one value
docs.freenove.com got wrong was the amp-enable pin's polarity (see `music_player.py`).

## Why a custom firmware is required

Stock MicroPython has no `lvgl` or `lcd_bus` modules. Scripts that touch the display
(`hello_world_display.py` and anything importing `st77922`/`st77922_touch`) require the
custom `lvgl_micropython` firmware built for this project — see **Firmware** below.
`led_blink.py`, `rgb_led_blink_fnk0104n.py`, and `music_player.py` (with `es8311.py`/
`wavplayer.py`) don't need it — they only use `machine.I2C`/`I2S`/`SDCard`/`Pin` and will run
on stock MicroPython too.

## Files

| File | Description |
|---|---|
| `hello_world_display.py` | Main display/touch demo. Shows a red-top/blue-bottom split screen; tapping either half toggles it between red and blue. |
| `touch_led_colors.py` | Divides the screen into 5 touch areas (red/green/blue/white/black); tapping one sets the onboard RGB LED to that color. |
| `touch_keyboard_demo.py` | On-screen touch keyboard (LVGL's built-in `lv.keyboard`/`lv.textarea`) in portrait. Confirms both widgets are compiled into this firmware. |
| `swipe_demo.py` | Swipe gesture test in portrait, using LVGL's built-in `lv.EVENT.GESTURE` / `get_gesture_dir()`. Shows the direction, changes color per direction and counts swipes. The screen's `SCROLLABLE` flag is removed, otherwise drags become scrolls and no gesture fires. |
| `swipe_demo_landscape.py` | Landscape version of `swipe_demo.py`, pairing `st77922.ST77922Landscape` with `st77922_touch.ST77922LTouch` so swipe directions match the landscape screen. |
| `seasons_fade.py` | Landscape slideshow of the pictures in `pictures/seasons`, fading each one in from black and back out. Swipe left/right to change picture. Draws the fade itself (viper) instead of through LVGL, which is too slow for full-screen fades; ~11 fps. Needs the pictures converted with `jpg_to_rgb565.py` and copied to `/seasons` on the board (see its docstring). |
| `seasons_fade_rtl.py` | Variant of `seasons_fade.py` where a soft-edged fade sweeps from right to left (fade-in reveals from the right edge; fade-out darkens from the right, the left edge fading last). Only rows that changed are sent, so it runs at ~30 fps. Uses the same `/seasons` pictures. |
| `touch_keyboard_demo_landscape.py` | Landscape version of `touch_keyboard_demo.py`, pairing `st77922.ST77922Landscape` with `st77922_touch.ST77922LTouch` (remaps raw physical touch coordinates into the landscape logical canvas). Known cosmetic issue: some keyboard control buttons (Enter, mode-switch, sometimes Backspace) briefly flash solid green -- see its docstring. |
| `ntp_clock.py` | WiFi + NTP-synced clock, rendered in landscape via `st77922.ST77922Landscape`. Shows Mountain Time (auto MST/MDT). Needs a real `wifi_secrets.py` (see below). |
| `wifi_secrets.py.example` | Template for `wifi_secrets.py` (gitignored) -- copy and fill in real WiFi `SSID`/`PASSWORD` before running `ntp_clock.py` or `voice_recorder.py` (the recorder still works without it, but names files `recNNN.wav`). |
| `music_player.py` | Plays a WAV or MP3 file from the SD card over the onboard ES8311 codec/speaker; currently plays `demo2.wav` on run (`play("demo2.mp3")` for the MP3). `.mp3` files go through `mp3player.py`. Confirmed working end-to-end on hardware. Starting point for a future full SD-card music player. |
| `mp3_player.py` | Plays `demo1.mp3` from the SD card, decoded on the board (`mp3player.py`). Same wiring and startup order as `music_player.py`; `play("other.mp3")` plays another file. Needs the MP3 firmware. Played all 56 s in real time with no errors on hardware (2026-12-02). |
| `mp3_player_ui.py` | Touchscreen MP3 player (portrait). BROWSE opens a browser of the whole SD card: tap folders to open them, ".." to go up, a song to play it. Songs are listed by their ID3 track title (file name if untagged), in file-name order. The chosen song's folder becomes the playlist: prev / play-pause / stop / next, volume, and it goes on to the next song by itself. The main screen shows title, performer and album (`id3.py`), the folder, a progress bar and the time. A track or album title too wide for the screen slides back and forth 4 px per 100 ms UI tick, pausing 1.5 s at each end; in the browser one too-long row at a time does the same (LVGL's own scrolling labels redraw every frame, too costly while decoding). Only ASCII glyphs exist in the fonts, so accents are dropped. Tapping the volume box switches between DAC and SPK (the onboard speaker, mixed to mono): a song in progress carries on from the same place, and the choice is saved in `/audio_out.txt` on the board (`AUDIO_OUT` is the default until then). DAC is an external PCM5102A I2S DAC (BCK=GPIO46, LCK=GPIO45, DIN=GPIO43; wiring under **External AUX DAC** below) for a speaker's AUX input instead of the onboard speaker; SCK to GND, XSMT high; confirmed working by ear 2026-12-05. Decodes 6 frames per I2S callback with a 64 KB buffer: with LVGL running, 2 frames only reached 84% of real time. Needs the MP3 firmware and `st77922.py`, `_st77922_init.py`, `st77922_touch.py`, `es8311.py`, `mp3player.py`, `id3.py`. Tested on hardware 2026-12-03. |
| `voice_recorder.py` | Touchscreen voice recorder (portrait): RECORD captures 10s from the onboard mic into RAM. Each recording is cleaned up in software (100Hz-4kHz band-pass, noise gate, normalization), then saved to the SD card as `rec_YYYYMMDD_HHMMSS.wav` (Mountain time, from one WiFi+NTP sync at startup via `local_time.py`; falls back to `recNNN.wav` if the sync fails). PLAY opens a scrollable list of the SD card's root `.wav` files; tapping one streams it from the card (44100Hz/16-bit PCM, mono or stereo). Each save is checked by reading back the file size; a failed save shows "Save failed", and the recording stays playable from the list as "(unsaved) last recording". With no card inserted, saving is skipped and PLAY replays the last recording from RAM. Confirmed working on hardware. |
| `sound_meter.py` | Live mic level meter: ~10s sweeping dBFS history graph (`lv.chart`) plus a VU bar with peak hold, in portrait. Touch is never initialized (its I2C polling would put clicks into the mic). The spectrum view is a separate program, `spectrum_analyzer.py`. |
| `spectrum_analyzer.py` | Live mic spectrum analyzer (portrait): 32 log-spaced bars from 86Hz to 16kHz, with peak-hold caps, from a 2048-point fixed-point FFT (`@micropython.viper`, Hann window) run 10 times a second. The bars are drawn into their own pixel buffer and sent straight to the panel, bypassing LVGL, which was too slow for them (see its docstring for the measurements). The scale runs -20 to -80 dB relative to a full-scale sine. Touch is never initialized, as in `sound_meter.py`. Confirmed working on hardware. |
| `rainbow_fade.py` | The whole screen fades smoothly through the rainbow (red, orange, yellow, green, cyan, blue, indigo, violet) and back again. It eases to a stop at each end, and one pass takes 30s (`SECONDS_PER_PASS`). A sine tone through the speaker follows the color: 220Hz at red up to 880Hz at violet, with the volume tapering down as the pitch rises (`TONE_*` settings). Both are drawn and generated directly (viper), not through LVGL. Each repaint is spread over a few ticks, because one long screen write starved the audio and caused static (see `CLAUDE.md`). `stop()` at the REPL silences the tone. Touch isn't used. Confirmed working on hardware. |
| `galton_board.py` | Galton board animation in portrait. Balls drop from a funnel through 12 rows of pegs, bounce left or right at random, and stack up in 13 bins into a binomial distribution. Red marks show each bin's expected height for the number of balls so far. When a bin fills, the board holds the result for 5s, then empties and starts over. The board is drawn directly (viper), sending only the rows that changed; LVGL only draws the title and ball counter. Touch isn't used. Confirmed working on hardware. |
| `flight_tracker.py` | Live flight tracker (landscape): a radar-style map of the aircraft within 5-250 nm of an airport, from adsb.lol's free ADS-B API (no key), refreshed every 10s over WiFi; the status line counts down to the next update ("next update in 7s"). N/S/E/W markers sit on the outer range ring. Each aircraft is a dot colored by altitude, with its callsign beside it and a trail of up to 4 shrinking dots behind it at its positions from the last 4 updates (~40s; a new aircraft starts with none, and trails clear when the airport changes). The dots are evenly spaced in time, so their spacing shows the aircraft's ground speed at a glance: wide gaps mean fast, tight bunching means slow. Tap one for details: type, route, airline (from `airlines.py`; falls back to the registration), altitude, speed, track, distance. Altitude shows as a flight level (e.g. `FL350`) at 18,000 ft and above, since ADS-B's barometric altitude is pressure altitude, and in feet below that. A ▲/▼ after it marks a climb or descent of at least 200 ft/min. The route (e.g. `DEN > ONT`) is looked up per callsign on the first tap, from adsb.lol's copy of the VRS standing-data route files. It comes from schedules, not from the aircraft, so it can be missing ("no route") or out of date. Tap the airport button to type any IATA/ICAO code; `-`/`+` change the radius. The airport and radius are saved to `/flight_tracker.json`. Fetches run on a background thread (each takes 2.5-7s, mostly TLS), so the UI stays responsive. Needs `wifi_secrets.py`, `local_time.py`, `airlines.py` and `airports.txt` (from `make_airports.py`) on the board. |
| `airlines.py` | Airline names by ICAO designator (the 3 letters starting an airline callsign, e.g. `UAL1436` → United Airlines), for `flight_tracker.py`'s plane details. Copy it to the board alongside `flight_tracker.py`. Callsigns not in the table fall back to the tail number. |
| `make_airports.py` | **PC-side tool**, not a board script. Builds `airports.txt` (gitignored; ~9,800 airports, ~490KB) for `flight_tracker.py` from OurAirports' public-domain `airports.csv`: every airport with an IATA code plus all large/medium ones, worldwide. Copy it to the board with `mpremote connect COM12 cp airports.txt :airports.txt`. |
| `local_time.py` | Helper module: WiFi connect (`wifi_secrets.py`), NTP sync, and Mountain Time (US DST rules). Copied from `ntp_clock.py`; used by `voice_recorder.py`. |
| `es8311.py` | I2C driver for the ES8311 audio codec, ported from raptor09010's `Micropython-ES8311-Library`. Playback, plus mic/ADC input via `enable_mic()`. Used by `music_player.py`, `voice_recorder.py`, `sound_meter.py`, `spectrum_analyzer.py` and `rainbow_fade.py`. |
| `wavplayer.py` | Non-blocking WAV-over-I2S player, from Mike Teachman's `micropython-i2s-examples` (via the same ES8311 library repo above). |
| `mp3player.py` | Non-blocking MP3 player with the same interface as `wavplayer.py`, decoding on the board with the firmware's `mp3` module (Helix). Skips ID3v2 tags; 44.1 kHz only (the rate `es8311.py` is set up for), mono or stereo. `downmix=True` averages a stereo file's left and right channels into both, for the mono onboard speaker (the ES8311 plays only the left channel); 0.46 ms per frame. `mp3_player.py`, `music_player.py` and `mp3_player_ui.py` in speaker mode turn it on. Decodes two frames per I2S callback (see its header comment). A 320 kbps stereo file uses ~63% of one core; `demo2.mp3` played through in real time with clean sound. Needs the MP3 firmware (see **Firmware**). Confirmed working on hardware 2026-12-02. |
| `id3.py` | Reads title, performer, album and length from an MP3's ID3 tags (`read_tags(path)`): ID3v2.2/2.3/2.4, with ID3v1 filling in what's missing. Skips frames it doesn't need with `seek()`, so large album art costs nothing (~10 ms per file). Runs on the board or the PC. Used by `mp3_player_ui.py`. |
| `firmware_mods/` | C modules this project adds to the firmware build: `mp3/` is the `mp3` module's MicroPython wrapper around the Helix MP3 decoder. Its README has the steps to add it to the WSL build clone. |
| `mp3_to_wav.py` | **PC-side tool**, not a board script. Converts an MP3 to a 16-bit PCM WAV using `miniaudio`. Still useful for MicroPythonOS, MP3s that aren't 44.1 kHz, or to save CPU time while audio plays alongside a busy UI; run with the project's `.venv`. |
| `jpg_to_rgb565.py` | **PC-side tool**, not a board script. Converts images to raw RGB565 files scaled to 480x320 and pre-rotated for landscape, for `seasons_fade.py`. Uses Pillow; run with the project's `.venv`. |
| `demo1.mp3` / `demo1.wav` | Sample track. The `.wav` was produced by `mp3_to_wav.py`; copy either one to the SD card. |
| `screenshot.jpg` | Photo of `hello_world_display.py` running on the board. |
| `st77922.py` / `_st77922_init.py` | ST77922 QSPI display driver, ported from Freenove's `ST77922.h`/`.cpp`. `_st77922_init.py` holds the panel init command table. Also has `ST77922Landscape`, a from-scratch software-rotation variant used by `ntp_clock.py` (see its docstring). |
| `_st77922landscape_init.py` | Thin re-export of `_st77922_init.py`'s init table, required only because `display_driver_framework.DisplayDriver.init()` picks up the init module by class name (`ST77922Landscape` needs its own `_st77922landscape_init` module to be found at all) -- the actual init sequence is identical to `ST77922`'s. |
| `st77922_touch.py` | I2C driver for the display's integrated touch controller, ported from Freenove's `ST77922_Touch.h`/`.cpp`. Also has `ST77922LTouch`, which remaps raw touch coordinates for use with `st77922.ST77922Landscape` (used by `touch_keyboard_demo_landscape.py`). |
| `bme280.py` | I2C driver for a Bosch BME280 temperature/humidity/pressure sensor on the "I2C" header (P4: 1=3V3 2=GND 3=SCL/GPIO39 4=SDA/GPIO38; CSB to 3V3, SDO to GND for address 0x76). `read()` returns degC/hPa/%RH, `read_f()` degF/inHg/%RH. Uses Bosch's integer compensation code. Works with `machine.I2C` or the touch driver's shared `i2c.I2C.Bus`. Confirmed working on hardware. |
| `bme280_display.py` | Shows the BME280's readings on the display (portrait), refreshed every 2s: temperature in °F (with °C and the session's low/high), relative humidity, and pressure in inHg/hPa. Set `ALTITUDE_M` to show sea-level pressure instead of station pressure. Needs `bme280.py`. Touch isn't used. |
| `ads1115.py` | Minimal I2C driver for a TI ADS1115 16-bit ADC module on the "I2C" header (P4, address 0x48 with ADDR to GND). Single-shot, single-ended reads: `read_raw(ch)` / `read_volts(ch)`, with a selectable PGA range and data rate. Inputs must stay within 0..3.3V whatever the PGA range. Confirmed working on hardware. |
| `ads1115_display.py` | ADS1115 test: shows A0 as a percent (0% = 0.005V, 100% = 3.28V) and a voltage (large text, lightly filtered with a moving average; raw count, 0-3.3V bar, session min/max) in portrait, refreshed every 250ms. Needs `ads1115.py`. Touch isn't used. |
| `mpu6050.py` | Minimal I2C driver for an InvenSense MPU-6050 accelerometer/gyroscope (GY-521 module) on the "I2C" header (P4, address 0x68 with AD0 low). `read()` returns accel in g, temperature in °C and gyro in deg/s; `calibrate()` measures the gyro's zero offset and can zero the level (accelerometer offsets); `tilt()` gives pitch/roll from the accelerometer. Confirmed working on hardware. |
| `mpu6050_display.py` | GY-521 test: a bubble level, pitch/roll, X/Y/Z acceleration and rotation rate, and chip temperature, in portrait, refreshed every 100ms (lightly filtered). Calibrates the gyro and zeroes the level at startup, so keep the module flat and still for a second. Needs `mpu6050.py`. Touch isn't used. |
| `led_blink.py` | Blinks an **external** LED on GPIO 45 (the board has no plain onboard LED; see **External LED on GPIO 45**). No firmware/display dependency. |
| `rgb_led_blink_fnk0104n.py` | Cycles the onboard WS2812 RGB LED (GPIO 40) through red/green/blue. No firmware/display dependency. |
| `firmware/lvgl_micropy_mp3_2026-12-02.bin` | The custom-built firmware binary, with the `mp3` module (see below). |

None of these scripts auto-run on boot — there's no `main.py`/`boot.py`. Run them manually
from the REPL (`import hello_world_display`, etc.).

`music_player.py` also needs its audio file (`demo2.wav`, or an `.mp3`) copied to the root of a
microSD card inserted in the board (use a card reader on the PC; copying megabytes over
WebREPL/serial is slow), and `es8311.py` / `wavplayer.py` / `mp3player.py` pushed alongside it
like any other loose file.

### External AUX DAC (PCM5102A)

Both MP3 players (`mp3_player_ui.py` and the MPOS Play MP3 app) can send stereo to an external
PCM5102A I2S DAC board, for a speaker's AUX input. Unplug the board before changing any wires.

```
 Freenove FNK0104N                          PCM5102A DAC board

 P3 "Extended IO"
 ┌───────────────┐                          ┌──────────────┐
 │ 1  3V3        ├──────────────────────────┤ VIN          │
 │ 2  GND        ├───────────────────┬──────┤ GND          │
 │               │                   └──────┤ SCK          │
 │ 3  GPIO46     ├──────────────────────────┤ BCK          │
 │ 4  GPIO45     ├──────────────────────────┤ LCK          │   3.5 mm
 └───────────────┘                          │              ├──► jack to
 P2 "UART"                                  │              │   speaker AUX IN
 ┌───────────────┐                          │              │
 │ 1  5V         │  not used                │              │
 │ 2  GND        │  not used                │              │
 │ 3  TXD0 (43)  ├──────────────────────────┤ DIN          │
 │ 4  RXD0 (44)  │  not used                │              │
 └───────────────┘                          └──────────────┘
```

Pin 1 is 3V3 on P3 but **5V** on P2, so check which header you're on. SCK goes to GND because
there is no master clock: the DAC makes its own.

On the common purple PCM5102A board, also solder the jumpers on the back:

| Jumper | Middle pad to | Function |
|---|---|---|
| H1L (FLT) | L | Normal filter |
| H2L (DEMP) | L | De-emphasis off |
| H3L (XSMT) | **H** | Unmutes the DAC; there is no sound without it |
| H4L (FMT) | L | I2S format |

Push the 3.5 mm plug all the way in: a half-inserted plug gives static and low volume.

### External LED on GPIO 45

Freenove's 3.5" schematic (`Schematic/3.5inch_ESP32-S3_Display_Schematic.pdf` in
[Freenove_ESP32_S3_Display](https://github.com/Freenove/Freenove_ESP32_S3_Display)) has no
LED on GPIO 45. The pin only goes to pin 4 of the 4-pin "Extended IO" header (P3). To run
`led_blink.py`, wire an LED there:

```
P3 pin 4 (GPIO 45) ──[ 220–330Ω ]──►|── P3 pin 2 (GND)
                                  LED (anode → resistor, cathode → GND)
```

Wire the LED to GND as shown (active-high), not to 3V3. GPIO 45 is an ESP32-S3 strapping
pin that sets the flash voltage at reset. It has to be low at boot, and an LED wired to 3V3
could pull it high and stop the board from booting.

`st77922_touch.py` was also verified against Sitronix's own register-level protocol spec for
the touch controller (pulled from Freenove's GitHub repo's `Datasheet/` folder), kept locally
as `Datasheet/ST77922_TDDI_Interface_Protocol_V01.00.pdf` but **not committed to this repo**
— it's marked confidential by Sitronix, so `.gitignore` excludes it.

## Installing mpremote

`mpremote` is how files get onto the board and scripts get run. It's a Python package:

1. Install Python 3 from python.org. On Windows, tick **"Add python.exe to PATH"** in the
   installer.
2. `pip install mpremote` (or `pipx install mpremote`).
3. Check it: `mpremote --version`, then `mpremote devs` with the board plugged in. The board
   shows up as VID:PID `303A:4001`.

The COM port number differs per computer: COM12 in the commands below is just this PC's.
Windows needs no extra driver (the ESP32-S3's built-in USB uses the standard USB serial
driver). If the port is busy, close any other serial monitor, Thonny, or IDE console using it.
If `mpremote` isn't found after installing, Python's Scripts folder isn't on PATH;
`python -m mpremote ...` works the same.

## Firmware

Built from a clone of `lvgl_micropython` (WSL Ubuntu, commit `d2d2646`: MicroPython 1.27.0,
LVGL 9.4.0, ESP-IDF 5.5.1), with the `mp3` module from `firmware_mods/` added (see
`firmware_mods/README.md`), using:

```
python3 make.py esp32 BOARD=ESP32_GENERIC_S3 BOARD_VARIANT=SPIRAM_OCT DISPLAY=st77922
```

Flash `firmware/lvgl_micropy_mp3_2026-12-02.bin` (the build's
`build/lvgl_micropy_ESP32_GENERIC_S3-SPIRAM_OCT-8.bin`, renamed) with `esptool` at 460800
baud. The board has no auto-reset circuitry on its native USB port, so flashing needs manual
BOOT+RESET into download mode — and it enumerates on a *different* COM port in bootloader
mode vs. running firmware.

`st77922.py`, `_st77922_init.py`, and `st77922_touch.py` are plain files on the board's
filesystem, not frozen into the firmware binary — MicroPython loads the filesystem copy over
any same-named module frozen into firmware, so iterating on them is just a matter of editing
here and re-pushing (e.g. via `mpremote cp <file> :`) — no firmware rebuild needed. A
rebuild is only required to change something genuinely baked into firmware (board config,
frozen framework modules, etc).

## Flashing MicroPythonOS

`firmware/mpos_fnk0104n_*.bin` is a single merged image. It goes into the ESP32-S3's internal
flash at offset `0x0` over USB, not onto an SD card. Use the newest file in `firmware/`.
The newest, `mpos_fnk0104n_2026-12-02_0.23.0.bin`, is MicroPythonOS 0.23.0 with this board's
port. It is a firmware-only image (built with `MPOS_PRELOAD_FS=0`): 0.23.0's full images also
write a preloaded filesystem into the vfs partition, which would replace the installed apps and
settings. Expect WiFi to stay off on the first boot after flashing over an older MPOS image
(the NVS area grew, so it gets rebuilt); press RESET once and it connects as usual.

**Download mode.** The MPOS image uses TinyUSB on the native USB port, so auto-reset doesn't
work. Hold **BOOT**, tap **RESET**, then let go of BOOT. In download mode the board shows up on
a different COM port than when it's running (COM11 vs. COM12 on the development PC; check
Device Manager or `python -m serial.tools.list_ports` on another machine). After flashing,
press **RESET** if the board doesn't start on its own.

**Erasing.** Erase the whole flash on a new board, or when coming from another firmware
(plain MicroPython, the `lvgl_micropython` image above). Skip the erase when updating one MPOS
image to another, so the installed apps and the WiFi settings are kept.

Any of these Windows tools will work:

1. **esptool** (command line; what this project uses):

   ```
   pip install esptool
   esptool --chip esp32s3 --port COM11 --baud 460800 --before no-reset --after watchdog-reset write-flash --erase-all 0x0 firmware\mpos_fnk0104n_2026-12-02_0.23.0.bin
   ```

   Leave out `--erase-all` to keep the filesystem. Use `--after watchdog-reset`: after a
   manual download-mode entry, the default `hard-reset` doesn't leave the bootloader.
2. **ESP Web Flasher** (browser, nothing to install): open
   <https://espressif.github.io/esptool-js/> in Chrome or Edge (needs Web Serial), click
   Connect and pick the download-mode port, click "Erase Flash" if needed, add the `.bin` at
   address `0x0`, then click Program.
3. **Espressif Flash Download Tool** (Windows GUI): choose chip **ESP32-S3** and mode
   **Develop**, add the `.bin` at `0x0`, set SPI mode DIO and flash size 8MB, click ERASE if
   needed, then START.
4. **Thonny**: Tools → Options → Interpreter → "Install or update MicroPython (esptool)",
   then pick the local `.bin`. It runs esptool underneath, with fewer options.

After a full erase: connect WiFi again in Settings, reinstall the apps (see below), and enter
a zip code in Weather Zip Code. Until then the top bar shows `--°F`.

## Flashing XiaoZhi AI

[XiaoZhi](https://github.com/78/xiaozhi-esp32) is an AI voice assistant: you talk to the board and
it answers through the onboard speaker. Its official v2.6.1 release includes an image for the LCD
Wiki ES3C35P, which has the same hardware as this board. It has English text and the wake word
"Hi, ESP".

XiaoZhi replaces everything in the board's internal flash, so none of this repo's scripts or apps
run while it is installed. The SD card is not touched, and the AUX DAC is not used.

1. Download `v2.6.1_lcdwiki-es3c35p.zip` from the
   [v2.6.1 release](https://github.com/78/xiaozhi-esp32/releases/tag/v2.6.1) (it is not in this
   repo) and extract `merged-binary.bin` to `firmware\xiaozhi_v2.6.1_lcdwiki-es3c35p\`.
2. Enter download mode as described under **Flashing MicroPythonOS**, then:

   ```
   esptool --chip esp32s3 --port COM11 --baud 460800 --before no-reset --after watchdog-reset write-flash --erase-all 0x0 firmware\xiaozhi_v2.6.1_lcdwiki-es3c35p\merged-binary.bin
   ```
3. On a phone, join the board's `Xiaozhi-...` hotspot, open <http://192.168.4.1> and choose a
   2.4 GHz WiFi network.
4. Sign in at <https://xiaozhi.me>, choose Add Device and enter the 6-digit code the board shows.
   Set the assistant's language, voice and AI model there.
5. Say "Hi, ESP", or press **BOOT** briefly to start or stop a conversation.

Your voice is sent to XiaoZhi's servers during a conversation.

While XiaoZhi runs, the board shows up on the same COM port as in download mode (COM11), not COM12.
Before flashing another image, enter download mode by hand even though that port is already there.

## Switching firmware with Claude Code

Three [Claude Code](https://claude.com/claude-code) skills in `.claude/skills/` write down the
whole switch between the three images, step by step, including what to put back on the board
after the full erase. Ask Claude Code to switch, or follow the steps by hand.

- **`fnk0104n-mpos-reflash`**: flashes `firmware/mpos_fnk0104n_2026-12-02_0.23.0.bin`, copies
  every app in `mpos_apps/` to `/apps`, restores the Weather Zip Code location and the time
  zone, and checks the top bar's weather and clock. WiFi has to be reconnected in Settings.
- **`fnk0104n-lvgl-reflash`**: flashes `firmware/lvgl_micropy_mp3_2026-12-02.bin`, pushes the
  display and touch drivers, `boot.py` and the MP3 player, optionally adds `main.py` so the
  player starts at boot, and checks the display and touch with `hello_world_display.py`.
- **`fnk0104n-xiaozhi-reflash`**: downloads and verifies the XiaoZhi image, flashes it, checks that
  it boots, and covers the WiFi and xiaozhi.me setup, which you do yourself.

All three still need someone at the board to press BOOT+RESET for download mode.

## MicroPythonOS apps

`mpos_apps/` holds apps for the MicroPythonOS image (`firmware/mpos_fnk0104n_*.bin`, runs on
COM12). Each app is a folder named after its `fullname` with a `MANIFEST.JSON` (name,
entrypoint, Activity class name, launcher intent filter), the entrypoint `.py` (an
`mpos.Activity` subclass), and `icon_64x64.png`. `edu.ericm.template` is a minimal starting
point: a button, a tap counter, and a timer that only runs while the app is in the foreground
(created in `onResume`, deleted in `onPause`).

`edu.ericm.weatherzip` (Weather Zip Code) sets the US zip code for the top bar's outside
temperature. It looks the zip up on zippopotam.us and saves the zip, latitude, longitude and
place name in the `edu.ericm.weatherzip` preferences. The top bar module
(`fnk0104n_topbar.py`, part of the MicroPythonOS firmware build) reads them and fetches the
temperature from open-meteo.com every 15 minutes. Neither service needs an API key.

`edu.ericm.weather` (Weather) shows the current conditions (temperature, description,
feels like, humidity, wind, today's high/low) and a 5-day forecast (today plus the next four
days: icon, high/low, chance of rain) for the location saved by Weather Zip Code. It is one
open-meteo.com request, made when the app opens, every 15 minutes while it stays open, and
when Refresh is tapped. The weather icons are drawn from plain `lv.obj` circles and bars, and
the large temperature uses the MPOS image's native `font_montserrat_28` rather than a
`transform_scale`, which can leave stale fragments when the text changes.

`edu.ericm.echo` (Echo) is a melody memory game: five xylophone bars play a tune that grows
by one note each round, and you tap it back. A wrong bar, or 5 s without a tap, ends the
game; the best round is saved in the `edu.ericm.echo` preferences. The pentatonic tones are
WAV files in the app folder (44.1 kHz, 16-bit mono), played with `AudioManager.player()`.
The speaker output stays warm between plays, so a tone starts about 55 ms after `start()`.

`edu.ericm.simon` (Copycat) is a sequence game with four colored squares: the computer
shows a random sequence, starting with one square and adding one each round, and you tap
it back in order until you make a mistake. It uses the same tone files and timer-driven
state machine as Echo; the best score is saved in the `edu.ericm.simon` preferences.

`edu.ericm.fibspiral` (Fib Spiral) draws 1 to 10 Fibonacci squares, set with a slider, and
the spiral of quarter circles through them, scaled to fill the screen. The squares are plain
`lv.obj` boxes and the arcs are `lv.arc` widgets showing only their background arc, so the
screen is only redrawn when the slider moves.

`edu.ericm.funnel` (Gravity Funnel) is a port of a Python turtle program: a ball rolls up a
riser and along a chute into a funnel seen from above, then spirals into the hole under gravity
and friction, drawing its path in its own color. Drop Ball sends the next of ten balls, and Track
turns the path on or off. The physics and sizes are the turtle program's; only the layout changed,
to landscape. It takes fixed 20 ms steps and catches up when the screen is slower (~30 frames/s).
The funnel and the path are pixels in an RGB565 buffer shown by an `lv.image`, and the path is
erased by copying a clean picture back. Pixels are written with `view[a:b][:] = data`: MicroPython's
plain `view[a:b] = data` also moves everything after the slice, which took 11 ms per dot.
While the ball is in the funnel, `funnel_tone.py` plays a sine tone on the onboard speaker that
rises from 220 to 880 Hz as the ball nears the hole, and stops when it falls in. A thread keeps
170 ms of sound queued, and the app collects garbage (0.15 s) when Drop Ball is tapped, so a
collection doesn't interrupt the tone. The loudness follows MPOS's volume setting.

`edu.ericm.imu1` (Tilt Maze) rolls a ball through a maze as you tilt the board. It needs a
GY-521 (MPU-6050, 0x68) taped flat to the board on the P4 "I2C" header; the board has no IMU
of its own. The app carries its own copy of `mpu6050.py` and uses the I2C bus the board file
already opened (`sys.modules['mpos.board.freenove_fnk0104n'].i2c_bus`), since touch and the
codec share host 0. Each game is a new random 14 x 8 maze (recursive backtracker). At the
start of a game, the position you're holding the board in is zeroed as level ("Hold
level..."). The clock starts when the ball moves, and the best time is saved in the
`edu.ericm.imu1` preferences. If the ball rolls the wrong way after the module is remounted,
change `AXIS_X`/`AXIS_Y` in `imu1.py`. Physics runs on one 30 ms `lv.timer`, with substeps of
at most 3 px and circle-against-rectangle wall collisions. Only the ball moves, so plain LVGL
objects are fast enough.

`edu.ericm.tilt_table` (Tilt Table) is a simplified Tilt Maze: the same GY-521 setup and ball
physics, but the ball just rolls around a 256 px square in the middle of the screen (it fits
exactly under MPOS's 32 px top bar) and bounces off its edges. There's no maze, goal or clock.
The level is zeroed and the ball re-centered when the app opens or comes back, and again when
you tap Level/Center.

`edu.ericm.stopping` (Stop Car) teaches how far a car travels before it stops. Pick a speed
(20-70 mph) and a road surface (dry, wet, snow or ice, friction 0.7/0.4/0.2/0.1), tap Start; a
page with the instructions, your best time and the road scale comes up (on a wet, snowy or icy
road it also warns that poor road conditions increase the stopping distance, and suggests
driving more slowly than usual), and its Back button starts the drive: a top-down road scrolls
past a car. At a random moment a crate appears about 240-400 ft ahead; press the big BRAKE
button as fast as you can (pressing before it appears cancels the run). A full-screen results
page (with a Back button) shows the measured reaction time, reaction distance (speed × reaction
time), braking distance (speed² / (2 × friction × 32.2 ft/s²)), the total, a typical driver's
total with a 1.5 s reaction, and whether the car stopped in time or the speed it hit the crate
at. A bar shows the reaction (yellow) and braking (red) parts to scale, with a tick at the
crate. The road is drawn at 2 ft per pixel and scrolls by moving three tall strips of road
markings, so LVGL redraws only a few areas per frame (~28 frames/s, ~23 while BRAKE flashes).
BRAKE stays gray until you press it (no hint when the crate appears), flashes red while the car
slows, and stays solid red for a second after it stops, before the results page comes up. The
best reaction time is saved.

`edu.ericm.soundmeter` (dB Meter) is `sound_meter.py` as an MPOS app, in landscape: the
onboard mic's level in dBFS as a ~10 s sweeping history chart plus a VU bar with peak hold.
`AudioManager.recorder()` only writes WAV files, so the app opens I2S(0) RX itself (after
`AudioManager.stop()` and `WAVStream.release_warm()` free it from playback) and drives the
board file's codec. Under MPOS, `sound_meter.py`'s IRQ-driven reads lost about two callbacks
a second (~7.6 of 21.5 frames/s), so a thread reads the mic instead. A blocking `readinto()`
holds the GIL while it waits, which froze the UI and USB, so the thread sleeps until just
before each frame is due. It keeps up at ~21 frames/s. Quiet-room floor: about -58 dBFS. Touch
can't be switched off under MPOS, and its I2C polling adds faint clicks to the mic.

`edu.ericm.spectrum` (Spectrum) is `spectrum_analyzer.py` as an MPOS app, in landscape: 32
log-spaced bars from 86 Hz to 16 kHz with peak-hold caps, on the same -20 to -80 dB scale, plus
the frequency of the loudest FFT bin. It captures the mic the same way as dB Meter and runs
the same viper FFT 10 times a second. The bars bypass LVGL: each tick, viper redraws only the
rows that changed, straight into `ST77922Landscape`'s staging buffer (logical (x, y) is physical
(y, 479 - x)), and sends that window, rounded out to 8 px columns, with `tx_color()`. It
measured ~9.7 UI ticks/s with capture at the full 21.5 frames/s. While MPOS's drawer is open
the bars aren't drawn, and they are redrawn in full once it closes.

`edu.ericm.mp3player` (Play MP3) is `mp3_player_ui.py` as an MPOS app, in landscape: a
browser for the SD card's folders, the picked song's folder as the playlist, previous /
play-pause / stop / next, volume, auto-advance, and the title, performer and album from the ID3
tags (`id3.py`, copied into the app). It needs no firmware change: the MPOS image already has
the minimp3 `mp3dec` module, and the app plays through MPOS's own `MP3Stream`, which keeps
up with 320 kbps stereo. MPOS's player sends stereo to the speaker, but the ES8311 plays only
the left I2S slot, so anything panned right was lost (checked by ear with a left-tone /
right-tone test file). The app's `downmix.py` builds the stream with the output opened as mono
I2S and averages each left/right pair. It also does the volume itself: MPOS's software volume
is a bit shift with 6 dB steps (50 to 99 all sound the same), so `downmix.py` multiplies by a
gain instead, 0.4 dB per volume step. That gain also levels quiet tracks: the app reads the
loudness tags Windows Media Player writes (PRIV PeakValue / AverageLevel) or ReplayGain tags,
and boosts a quiet track (up to +12 dB, never past its peak; loud tracks aren't cut). One album
on the test card was ~10 dB quieter than the rest. Tapping the
volume box switches the output, and it shows which is in use: DAC sends stereo to the same external
PCM5102A DAC as `mp3_player_ui.py` (GPIO46/45/43) and leaves the speaker amp off; SPK is the
onboard speaker, mixed to mono. A playing song carries on from the same place, and the choice is
saved (`AUDIO_OUT` in `downmix.py` is the default until then). Volume and levelling work on both. Like any MPOS audio, a song can skip once during a
background HTTPS request (see Known limitations).

`edu.ericm.flights` (Flights) is `flight_tracker.py` as an MPOS app, in landscape: the same
radar map of the aircraft around an airport from adsb.lol (no API key), with altitude colors,
each plane drawn as an arrowhead rotated to its track (`lv.image.set_rotation`; a dot if it
reports no track), position trails, tap-for-details and routes, the airport keyboard and the 5-250 nm radius. The
map is 288 px square under MPOS's top bar, and the airport and radius are saved in the
`edu.ericm.flights` preferences. It uses MPOS's WiFi and keeps `flight_tracker.py`'s own
HTTP/1.1 `http_get()` (adsb.lol rejects HTTP/1.0) on a `_thread`. It polls every 10 s, only
while the app is open, and waits 60 s after a 429 (rate limited). Like `flight_tracker.py`, its
status line counts down to the next update. The app folder carries copies
of `airlines.py` and `airports.txt` (489 KB); the airport list is only read when you type a new
code.

Install or update an app with Windows `mpremote` (wait until MPOS has finished booting):

```
mpremote connect COM12 fs mkdir :/apps          # only once; errors if it exists
mpremote connect COM12 fs cp -r mpos_apps/edu.ericm.template :/apps/
mpremote connect COM12 reset
```

Don't run MPOS's `install.sh` with no arguments: it copies `lib/` and `builtin/` over the
frozen copies.

## Known limitations

- **MP3 playback needs the 2026-12-02 firmware and 44.1 kHz files.** The `mp3` module is only
  in `firmware/lvgl_micropy_mp3_2026-12-02.bin`; MicroPythonOS doesn't have it. `es8311.py` only has clock settings for 44.1 kHz, so `mp3player.py` refuses other rates
  (convert those with `mp3_to_wav.py`). Decoding a 320 kbps stereo file uses ~63% of one core,
  so expect a busy LVGL screen and MP3 playback together to be slower than with WAV.
- **WAV playback on MicroPythonOS skips during background HTTPS requests.** MPOS's audio path
  itself is clean: `demo2.wav` (121 s, 44.1 kHz stereo, from the SD card) played back at real
  time when no network request ran during it. But each TLS request blocks every Python thread,
  including the audio thread, for about 1.4 s, and the 32 KiB I2S buffer only holds about
  0.19 s of audio, so the sound drops out. Those requests come from the top bar's weather fetch
  (about 66 s after boot, then every 15 minutes) and MPOS's own OSUpdate and AppStore checks
  (about 100 s and 130 s after boot, then once a day). Measured on 2026-12-01: playing during
  the first few minutes after boot lost 6.7 s of audio; one forced weather fetch lost 2.2 s.
  To avoid it, start long playback a few minutes after boot. Don't raise the I2S `ibuf` to
  cover the gap: it comes out of the small internal DMA memory pool, and a 128 KiB buffer froze
  the board.
- **MicroPythonOS's own audio players drop the right channel and have coarse volume.** The
  ES8311 plays only the left I2S slot, and MPOS sends stereo unchanged, so anything panned right
  is lost (checked by ear with a left-tone / right-tone file). MPOS's volume is a bit shift, so
  it moves in 6 dB steps: every setting from 50 to 99 is the same -6 dB, and it can't make a
  quiet recording louder. The codec itself stays at 0 dB, so there's no hardware volume to fall
  back on. An app that plays music should use the MP3 Player app's `downmix.py`
  (`mpos_apps/edu.ericm.mp3player/`): for the onboard speaker (`set_aux(False)`) it mixes left and right into mono and applies its own
  volume in 0.4 dB steps, plus an optional per-track boost. The MP3 Player uses the boost to
  level quiet albums from their loudness tags; one album on the test card was ~10 dB quieter
  than the rest (2026-12-10).
- **Hardware (MADCTL) rotation is not implemented**, and LVGL's own software-rotation path is
  compiled out of this firmware build (`LV_DRAW_TRANSFORM_USE_MATRIX=0`) -- see
  `st77922.py`'s `ST77922Landscape` class docstring for how both were ruled out by reading the
  actual firmware source. `ST77922Landscape` (used by `ntp_clock.py`) instead does its own
  from-scratch software pixel-shuffle per flush, the same general idea as Freenove's own
  `Fill_Colors()` workaround but written independently -- **confirmed working correctly on
  hardware.** Getting there also required working around a real panel limitation (this ST77922
  cannot handle a narrow-CASET/full-RASET window write at all, regardless of how it's driven)
  and a large performance fix (a pure-Python per-pixel rotation loop was taking ~8 seconds per
  chunk); see `CLAUDE.md`'s "Display driver architecture" section for the full writeup.
- **Multi-touch is not implemented.** The touch controller reports multiple contact points,
  but `st77922_touch.py` only reads and uses the first one (sufficient for single-touch
  tap/click use, which is all `hello_world_display.py` needs).
- **Hard-reset the board (physical RESET button / power-cycle) after any script run that
  raises an exception or is interrupted before finishing**, not just after editing code. The
  display's QSPI bus and `esp_lcd` panel-IO handle are native ESP-IDF resources that aren't
  freed by a soft-reset/re-run alone — an aborted run can leave enough of the board's small
  internal (non-PSRAM) DMA-capable memory pool allocated that the *next* run's display init
  fails with `ESP_ERR_NO_MEM` even though the code itself is fine.
