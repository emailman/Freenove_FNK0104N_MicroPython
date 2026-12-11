---
name: fnk0104n-audio
description: FNK0104N audio gotchas, measured on hardware - ES8311 codec, I2S playback/recording, on-device MP3 decoding (mp3 module, mp3player.py), MPOS playback (right channel lost, 6 dB volume steps, levelling quiet albums), mic, speaker amp, machine.SDCard, WiFi with the mic. Load before writing or debugging any code that uses audio or the SD card.
---

# FNK0104N audio and SD card

Moved out of CLAUDE.md (2026-11-16) so it loads only for audio work. The
direct-draw rendering rules that also affect audio scripts stay in CLAUDE.md.

## `machine.SDCard` has a non-standard, project-specific constructor

Don't trust upstream MicroPython's `machine.SDCard` docs, or the file at
`lib/micropython/ports/esp32/machine_sdcard.c` in the WSL `lvgl_micropython` clone, for this
project's firmware — **`lvgl_micropython`'s build overlays its own replacement file,
`micropy_updates/esp32/machine_sdcard.c`, on top of the upstream one**, and that overlay has a
different constructor signature. This cost real debugging time (`music_player.py`'s SD/MMC
mount call, working from the upstream file's kwargs, failed twice with different errors before
the overlay file turned up — `micropy_updates/` also holds a similarly-overlaid
`machine_hw_spi.c`, worth checking first for the same reason if `machine.SPI`/`SPI.Bus`
behavior ever looks off from upstream docs too).

