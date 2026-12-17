---
name: fnk0104n-mpos-reflash
description: Reflash the FNK0104N with the MicroPythonOS (MPOS) 0.23.0 image and restore everything after the erase - all mpos_apps/, the Weather Zip Code location and the time zone prefs - then check the top bar. Use when the user asks to put MPOS back on the board, e.g. after running the lvgl_micropython image.
---

# Reflash MPOS and restore the apps

Done this way on 2026-12-08 and 2026-12-17, both times coming back from the lvgl_micropython
image (`firmware/lvgl_micropy_mp3_2026-12-02.bin`). Takes about 5 minutes.

## 1. Check what is on the board

```
timeout 30 mpremote connect COM12 fs ls :
```

`--erase-all` wipes the board's filesystem. If anything there isn't a copy of a repo file
(a recording, a file the user made on the board), copy it off first or ask. The SD card
is not touched.

## 2. Download mode (the user has to do this)

esptool's auto-reset and `machine.bootloader()` don't work under TinyUSB, so ask the user:
**hold BOOT, press and release RESET, then let go of BOOT.** The board then shows up as
**COM11** (303a:1001) instead of COM12. Wait for it:

```
for i in $(seq 1 90); do mpremote devs | grep -q COM11 && break; sleep 2; done; mpremote devs
```

## 3. Flash

```
python -m esptool --chip esp32s3 --port COM11 --baud 460800 --before no-reset --after watchdog-reset write-flash --erase-all 0x0 firmware/mpos_fnk0104n_2026-12-02_0.23.0.bin
```

- Use `--before no-reset` (download mode was entered by hand) and `--after watchdog-reset`.
  `--after hard-reset` does not leave the bootloader after a manual entry.
- `--erase-all` is needed when coming from another firmware. Going from MPOS to a newer MPOS
  image, leave it out to keep the apps, prefs and WiFi.
- It should end with "Hash of data verified". After the reset the board comes back on
  **COM12** (303a:4001). Give MPOS ~20 s to boot before using mpremote. `os.listdir('/')`
  should show `builtin` and `sdcard` (SD auto-mounts).

## 4. Install the apps

Copy every folder in `mpos_apps/` (12 as of 2026-12-17), one mpremote call per app:

```
cd mpos_apps
timeout 30 mpremote connect COM12 fs mkdir :/apps
for a in edu.ericm.*; do timeout 180 mpremote connect COM12 fs cp -r "$a" :/apps/; done
```

Don't use MPOS's `install.sh`: its mpremote is the WSL one, and its no-argument mode copies
`lib/` and `builtin/` over the frozen copies.

## 5. Restore the prefs

The erase loses the Weather Zip Code location (used by the top bar's outside temperature) and
the time zone (unset = Etc/GMT). Write them with SharedPreferences: put this in a script in the
scratchpad and run it with `mpremote connect COM12 run <script>`:

```python
from mpos import SharedPreferences
e = SharedPreferences("edu.ericm.weatherzip").edit()
e.put_string("zip", "59803"); e.put_string("lat", "46.8224")
e.put_string("lon", "-114.0265"); e.put_string("place", "Missoula, MT")
e.commit()
e = SharedPreferences("com.micropythonos.settings").edit()
e.put_string("timezone", "America/Denver")
e.commit()
import os; print(os.listdir('/apps'))
```

Then `timeout 30 mpremote connect COM12 reset` so the launcher picks up the apps.

## 6. Hand off to the user, then check

The WiFi settings are erased too. Only the user can reconnect, in Settings (on the screen).
Until they do, the top bar shows `--°F`. Ask them to confirm the apps show in the launcher.

After WiFi is connected, check the top bar's weather fetch:

```
timeout 30 mpremote connect COM12 exec "import fnk0104n_topbar as fb, time; print(fb.weather_status()); print(time.localtime())"
```

Look for `is_connected: True`, a `label` like `36°F Overcast`, and `error: None`. The first
fetch happens ~60 s after boot. `time.localtime()` is UTC, so ask the user to confirm that the
bar shows local time with MST/MDT. The bar doesn't update while an mpremote session is
attached, so keep mpremote calls short.

## Gotchas

- First boot after a flash that changes the NVS size: WiFi may stay off until one more RESET
  (seen with the 0.23.0 upgrade).
- If the board hangs and shows up as COM11 (silent) instead of COM12, the user has to press RESET.
- Opening COM11 with pyserial can reset the board into download mode. Leave download mode with
  `python -m esptool --port COM11 --before no-reset --after watchdog-reset read-mac`.
- The image and how it was built (WSL clone, patches, backup dir with `RESUME.md`) are in the
  README's flashing section and in WSL `~/projects/fnk0104n_mpos_port/`.
