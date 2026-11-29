---
name: fnk0104n-landscape
description: History and hardware findings behind ST77922Landscape (landscape mode on the FNK0104N's ST77922 panel) - rotation speed, the narrow-CASET window failure, staging buffer, ghosting, in-place byte swap. Load before changing ST77922Landscape or writing a landscape script.
---

# FNK0104N landscape support

Moved out of CLAUDE.md (2026-11-16) so it loads only for landscape work.

## Landscape support (`ST77922Landscape`) — a real panel limitation, not a software bug

`ST77922Landscape` presents LVGL a logical 480x320 canvas and remaps every flush by hand onto
the physical, still-portrait-native 320x480 panel (MADCTL is never touched — see its class
docstring for why neither hardware rotation nor LVGL's own software-rotation path
(`LV_DRAW_TRANSFORM_USE_MATRIX=0`) are usable here). Getting this working on real hardware
took three separate, stacked fixes — worth knowing about before touching this class again:

- **The naive per-chunk rotation loop was catastrophically slow: ~8 seconds per chunk**,
  measured directly on hardware (not estimated) — a plain-Python loop doing a 2-byte
  `memoryview` slice-copy per pixel, ~12,480 iterations for one 480x26 chunk. A full-screen
  redraw (13+ chunks) took well over a minute, and `ntp_clock.py`'s once-a-second refresh timer
  was re-running that cost every second, forever — also the real explanation for a separately
  -observed "REPL becomes fully unresponsive" symptom. **Fixed with `@micropython.viper`**
  (confirmed this firmware build supports both `@micropython.viper` and `@micropython.native`
  — tested directly on hardware, not assumed): rewriting the same index arithmetic as a
  `ptr16`-typed pointer-indexing viper function instead of `memoryview` slice objects measured
  **~2200x faster (3.6ms vs. 8.0s for the same chunk)**, confirmed byte-identical output
  against the old loop. See `_rotate_chunk_rgb565` in `st77922.py`. (Also confirmed on hardware
  while chasing this: MicroPython's `array`/`bytearray`/`memoryview` here only support
  `step=1` slicing — no vectorized strided-copy trick was ever on the table.)
- **This specific ST77922 panel cannot handle a narrow-CASET/full-RASET window write, under
  any tested condition** — this is the real explanation for what looked like generic visual
  "corruption" (green background instead of black, garbled text) for a long stretch of this
  feature's development. Isolated via a series of throwaway hardware-only diagnostic scripts
  that stripped away LVGL, rotation math, and Python entirely: a *single*, isolated, all-black
  narrow-CASET(≤`BUFFER_ROWS`px)/full-RASET(0-479) write — the very first QSPI content write
  after `display.init()`, nothing sent before it — renders green with random noise instead of
  black. Repeating it, synchronizing every write so each DMA transfer completes before the
  next begins, and substituting RAMWR for RAMWRC all made no difference — still green. A
  full-CASET/narrow-RASET write (portrait mode's shape) of the identical color is always clean.
  This rules out rotation math, buffer lifetime, timing/races, and command semantics — it's
  this specific window shape, full stop, that the panel's controller cannot handle, for reasons
  no amount of software-level testing without a logic analyzer could pin down further.
  Landscape's row-based LVGL chunking combined with a 90-degree rotation architecturally forces
  exactly this window shape for any naive per-chunk send (chunked logical rows always span the
  full logical width, which becomes the full physical Y range after rotation, while the
  chunked logical dimension becomes the narrow physical X range) — so the fix works around it
  rather than solving it: `_flush_cb` now blits each chunk's rotated pixels into a persistent,
  full-panel-sized (320x480x2 byte, PSRAM+DMA) staging framebuffer instead of sending anything
  to hardware, and only on `flush_is_last()` does it write to the panel for real — by
  re-slicing the *complete* accumulated image into 40-row, full-CASET/narrow-RASET bands
  (matching portrait mode's own proven-safe chunk size exactly) and sending those,
  synchronously. Never send a narrow-CASET/full-RASET window to this panel again.
  **Refined 2026-10-30 (see "Write windows must be 8-pixel column aligned" in CLAUDE.md):** the real
  rule appears to be column alignment, not narrowness or height. Landscape's narrow windows
  were chunk-height wide (e.g. 26px), which is not a multiple of 8. That would explain the
  failure, but landscape itself hasn't been re-tested with aligned windows.
- **A stale-text "ghosting" bug**, found only after the two fixes above (a full redraw is fast
  enough now that this could actually be observed cleanly): `ntp_clock.py`'s per-second
  `set_text()` on a `transform_scale`-enlarged label only invalidates that label's *current*
  box, never the union with wherever an earlier, differently-sized/positioned render happened
  to sit — so a stale fragment of the very first render stayed on screen indefinitely. Likely
  an LVGL invalidation-vs-`transform_scale` interaction (see "Text sizing" in CLAUDE.md), not anything
  in `ST77922Landscape` itself. Fixed pragmatically in `ntp_clock.py` with an unconditional
  `screen.invalidate()` every tick rather than root-causing the LVGL interaction further —
  cheap now that a full redraw is ~100ms instead of 60+ seconds.
- **The staging buffer was being byte-swapped in place** (fixed 2026-11-09, while porting
  landscape to MicroPythonOS). The bus swaps `tx_color()` data in place (see "Combining audio"
  in CLAUDE.md), and `_flush_cb` used to send straight from the persistent staging buffer. Every area
  that wasn't redrawn before the next send then went out swapped twice, so its colors flipped
  between redraws. `ntp_clock.py` hid this by redrawing the whole screen every tick. This is the
  likely cause of `touch_keyboard_demo_landscape.py`'s unexplained "green flash". `_flush_cb`
  now copies each band into `frame_buffer1` first (LVGL is done with it by the last flush, and
  a third `allocate_framebuffer()` fails because the bus only tracks two). It also sends only the
  physical rows the redraw touched, instead of all 480.