The overlay's SD/MMC-mode (`slot=0/1`) kwargs, confirmed by reading that file directly: `slot`,
`width`, `clk` (**not** `sck`), `cmd`, `data_pins` (**not** `data`) — all plain ints, with
`data_pins` a tuple of ints (`mp_obj_get_int()` directly, not `machine_pin_get_id()`, so
`machine.Pin` objects don't work here — pass raw GPIO numbers). `cd`/`wp` also exist as ints
(`-1` = unused). SPI mode (`spi_bus=` + `cs=`) takes an already-constructed `SPI.Bus` object
(this project's own custom SPI class, same one `hello_world_display.py` uses for the display's
QSPI bus) rather than raw `sck`/`mosi`/`miso` pins like upstream's SPI-mode `machine.SDCard`
does. `machine.I2C`/`machine.I2S` are **not** overlaid — those remain the unmodified upstream
implementations (which accept either a `Pin` object or a raw int for pin arguments).

## `machine.I2S` has no MCLK (`mck=`) support on this firmware — and the PWM workaround for it didn't hold up

Confirmed by reading `lib/micropython/ports/esp32/machine_i2s.c` in the WSL `lvgl_micropython`
clone directly (not overlaid — see above — this is genuinely the file this firmware is built
from): it only recognizes `sck`/`ws`/`sd`, no `mck`. Easy to get backwards, because MicroPython
*does* have `mck=` support for `machine.I2S` — just not on the ESP32 port specifically. Other
ports (rp2, stm32, mimxrt) share a generic `extmod/machine_i2s.c` that has it;
`mpconfigport.h`'s `MICROPY_PY_MACHINE_I2S_INCLUDEFILE` points the ESP32 port at its own
`ports/esp32/machine_i2s.c` instead, which predates/lacks that addition.

The first fix tried was generating the ES8311's MCLK in software via `machine.PWM`
(`freq=sample_rate*256`), matching what the community driver `es8311.py` was ported from does
on boards with the same limitation. **This did not work reliably on hardware**: real audio
played for a few seconds, then permanently cut out with zero software-visible error —
confirmed (by wrapping the WAV player's I2S IRQ callback with a counter) that the SD-card
reads and I2S non-blocking writes kept running correctly and continuously the entire time, so
the failure was downstream of all of that, consistent with the codec's PLL briefly locking
onto the synthesized clock and then losing lock.

**Fix confirmed on hardware (2026-09-08): don't use MCLK at all.** The ES8311 has a documented alternate mode where it
derives its internal clock from BCLK (the I2S bit clock — a real, ESP32-hardware-generated
clock, not synthesized) instead of a dedicated MCLK line — register `0x01` bit 7 (`MCLK_SEL`:
0 = MCLK pin, 1 = BCLK). Confirmed against Espressif's own official driver
(`espressif/esp-bsp`, `components/es8311/es8311.c`, fetched directly rather than trusting a
paraphrase) for the exact clock-coefficient math. For this project's fixed case
(44100Hz/16-bit, what `mp3_to_wav.py` produces), that driver's `coeff_div[]` table turned up a
convenient fact: BCLK-source mode and the old 256×-ratio MCLK-pin mode need *identical*
clock-manager register values (0x03–0x08) at 44100Hz — only two registers actually differ:
`0x01` (`0x3F`→`0xBF`, the mode-select bit above) and `0x02` (`0x00`→`0x18`, a pre-multiplier
compensating for BCLK being 1/8th the frequency the old table assumed). See `es8311.py` for
the corrected table and full writeup. This eliminates the PWM/MCLK pin entirely — GPIO17
(Freenove's documented `I2S_MCK` pin) goes unused by this driver as a result.

One caveat worth remembering if a different sample rate is ever needed: Espressif's
`coeff_div[]` table only tabulates a handful of specific MCLK/rate pairs, not every possible
ratio for every rate — BCLK-as-source mode only has a matching table row where `rate × 32`
happens to be one of those tabulated values (44100Hz's is, luckily). A real multi-rate player
would need to either look up/recompute the right row per file, or resample everything to
44100Hz ahead of time (via `mp3_to_wav.py`) to sidestep the issue. `mp3player.py` refuses
non-44100Hz MP3s for this reason.

Switching to BCLK-as-source made things *worse* at first (total silence, not even the old
PWM version's brief burst) — because BCLK-as-source means the codec has to lock onto BCLK,
and `music_player.py`'s `play()` was configuring the codec (`ES8311.power_on()`) **before**
`WavPlayer.play()` ever created the I2S channel and started BCLK actually toggling. There was
nothing for the codec to derive a clock from yet. Fixed by reordering `play()`: start I2S
first (`WavPlayer.play()`), then power on the codec. Obvious in hindsight, but easy to get
backwards when porting code that assumed an always-present external MCLK, which doesn't have
this ordering dependency the same way.

With the clock/sequencing fixes above all correctly applied, playback was *still* silent —
because a separate, unrelated bug was stacked on top of all of it: `music_player.py`'s speaker
amp enable pin (GPIO1) was being driven the wrong polarity. docs.freenove.com never documented
which level enables the amp, so it was guessed active-high; on-hardware testing (isolating the
amp-enable pin with a synthetic tone generated directly over I2S, bypassing SD/WAV entirely,
so the codec's byte-perfect I2C register writes and healthy I2S pipeline could be trusted and
GPIO1 treated as the only remaining variable) showed it's actually active-LOW. This alone was
enough to fully explain an earlier round of "codec config verified byte-perfect, I2S pipeline
verified healthy, still total silence" debugging that had otherwise pointed toward a downstream
amp hardware fault — the amp was simply being told to stay off the whole time. Worth
remembering if silent/no-output symptoms come up again here: don't assume a hardware fault
before double-checking enable-pin polarity assumptions sourced from docs.freenove.com, since at
least one of them (this one) was wrong.

## Combining audio with the display/touch stack (`voice_recorder.py`)

- **One I2C host 0 for both codec and touch.** They share pins 39/38, and host 0 can't be
  opened twice. Pass the touch driver's `i2c.I2C.Bus` straight to `ES8311(...)` — it wraps
  `machine.I2C` and has the same `writeto_mem()` the codec driver uses.
- **Non-blocking I2S callbacks get silently dropped.** `machine.I2S` IRQ callbacks go through
  `micropython.schedule()`, whose queue is shared with LVGL's task handler and touch polling.
  When it's full, the completion callback is lost and the transfer chain just stops — no
  exception (playback stuck at position 0). `voice_recorder.py` needed 5 watchdog restarts
  across a handful of touch-driven record/play runs, so this is common, not a rare edge case.
  Its fix: the 100ms LVGL UI timer re-invokes the callback if audio has made no progress for
  500ms. Also keep LVGL redraws small (no full-screen `invalidate()` every tick) and I2S
  buffers generous (`ibuf=40000`). Before either of those, a 10s recording took ~40s.
- **Touch polling puts clicks into the mic.** Every LVGL touch read is I2C traffic on the bus
  shared with the codec, and it couples into the mic input. Measured on a silent recording: a
  ~0.5ms click every ~33ms (the indev read period), peaking ~750 raw — only ~9dB below
  speech, so no noise gate can separate them, and heard as "static" after normalization.
  With `touch._indev_drv.enable(False)` for the duration of the recording: zero clicks, peak
  162. `voice_recorder.py` pauses touch while recording for this reason.
- **Mic path:** `ES8311.enable_mic()`. Note that `_POWER_UP`'s `0x0A=0x4C` mutes the ADC's
  serial output (bit 6) — fine for playback, and `enable_mic()` clears it. Raw speech at
  36dB mic gain only peaks at ~2400/32767, so recordings are normalized in software (viper)
  instead of adding more analog gain.
- **Post-processing chain** (`_process()`, run once after each recording): one-pole 100Hz
  high-pass + Butterworth 4kHz low-pass biquad, then a 10ms-window noise gate (-12dB floor,
  200ms hold, one window of look-ahead, linear gain ramps), then normalization. It's all
  integer math in `@micropython.viper` (the filter in Q13/Q15 fixed point) — the full
  441k-sample pass takes ~1s. Two things to know if you edit it: viper functions take at most
  4 arguments, which is why coefficients are passed as an `array("i")`; and the gate
  threshold (200 raw) was calibrated against a silent, filtered recording whose 10ms window
  peaks never exceeded 98. Re-measure if `MIC_GAIN` or the filter cutoffs change. Once touch
  polling was paused, the gate helped; before that it couldn't have, as explained above.
- **Processing and saving are deferred to the LVGL timer.** `_rx_cb` only sets a
  `PROCESSING` state. The UI timer runs `_process()` on the tick *after* "Processing..." has
  been drawn, then does the same for `SAVING` / `_save()`. Each step blocks for ~1s (processing)
  or ~2.6s (the SD write of 882KB). Running them directly in the I2S callback would freeze the
  UI with a stale status line. The SD card is mounted with the same `machine.SDCard` call as
  `music_player.py` (see the SDCard section above), after display init, and it coexists with
  the QSPI display and I2S without problems.
- **WiFi for timestamps, then off.** Recordings are named from one WiFi+NTP sync at startup
  (`local_time.py`, done after display/touch init like any other late import). Confirmed on
  hardware that this coexists with the display/touch stack. **WiFi must be shut down with
  `wlan.disconnect()` before `wlan.active(False)`.** With `active(False)` alone, the mic
  recorded only its noise floor for the rest of the session: 100ms-window peaks had a median
  of 91 while someone was talking, versus ~360 with no WiFi at all. Playback was unaffected,
  which made this look like a playback bug at first (the recordings "played silently"). The
  cause is unknown; the disconnect-first fix was confirmed on hardware. The first NTP attempt
  often fails with `OSError(116)` (a timeout) right after connecting, so keep the retries.
- **Playback streams from SD.** PLAY opens a file picker, and the chosen file is read
  `CHUNK` bytes at a time inside `_tx_cb`, so the same stall watchdog covers it. Songs don't
  fit in the 882KB record buffer. Only 44100Hz/16-bit PCM is accepted (`_open_wav()` walks the
  RIFF chunks). Stereo is fine, because std-mode BCLK is the same for mono and stereo. The
  picker is deleted with `delete_async()`, since it's closed from an event callback of one of
  its own children.
- **SD writes can fail silently.** Seen on hardware (2026-09-26): the card got into a state
  where every write, even a 5-byte file from a clean boot with nothing else running, returned
  the full byte count from `write()`, raised nothing on `close()`, and left a 0-byte file.
  Directory changes (creating and deleting files) still worked, and so did reads. Windows
  `chkdsk` found no errors, and after the card was re-inserted, writes worked again. The cause
  is unknown. Don't trust `write()`'s return value for anything important: `_save()` checks
  `os.stat()` afterwards, reports "Save failed" if the size is wrong, and the picker offers the
  RAM copy as "(unsaved) last recording".
- **Second form, seen 2026-12-03: files of the right size, full of garbage.** A file copied
  on the board (SD to SD, for testing `mp3_player_ui.py`) played with skips. Its size matched
  the original, but its SHA-256 didn't. A pattern-write test from a clean boot (nothing but
  the SD card mounted) gave the same result: about 200 of every 256 sectors read back as
  random-looking data, different on each run, whether written 512 bytes or 32 KB at a time.
  Reads were correct: the original file matched the PC's copy. `_save()`'s size check
  would not catch this. Anything the board writes that matters needs a read-back compare.


## On-device MP3 decoding (`mp3` module, `mp3player.py`)

Added 2026-12-02. `firmware/lvgl_micropy_mp3_2026-12-02.bin` has an `mp3` C module: a small
wrapper (`firmware_mods/mp3/modmp3.c`) around the Helix fixed-point decoder
(chmorgan/libhelix-mp3 `f4430799`, not committed; RPSL license). MicroPythonOS and the older
image don't have it. `mp3player.py` is a WavPlayer-compatible player on top of it.

- **The decoder's state is on the MicroPython heap (PSRAM).** `mp3_buffers.c` compiles Helix's
  `buffers.c` with `malloc`/`free` mapped to `m_malloc`/`m_free`. Plain `malloc()` would take
  ~30 KB of the internal RAM the display's DMA setup needs. The GC frees it with the object.
- **Measured decode cost** (from SD, 240 MHz): 320 kbps stereo (`demo2.mp3`) averages 16.3 ms
  per 26.1 ms frame (worst 22.3); 256 kbps mono 9.4 ms. So ~63% of one core at worst.
- **Decode two frames per I2S callback, not one.** While the main program is in
  `time.sleep()`, `mp_sched_schedule` callbacks only run on the next 10 ms FreeRTOS tick. With
  one frame per callback, callbacks came exactly 30 ms apart for 26.1 ms of audio, so playback
  ran at 88% speed (it fell 3 s behind in 30 s, with no errors to show for it). Two frames per
  callback: ~33 ms of work per 52 ms of audio, and `demo2.mp3` (121.2 s) played in 120.8 s,
  sounding clean. To check a player keeps up, compare frames decoded against wall time.
- **`MP3Decode` quirks the wrapper handles:** `ERR_MP3_INDATA_UNDERFLOW` means "read more"
  (returned as consumed 0); `ERR_MP3_MAINDATA_UNDERFLOW` is normal for the first frames
  (consumed, no samples); other errors raise `OSError`, and the player skips a byte and calls
  `find_sync()`. One such error at the end of `demo2.mp3` is probably its trailing tag, not
  checked.
- **ID3v2 tags are skipped by parsing their header**, not by searching for a sync word (album
  art can contain false syncs). `demo2.mp3` has a 378 KB tag.
- **Flashing that image erases the board's filesystem** (`--erase-all`), so copy the loose
  `.py` files back afterwards.


## MPOS playback: mono speaker, software volume, quiet albums (`edu.ericm.mp3player`)

Found 2026-12-10 while porting the MP3 player to MicroPythonOS 0.23.0. See
`mpos_apps/edu.ericm.mp3player/downmix.py`.

- **MPOS's players lose the right channel on this board.** The ES8311 plays only the left I2S
  slot, and MPOS's `WAVStream`/`MP3Stream` send stereo as is, with no downmix option. A
  left-tone/right-tone WAV played only the left tone (checked by ear). The fix in `downmix.py`
  subclasses the stream: `_open_or_reuse_i2s()` opens mono I2S and wraps the I2S object in a
  writer that averages L+R in viper. `_teardown_i2s()` puts the real object back first, so
  MPOS's warm-output reuse still works.
- **MPOS's software volume is a right shift, so it has only 6 dB steps.**
  `WAVStream._VOLUME_TO_SHIFT` maps 100 to shift 0, 50-99 to shift 1 (all the same -6 dB),
  25-49 to shift 2, and so on; `MP3Stream` passes the shift to `mp3dec`'s `decode_into()`. The
  user reported the volume buttons "had very little effect". The shift also can't make a file
  louder than it was mastered. The board's `on_open` hook holds the codec at 0 dB
  (`CODEC_VOLUME = 75` in `mpos/board/freenove_fnk0104n.py`), so all volume is software.
- **Fix: run the base stream at volume 100 and multiply in the writer.** A Q12 fixed-point
  gain (`(sample * gain) >> 12`, clipped to int16) in the same viper loop as the downmix:
  0.4 dB per volume step (100 = 0 dB, 50 = -20 dB), times a per-track gain. Override
  `set_volume()` so it changes the writer's gain while playing. Cost: none measurable; a
  320 kbps stereo track still played at speed 1.000. Mono files need the writer too, for the
  gain.
- **Some albums are mastered ~10 dB quieter. Level them from their tags.** "Dirdy Birdies Jug
  Band, The / Endangered Species" measured -24.5 dBFS RMS against -12 to -18 for the other
  albums on the card. It is near-mono, so it was not L+R phase cancellation. Windows Media
  Player writes ID3v2 `PRIV` frames `PeakValue` and `AverageLevel` (owner string, a null, then
  a 4-byte little-endian int on the 16-bit sample scale). `AverageLevel` matched the RMS
  measured on the decoded audio (1915 vs 1951, 5755 vs 5850). The app boosts quiet tracks
  toward RMS 5000: never past 32767/PeakValue, never more than x4, and loud tracks are never
  cut, so volume 100 stays as loud as before. It also reads ReplayGain `TXXX`
  `replaygain_track_gain`/`_peak`, untested because no file on the card has them. The user
  confirmed by ear that the levels sound even. Reading the tags for all 333 files on the card
  took 4.8 s (~14 ms per file).
- **To measure a file's level on the board,** decode a few seconds with
  `mp3dec.Decoder().decode_into(data, out, 0)` and sum squares in viper. Shift each square
  right (by 18) before adding it: 32-bit sums of loud music overflow within seconds, which first
  showed up as nonsense like a loud track at -110 dB.
- **MPOS's MP3 seek is slow:** it walks frame headers from the file start in Python; seeking to
  248 s took ~30 s.
