---
name: fnk0104n-lvgl-reflash
description: Reflash the FNK0104N with the project's lvgl_micropython image (firmware/lvgl_micropy_mp3_2026-12-02.bin, with the mp3 module) and restore the board's files - display/touch drivers, boot.py, the MP3 player and its main.py autostart - then check display and touch. Use when the user asks to put lvgl_micropython back on the board, e.g. coming from MicroPythonOS.
---

# Reflash lvgl_micropython and restore the board's files

Done this way on 2026-12-15, coming back from MicroPythonOS. The image is
`firmware/lvgl_micropy_mp3_2026-12-02.bin`: lvgl_micropython `d2d2646` (MicroPython 1.27.0,
LVGL 9.4.0) with the `mp3` module from `firmware_mods/`. Its build is in the README's Firmware
section. To go back to MPOS afterwards, use the `fnk0104n-mpos-reflash` skill.

## 1. Check what is on the board

Coming from MPOS, `--erase-all` wipes the installed apps, the prefs (zip code, time zone) and
the WiFi settings. The apps are all in `mpos_apps/` and the other skill restores the rest, so
nothing is lost unless the user made something on the board itself (a recording in internal
flash, for example). If in doubt, list it first:

```
timeout 30 mpremote connect COM12 fs ls :/
```

The SD card is not touched.

## 2. Download mode (the user has to do this)

Both images use TinyUSB, so esptool's auto-reset doesn't work. Ask the user: **hold BOOT,
press and release RESET, then let go of BOOT.** The board then shows up as **COM11**
(303a:1001) instead of COM12. Wait for it:

```
for i in $(seq 1 90); do mpremote devs | grep -q COM11 && break; sleep 2; done; mpremote devs
```

## 3. Flash

```
python -m esptool --chip esp32s3 --port COM11 --baud 460800 --before no-reset --after watchdog-reset write-flash --erase-all 0x0 firmware/lvgl_micropy_mp3_2026-12-02.bin
```

- `--erase-all` is needed when coming from MPOS (different filesystem layout). Leave it out
  only when reflashing the same lvgl_micropython image over itself.
- `--after watchdog-reset`: after a manual download-mode entry, `hard-reset` doesn't leave the
  bootloader.
- It should end with "Hash of data verified". The board comes back on **COM12** (303a:4001)
  with an empty filesystem (only the default `boot.py`).

## 4. Push the files

Run from the repo root. One `mpremote cp` per call keeps a failure easy to spot:

```
for f in st77922.py _st77922_init.py st77922_touch.py boot.py es8311.py mp3player.py id3.py mp3_player_ui.py; do
  timeout 60 mpremote connect COM12 cp "$f" :
done
```

What each is for:

- `st77922.py`, `_st77922_init.py`, `st77922_touch.py`: the display and touch drivers. Every
  display script needs them. They are loose files, not frozen into the image.
- `boot.py`: turns the backlight (GPIO41) off at boot, so a reset darkens the screen instead
  of leaving the last picture lit.
- `es8311.py`, `mp3player.py`, `id3.py`, `mp3_player_ui.py`: the touch MP3 player. It starts
  on the PCM5102A DAC (GPIO46/45/43); tap the volume box to switch to the onboard speaker. The
  choice is saved in `/audio_out.txt` on the board, which an erase removes.

Other repo scripts are run from the PC with `mpremote connect COM12 run <script>` and don't
need to be on the board. Push any extra module a script imports (e.g. `airlines.py` for
`flight_tracker.py`, `wifi_secrets.py` for WiFi scripts).

## 5. Autostart (ask the user)

As of 2026-12-15 the board's `main.py` was the repo's `main.py` (`import mp3_player_ui`), so the
MP3 player starts at boot. **Ask the user whether they want that** before pushing it:

```
timeout 30 mpremote connect COM12 cp main.py :main.py
```

While `main.py` is on the board, other display scripts fail with `ESP_ERR_NO_MEM`, because
the player already holds the display bus. To run them, remove it and reset:
`mpremote connect COM12 rm :main.py`. Never copy a PanelForge export's own `main.py` over
it. To autostart the PanelForge UI instead, see `Panel Forge Projects/project 1/run_ui.py`.

## 6. Check display and touch

Do a real hardware reset first (`mpremote connect COM12 reset`, then wait a few seconds), as
CLAUDE.md says, then:

```
timeout 60 mpremote connect COM12 run hello_world_display.py
```

This runs only without `main.py` on the board (push `main.py` afterwards if the user wants
autostart). Ask the user to confirm the text is on screen and that a tap registers. If
`main.py` is pushed, check instead that the player comes up after a reset. Use
`mpremote resume exec` to look at the running state without a soft reset.

## Gotchas

- An interrupted script leaves the display bus held: hard-reset (`mpremote ... reset` or the
  RESET button) before the next display script.
- The panel keeps its last picture across resets, so an old screen can look like new output.
  `boot.py` turning the backlight off helps.
- If the board hangs and shows up as COM11 (silent) instead of COM12, the user has to press
  RESET.
- Don't push big audio files over mpremote: the user copies them to the SD card on the PC.
