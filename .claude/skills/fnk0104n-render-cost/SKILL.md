---
name: fnk0104n-render-cost
description: FNK0104N LVGL render-cost measurements and rules for writing to the panel directly (viper into a DMA buffer, tx_color, 8 px alignment, native RGB565, in-place byte swap, buffer slicing, spreading writes across ticks). Load before writing an animated, direct-draw, or combined audio+UI script.
---

# Combining audio with the display/touch stack (`voice_recorder.py`)

`voice_recorder.py` is the first script to run audio and LVGL/touch in one process. These
things surfaced on hardware that apply to any future combined script (e.g. a music player UI):

Audio-only gotchas (codec, I2S, mic, SD card, WiFi with the mic) are in the `fnk0104n-audio`
skill: load it before writing or debugging any audio code.

- **Render cost decides whether audio keeps up** (measured for `sound_meter.py`, 2026-10-30,
  by timing `lv.task_handler()` with each widget alone, at a 10 Hz UI rate). Continuous I2S RX
  plus per-frame analysis costs ~84ms of CPU per second. An `lv.chart` in `SHIFT` update mode
  redraws the whole chart for every point: ~58ms per redraw at 220x340, or ~580ms/s. With the
  rest of the UI, that saturated the CPU and the I2S callbacks fell behind, so only 10-17 of
  21.5 frames/s arrived. This showed up as dropped audio, not as watchdog stalls. `CIRCULAR`
  mode only redraws around the new point (~70ms/s). A 2x `transform_scale` label costs ~22ms
  per text change, whatever the size of the box it sits in; an unscaled one is nearly free.
  Budget these before adding a busy widget to an audio script.
- **LVGL itself is too slow for animation across many small areas** (measured 2026-10-31 for
  `spectrum_analyzer.py` by timing `lv.refr_now()`). Each dirty area costs ~3ms, however small:
  1 area of 8x8 took 3.4ms, 32 of them took 111ms. Drawing costs ~1us per pixel: a 256x340 area
  took 110ms, of which the flush was 21ms. 32 animated `lv.obj` bars cut the audio to 4-9 of
  21.5 frames/s, and once hung the board so hard it needed a RESET press (no serial at all). The
  fix: draw the animated region yourself (viper, into an `allocate_framebuffer(SPIRAM|DMA)`
  buffer) and send it with the same synchronous `register_callback(None)` /
  `_set_memory_location` / `tx_color` sequence as `ST77922Landscape._flush_cb`, from an LVGL
  timer (LVGL has finished its own flushes by then). Leave LVGL just the static parts. Two
  rules: keep the window 8 px column aligned (the INVALIDATE_AREA rounding doesn't apply to
  direct writes), and write **native** RGB565, because the bus applies `rgb565_byte_swap` to
  `tx_color()` data itself. Pre-swapped colors came out byte-reversed (0x101010 grey showed
  as purple). That swap happens **in place in your buffer**, so never send the same buffer
  twice without redrawing it: `rainbow_fade.py` filled one 40-row band and sent it 12 times,
  and every other band on screen came out byte-swapped (2026-11-02).
  `tx_color()` also sends **the whole buffer it is given**, whatever the window size. To send
  fewer rows than the buffer holds, pass `memoryview(buf)[:rows * 640]`, as
  `ST77922Landscape._flush_cb` and `galton_board.py` do. Measured on hardware (2026-11-16): a
  1-row send cost 2.9ms when given the full 40-row buffer, and 0.7ms when given a 1-row slice.
  The extra rows should also wrap around inside the window and overwrite it with stale data
  from the end of the buffer (inferred from how RAMWR windows work, not seen on screen).
- **Long synchronous panel writes starve I2S output, even with CPU to spare** (measured
  2026-11-02 for `rainbow_fade.py`). Painting the full screen in one go (12 synchronous 40-row
  `tx_color()` bands, ~39ms of busy-waiting) let a generated tone's TX callbacks fall from the
  43/s it needs to 20/s, heard as static. That happened even at 10 repaints/s with ~40% of the
  CPU idle, and with no stalls, so this isn't the dropped-callback problem described in the `fnk0104n-audio` skill. The
  hardware was simply running out of audio. 1-4 bands per LVGL tick held a steady 43/s, so
  spread big direct writes across ticks.
