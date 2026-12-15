# Generated MicroPython LVGL UI

These sources use the official LVGL MicroPython binding:
https://github.com/lvgl/lv_binding_micropython

The exporter targets the binding's LVGL **9.3.0**, submodule revision
`c033a98afddd65aaafeebea625382a94020fe4a7`. Use the binding's LVGL submodule,
not the editor's LVGL 9.6. There is no second LVGL source copy in this export.
The binding source revision is recorded in `export-manifest.json`.

```sh
git clone https://github.com/lvgl/lv_binding_micropython.git
git -C lv_binding_micropython checkout 032dda4b7e8419702a4b9c4c8748a4d85d51be61
git -C lv_binding_micropython submodule update --init --recursive
```

## Firmware and configuration

The upstream quick-start firmware project is https://github.com/lvgl/lv_micropython.
Follow that project's instructions for your MicroPython port and board. The
binding can also be integrated into an existing MicroPython build using its
`micropython.cmake`/`micropython.mk`; initialize its LVGL and parser submodules.
Consult the binding's README for the firmware build and supported drivers.
Standard MicroPython firmware without `import lvgl` support cannot run this UI.

Merge `lv_conf.defaults.h` into the binding's configuration before rebuilding the
firmware. Preserve upstream's MicroPython GC/allocator settings. The file lists
only the UI's widget/layout/font requirements; board and display-driver settings
remain the application's responsibility. Rebuilding the binding regenerates its
Python API for enabled modules. The export itself needs no C/C++ or Protobuf.

## Upload and run

Copy `ui.py`, `ui.json`, `uicreator_lvgl.py` and the complete `assets/` directory
to the board (for example with MicroPython's `mpremote fs cp`). `main.py` is a
startup example, not a panel driver. Do not replace a working board startup
module without integrating its display initialization.

After initializing LVGL, your display/input drivers and the LVGL event loop:

```python
import ui
app = ui.create()
app.set_variable("temperature", 21)  # Use a variable defined by your project.
value = app.get_variable("temperature")
widget = app.get_object(0, 1)       # (screen index, authored widget ID)
app.show_screen(0)
```

Retain `app` and the display/input/event-loop objects. All UI calls run on the
same MicroPython/LVGL thread. The pinned binding initializes LVGL on import.
For its Unix SDL build, configure `lv.sdl_window_create(width, height)`, input devices and
`lv_utils.event_loop()` first. Embedded display pins and bus settings are
configured by your chosen upstream driver. The UI does not create a display or
start a duplicate timer/event loop.

`app.deinit()` releases generated screens, timers and Python asset references;
call it before deleting the display. Re-exporting replaces generated files.
The runtime uses standard MicroPython array and json/ujson modules. LVGL stores
custom keyboard layouts globally by mode, so their latest backing buffers stay
cached per mode after deinit; live UIs retain borrowed layout snapshots.
Keep application code outside this directory. `ui.json` contains only runtime
project records, not editor sessions, saved build targets or source paths.

## Supported features and limits

Native LVGL 9.3 widgets, layout/style data, screen navigation, variables,
multiple widget bindings and authored interaction actions use Python APIs.
Radio Group, Checkbox, Checkbox nested in Label, Date Picker, Time Picker and Menu use native
LVGL Python composites. Date Picker uses a compact button matrix and a popup
created only on first use, with selectable first weekday, month navigation,
Gregorian leap dates, optional date limits and ISO-backed display formatting.
Time Picker displays the selected time in a compact field. Clicking it creates
a wheel popup with hours/minutes and AM/PM in 12-hour mode. Done commits one
VALUE_CHANGED event; Cancel, Escape and outside clicks discard the draft.
Closed pickers have no popup or wheel allocation. Values use canonical 24-hour
HH:mm with selectable minute intervals. Use `get_time_picker_time`,
`get_time_picker_display_text`, `set_time_picker_time`, `set_time_picker_options`,
`open_time_picker`, `close_time_picker` and `confirm_time_picker`. External
setters validate before mutation, close any draft and stay silent. No RTC or
timer is required.
Menu supports nested pages, disabled items and a Back button. Read or set their
values with `get_advanced_value(widget)` and `set_advanced_value(widget, value)`;
use `get_advanced_part(widget, name)` for named native parts. Their root emits
VALUE_CHANGED for user edits. Values also support the normal variable bindings.
`open_date_picker(widget)` and `close_date_picker(widget)` control the popup.
Clock supports 12/24-hour local time with an optional ISO date on a second line.
It updates immediately and every 30 seconds using the device's `time.localtime()`;
firmware must configure its RTC/system clock and timezone. Use
`set_clock_format(widget, use_24_hour, show_date)` and `refresh_clock(widget)`
for application changes. Clock timers are retained by the UI and released when
the clock is deleted or `app.deinit()` runs. Current time is not authored data.
Clocks inherit the current font by default. Use compact font is optional and
adds a 16-glyph binary font plus its licence, shared by compact clocks in this
UI. Its byte buffer and loaded font remain alive until labels are deleted and
`app.deinit()` releases them. Enabling compact mode at runtime needs an asset
included by an authored compact clock; disabling it restores font inheritance.

Compact MicroPython clocks require `LV_USE_FS_MEMFS=1` and the public
`binfont_create_from_buffer` / `binfont_destroy` functions in the generated
binding. The pinned upstream generator preprocesses private headers and may
omit these public font functions. Include the exported `clock_font_binding.h`
while generating that binding. On the Unix Make port this uses the standard
`LV_CFLAGS="-include /absolute/path/clock_font_binding.h"` option. This exposes
the existing LVGL API and does not require a custom widget extension. Check the
manifest's `requiredBindingFunctions` and preserve the normal board setup. A
firmware without these functions reports a clear capability error when loading
a compact clock. Ordinary clocks need no binary-font loader or extra asset.
C/C++ variable symbols are authoring hints; update the corresponding variable
with `set_variable` from application Python. PNG/JPEG/GIF files are decoded at
export; deduplicated raw pixel files require no device-side image codec.
Animated frames use one LVGL timer and retain their backing buffers. Budget
MicroPython heap for objects, pixel data and configured variable histories.

Barcode and QR widgets are baked to image assets with the editor's encoder.
Their exact content, colors, quiet zone and orientation are preserved, and no
native barcode/QR binding is required. Change their data in the editor and
re-export to regenerate the bitmap.

Advanced Keyboard, Value spinner and Layer view custom C++ widgets require C or
Protobuf export. Custom bitmap fonts need a native binding extension; select a
built-in font for this export. The pinned binding does not expose the Spinner
class; use an Arc or native C/Protobuf output for that widget. Unsupported
nondefault LVGL 9.6 styles/flags and
complex gradients are rejected during preflight, before writing output files.
Authored focus `tabIndex` and custom calendar month titles also need native
application integration and are rejected. Message-box close buttons hide the
owned dialog so its registered object/variable references remain valid until
`app.deinit()`.
The runtime checks enabled widget/method capabilities rather than silently
substituting another widget. Hardware display/touch operation is not tested by
a successful source export.
