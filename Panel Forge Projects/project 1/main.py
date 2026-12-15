# Configure your display, input devices and LVGL event loop before creating UI.
# See README.md. Retain display/input/event-loop references for their lifetime.
import lvgl as lv
import ui


def start():
    # The binding initializes LVGL on import; board code creates the display.
    if lv.display_get_default() is None:
        raise RuntimeError("Initialize your LVGL display and event loop before main.start()")
    return ui.create()


# In your board's startup module, after initializing display/input/event loop:
# app = start()
# app.set_variable("temperature", 21)
# widget = app.get_object(0, 1)
