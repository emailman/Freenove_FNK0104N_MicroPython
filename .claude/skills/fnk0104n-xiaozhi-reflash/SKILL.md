---
name: fnk0104n-xiaozhi-reflash
description: Reflash the FNK0104N with the XiaoZhi AI voice assistant (official v2.6.1 lcdwiki-es3c35p image) - download and verify the image, flash it, check that it boots, and walk the user through WiFi and xiaozhi.me setup - plus what to watch for when leaving XiaoZhi. Use when the user asks to put XiaoZhi on the board or to set it up again.
---

# Reflash XiaoZhi AI

Done this way on 2026-12-27, coming from the lvgl_micropython image. The user connected the board
to xiaozhi.me afterwards.

The image is the official [xiaozhi-esp32](https://github.com/78/xiaozhi-esp32) v2.6.1 release for
the LCD Wiki ES3C35P, which has the same hardware as the FNK0104N (ST77922 screen and touch, ES8311
audio, same pins). It has English text and the wake word "Hi, ESP". XiaoZhi takes over the whole
board: no MicroPython, no `mpremote`, no project scripts while it is installed. Sound comes from
the onboard speaker; the AUX DAC is not used and can stay wired.

## 1. Get the image

It is not in git. If `firmware/xiaozhi_v2.6.1_lcdwiki-es3c35p/merged-binary.bin` is missing:

```
cd firmware
gh release download v2.6.1 -R 78/xiaozhi-esp32 -p v2.6.1_lcdwiki-es3c35p.zip --skip-existing
sha256sum v2.6.1_lcdwiki-es3c35p.zip
unzip -n v2.6.1_lcdwiki-es3c35p.zip merged-binary.bin -d xiaozhi_v2.6.1_lcdwiki-es3c35p
```

The zip's SHA-256 must be
`4d01079bfca6252ee0dde6c6647d1345dfb3c504fe17536da72af73513c6867f`, and `merged-binary.bin` is
10,164,289 bytes. For a newer release, compare with the digest GitHub publishes:
`gh api repos/78/xiaozhi-esp32/releases/tags/<tag> --jq '.assets[]|"\(.name) \(.digest)"'`.

## 2. Check what is on the board

`--erase-all` wipes the internal flash. With the board running normally on COM12, list its files
and compare them with the repo. Copy off anything that exists only on the board, and tell the user,
before going on. The SD card is not touched.

- From lvgl_micropython: `/audio_out.txt` is the MP3 player's saved output (`aux` or `speaker`).
- From MPOS: back up the prefs too. They include the WiFi password in plain text, so keep the
  backup outside the repo.

## 3. Download mode (the user has to do this)

**Hold BOOT, press and release RESET, then let go of BOOT.** The board moves from COM12 to
**COM11** (303a:1001). Wait for it:

```
for i in $(seq 1 90); do mpremote devs | grep -q COM11 && break; sleep 2; done; mpremote devs
```

If XiaoZhi is already on the board, this loop proves nothing: see "Leaving XiaoZhi".

## 4. Flash

```
python -m esptool --chip esp32s3 --port COM11 --baud 460800 --before no-reset --after watchdog-reset write-flash --erase-all 0x0 firmware/xiaozhi_v2.6.1_lcdwiki-es3c35p/merged-binary.bin
```

It takes a bit over a minute and should end with "Hash of data verified". `--erase-all` also clears
XiaoZhi's own WiFi settings when reflashing it over itself.

## 5. Check that it runs

The board **stays on COM11** while XiaoZhi runs, so the port list can't tell you whether it booted.
Read the serial log instead (115200 baud, DTR and RTS off). A running board prints a line like this
every 10 seconds:

```
I (21929) SystemInfo: free sram: 118215 minimal sram: 112175
```

There should be no `Guru Meditation`, `Backtrace` or repeated boot messages. Ask the user to
confirm the screen; if it is dark, have them press RESET.

## 6. Setup (the user does this)

1. **WiFi:** join the board's `Xiaozhi-...` hotspot from a phone, open `http://192.168.4.1` if the
   page doesn't open by itself, and pick a **2.4 GHz** network. The password is typed there. Never
   ask for it in chat.
2. **Account:** sign in at <https://xiaozhi.me>, choose Add Device and enter the 6-digit code the
   board shows. Setup guides say sign-up needs a mobile number and an SMS code. The device may
   still be listed there from an earlier install.
3. **Assistant:** set the language, voice and AI model in the console. Restart the board if a
   change doesn't show up.
4. **Talk:** say "Hi, ESP", or press BOOT briefly to start or stop a conversation.

Tell the user that their voice goes to XiaoZhi's servers during a conversation.

## Leaving XiaoZhi

Use `fnk0104n-lvgl-reflash` or `fnk0104n-mpos-reflash`, with two differences:

- **COM11 doesn't mean download mode.** XiaoZhi uses the ESP32-S3's built-in USB port, which has the
  same port and ID (303a:1001) as download mode. The skills' "wait for COM11" loop therefore passes
  at once. Have the user do BOOT+RESET and **say when it is done** before you flash. With
  `--before no-reset`, esptool can't connect unless the board really is in download mode.
- Skip their "list the files" step: there is no MicroPython filesystem to list. Only XiaoZhi's WiFi
  and settings are lost.

## If the screen or sound is wrong

Freenove publishes its own 3.5" build (XiaoZhi 1.7.6, also ST77922 + ES8311):
`Upload_Xiaozhi_Bin/3.5inch/bin/merged_output.bin` in
[Freenove_ESP32_S3_Display](https://github.com/Freenove/Freenove_ESP32_S3_Display). It is also
written at `0x0`. Not tried on this board.
