---
name: fnk0104n-lvgl-text
description: FNK0104N text sizing in LVGL - which fonts each firmware has (MicroPythonOS - Montserrat 8-28 + Unscii 8/16; old lvgl_micropython - only Montserrat 12/14/16), enlarging labels with a centered transform_scale, a fixed-width digit grid for changing numbers, and the stale-fragment invalidation gotcha. Load before sizing text or displaying changing numeric text.
---

# Fonts depend on the firmware

| Firmware | Fonts compiled in |
|---|---|
| MicroPythonOS (MPOS) image (what the board runs now; `mpos_apps/` apps) | `font_montserrat_8/10/12/14/16/18/20/24/28`, `font_unscii_8/16` |
| Old `lvgl_micropython` build (the standalone scripts such as `ntp_clock.py`) | `font_montserrat_12/14/16` only |

The MPOS list was read on the board on 2026-12-02 with
`[n for n in dir(lv) if n.startswith('font_')]`. Run that again after a firmware change
instead of assuming.

**On MPOS, use a native font, not scaling.** Pick the size with
`label.set_style_text_font(lv.font_montserrat_28, 0)`. This avoids both the soft look of
upscaled glyphs and the stale-fragment gotcha described below (`edu.ericm.weather` uses font 28
for its temperature for this reason). For changing numbers (clocks, counters), the monospace
`font_unscii_8/16` keeps digits from shifting, without the per-character grid below. Unscii is a
blocky pixel font, covers ASCII only, and has no `lv.SYMBOL.*` icons. Montserrat has ASCII, `°`
and the `lv.SYMBOL.*` icons, but no accented letters.

Everything below applies to the **old lvgl_micropython firmware**, or to text larger than 28 px
on MPOS.

# Text sizing: no larger fonts compiled in, scale labels instead

The old lvgl_micropython firmware's LVGL binding only has `font_montserrat_12/14/16` compiled in — confirmed by
grepping the WSL `lvgl_micropython` clone's `lv_mp.c` (same file/technique as CLAUDE.md's
binding quirks section) for `font_montserrat_[0-9]*`. Default label text is 14px. There is no larger
compiled-in font (e.g. `font_montserrat_28`) to switch to, and adding one means enabling
`LV_FONT_MONTSERRAT_28` in `lv_conf.h` and rebuilding firmware — not a loose-file change.

**To make label text bigger without a firmware rebuild**, apply a render-time scale
transform to the label instead of changing font:

```python
label.set_style_transform_pivot_x(lv.pct(50), 0)
label.set_style_transform_pivot_y(lv.pct(50), 0)
label.set_style_transform_scale(lv.SCALE_NONE * 2, 0)  # 2x; SCALE_NONE (256) = 1x
label.center()
```

The two pivot lines are required, not cosmetic: LVGL's default transform pivot is the
object's top-left corner (0, 0), so scaling without them grows the label away from wherever
`.center()` placed it (drifting toward bottom-right) instead of growing in place. Setting the
pivot to `lv.pct(50)` on both axes anchors the scale to the label's own center, confirmed
against `lv_obj_pos.c`'s pivot/transform handling (LVGL 9.4).

This upscales the already-rendered 14px glyphs rather than drawing from higher-resolution
ones, so text reads a bit softer than a native larger font would — acceptable for this
project's touch-target labels (used in `touch_led_colors.py`), but worth remembering if
crisper large text is ever needed, which would require the firmware-rebuild route instead.

**No monospace font is compiled in either** (only proportional `font_montserrat_12/14/16`;
LVGL ships genuine monospace bitmap fonts — `LV_FONT_UNSCII_8`/`LV_FONT_UNSCII_16` — but both
are disabled in `lv_conf.h`, so enabling one is a firmware rebuild, same class of change as a
larger font). This matters for anything that periodically re-renders changing numeric text
(a clock, a counter): Montserrat-14's glyph advance widths are **not** equal — read directly
from `lv_font_montserrat_14.c`'s glyph table (its `adv_w` field is 8.4 fixed-point, so real
pixel width = `adv_w / 16`) — e.g. `'1'` is 5px wide vs. 9px for `'0'`/`'4'`/`'6'`/`'8'`/`'9'`.
A single auto-fit label re-centers its whole string on every `set_text()`, so digits visibly
shift horizontally whenever a digit's value changes. Without a firmware rebuild, the fix is a
**fixed-width character grid**: one `lv.label` per character position, laid out once in a
fixed-pitch row (each character's own center pinned via `align(lv.ALIGN.CENTER, dx, dy)`,
never repositioned again — only `set_text()` on each single-character label changes
thereafter), still using the pivot+scale trick above per character instead of per whole
string. `ntp_clock.py`'s `_make_char_row`/`_set_row_text` implement this; see there for the
measured per-glyph cell widths. (`set_style_text_letter_space` was checked and ruled out first
— confirmed in `lv_mp.c` that it only adds a constant gap on top of each glyph's own advance
width, which can't produce true monospacing.)

This combination — a `transform_scale`-enlarged label whose *text content* (not its
transform) changes periodically — also surfaced a separate LVGL invalidation gotcha: a stale
fragment of an earlier, differently-sized/positioned render can stay on screen indefinitely,
since `set_text()` only invalidates the label's *current* box, never the union with wherever a
prior render sat. `ntp_clock.py` works around this with an unconditional `screen.invalidate()`
every tick rather than relying on any label's own dirty-rect tracking — see the `fnk0104n-landscape`
skill for the full story (it was originally mistaken for a display-driver
bug).
