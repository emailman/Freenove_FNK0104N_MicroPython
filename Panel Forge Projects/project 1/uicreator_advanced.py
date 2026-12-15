"""Native LVGL composites for UI Creator's advanced form and menu controls.

No native extension is required. Callback and button-map storage is retained by
the owning UI, and all methods run on the LVGL thread.
"""
import lvgl as lv
from array import array


def _flag(obj, flag, value):
    obj.add_flag(flag) if value else obj.remove_flag(flag)


def _state(obj, flag, value):
    obj.add_state(flag) if value else obj.remove_state(flag)


def _date(value):
    if not isinstance(value, str) or len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError("Dates must use yyyy-mm-dd")
    try:
        year, month, day = int(value[:4]), int(value[5:7]), int(value[8:])
    except ValueError:
        raise ValueError("Invalid date")
    if not 1 <= year <= 9999 or not 1 <= month <= 12 or not 1 <= day <= _days(year, month):
        raise ValueError("Invalid calendar date")
    if value != "%04d-%02d-%02d" % (year, month, day):
        raise ValueError("Dates must use yyyy-mm-dd")
    return year, month, day


def _days(year, month):
    if month == 2:
        return 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def _time(value, step=1):
    if type(step) is not int or step not in (1, 5, 10, 15, 20, 30):
        raise ValueError("Minute interval must be 1, 5, 10, 15, 20 or 30")
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":" or any(c < "0" or c > "9" for c in value[:2] + value[3:]):
        raise ValueError("Time must use 24-hour HH:mm")
    hour, minute = int(value[:2]), int(value[3:])
    if hour > 23 or minute > 59 or minute % step:
        raise ValueError("Time must be a valid HH:mm aligned to its minute interval")
    return hour, minute


def _weekday(year, month):
    # Sunday=0; Gregorian calendar, independent of the host's date/time library.
    offsets = (0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4)
    adjusted = year - (1 if month < 3 else 0)
    return (adjusted + adjusted // 4 - adjusted // 100 + adjusted // 400 + offsets[month - 1] + 1) % 7


def _slider_number(value):
    return isinstance(value, (int, float)) and value == value and abs(value) != float("inf")


def _slider_round(value):
    lower = int(value)
    if value < lower: lower -= 1
    return lower + (1 if value - lower >= 0.5 else 0)


def _slider_units(value, scale):
    if not _slider_number(value):
        raise ValueError("Slider values must be finite numbers")
    scaled = value * scale
    if not -2147483648.5 <= scaled <= 2147483647.5:
        raise ValueError("Slider value exceeds its scaled 32-bit range")
    units = _slider_round(scaled)
    if not -2147483648 <= units <= 2147483647:
        raise ValueError("Slider value exceeds its scaled 32-bit range")
    if abs(scaled - units) > abs(scaled) * 2.220446049250313e-16 * 8 + 1e-9 and \
            value != array("f", [units / scale])[0]:
        raise ValueError("Slider number needs more decimal places")
    return units


def _slider_grid(minimum, maximum, tick, number_type="integer", decimal_places=None):
    if number_type not in ("integer", "float"):
        raise ValueError("Slider value type must be Integer or Float")
    places = (2 if number_type == "float" else 0) if decimal_places is None else decimal_places
    if type(places) is not int or not 0 <= places <= 6:
        raise ValueError("Decimal places must be from 0 to 6")
    if number_type == "integer": places = 0
    if any(isinstance(value, bool) or not _slider_number(value) for value in (minimum, maximum, tick)):
        raise ValueError("Slider settings must be finite numbers")
    scale = 10 ** places
    low, high, step = [_slider_units(value, scale) for value in (minimum, maximum, tick)]
    if high <= low or high - low > 2147483647 or step <= 0:
        raise ValueError("Slider needs minimum < maximum, a positive tick and a scaled range fitting 32 bits")
    return low, high, step, scale, places


def _slider_text(units, places):
    sign, units = ("-" if units < 0 else ""), abs(units)
    scale = 10 ** places
    text = sign + str(units // scale)
    if places:
        fraction = str(units % scale)
        text += "." + "0" * (places - len(fraction)) + fraction
    return text


def _slider_snap(value, minimum, maximum, tick):
    value = max(minimum, min(maximum, value))
    index = (value - minimum + tick // 2) // tick
    regular = min(minimum + index * tick, minimum + (maximum - minimum) // tick * tick)
    return maximum if maximum - value <= abs(value - regular) else regular


def _slider_value_units(value, low, high, step, scale):
    try:
        units = _slider_units(value, scale)
        if low <= units <= high and (units == high or (units - low) % step == 0):
            return units
    except ValueError:
        pass
    if _slider_number(value):
        nearby = _slider_round(max(low / scale, min(high / scale, value)) * scale)
        units = _slider_snap(nearby, low, high, step)
        if value == array("f", [units / scale])[0]:
            return units
    raise ValueError("Slider value must be in range and aligned to a tick")


class Controls:
    def __init__(self, owner):
        self.owner = owner
        self.entries = []

    def _column(self, obj):
        obj.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        obj.set_style_pad_all(8, 0)
        obj.set_style_pad_row(6, 0)
        obj.set_style_pad_column(6, 0)

    def _button(self, parent, text):
        obj = lv.button(parent)
        obj.remove_flag(lv.obj.FLAG.SCROLLABLE)
        obj.set_height(38)
        obj.set_style_shadow_width(0, 0)
        caption = lv.label(obj)
        caption.set_text(text)
        caption.center()
        return obj, caption

    def _emit(self, root):
        root.send_event(lv.EVENT.VALUE_CHANGED, None)

    def _find(self, root):
        for obj, kind, data in self.entries:
            if not data.get("deleted", False) and obj == root:
                return kind, data
        raise ValueError("Object is not an advanced control in this UI")

    def part(self, root, name):
        return self._find(root)[1]["parts"].get(name)

    def get(self, root):
        kind, data = self._find(root)
        if kind == "clock":
            return data["parts"]["Label"].get_text()
        if kind == "advancedSlider":
            return data["value"]
        return data["selected"] if kind in ("radioGroup", "menu") else data["date"] if kind == "datePicker" else data["time"] if kind == "timePicker" else data["checked"]

    def validate(self, root, value):
        kind, data = self._find(root)
        if kind == "clock":
            raise ValueError("Clock time comes from the device clock; configure its format instead")
        if kind == "advancedSlider":
            _slider_value_units(value, data["minUnits"], data["maxUnits"], data["tickUnits"], data["scale"])
            if data["parts"].get("Slider") is None:
                raise ValueError("Slider value is unavailable")
        elif kind == "timePicker":
            _time(value, data["minuteStep"])
        elif kind == "radioGroup":
            if not isinstance(value, int) or isinstance(value, bool) or value < -1 or value >= len(data["options"]) or (value >= 0 and data["options"][value].get("disabled", False)):
                raise ValueError("Radio selection must identify an enabled option")
        elif kind in ("checkboxButton", "labeledCheckbox"):
            if type(value) is not bool:
                raise ValueError("Checkbox value must be a boolean")
        elif kind == "datePicker":
            if value:
                _date(value)
                if (data.get("minDate") and value < data["minDate"]) or (data.get("maxDate") and value > data["maxDate"]):
                    raise ValueError("Date is outside the permitted range")
            elif value != "":
                raise ValueError("Date must be an ISO string")
        else:
            if not isinstance(value, int) or isinstance(value, bool) or value < 0 or (value and (value not in data["items"] or value in data["parents"])):
                raise ValueError("Menu selection must identify an enabled leaf")
            item_id = value
            while item_id:
                if data["items"][item_id].get("disabled", False):
                    raise ValueError("Menu item or its parent is disabled")
                item_id = data["items"][item_id].get("parent", 0)

    def set(self, root, value):
        self.validate(root, value)
        kind, data = self._find(root)
        if kind == "advancedSlider":
            self._slider_value(data, value)
        elif kind == "timePicker":
            self.close_time(root)
            data["time"] = value
            self._time_display(data)
        elif kind == "radioGroup":
            if not isinstance(value, int) or isinstance(value, bool) or value < -1 or value >= len(data["options"]):
                raise ValueError("Radio selection is outside the option list")
            if value >= 0 and data["options"][value].get("disabled", False):
                raise ValueError("Radio option is disabled")
            data["selected"] = value
            for index, button in enumerate(data["buttons"]):
                _state(button, lv.STATE.CHECKED, index == value)
        elif kind in ("checkboxButton", "labeledCheckbox"):
            if type(value) is not bool:
                raise ValueError("Checkbox value must be a boolean")
            data["checked"] = value
            _state(root, lv.STATE.CHECKED, value)
            _state(data["parts"]["Checkbox"], lv.STATE.CHECKED, value)
        elif kind == "datePicker":
            if value:
                _date(value)
                if (data.get("minDate") and value < data["minDate"]) or (data.get("maxDate") and value > data["maxDate"]):
                    raise ValueError("Date is outside the permitted range")
            elif value != "":
                raise ValueError("Date must be an ISO string")
            data["date"] = value
            display = value
            if value:
                year, month, day = _date(value)
                if data["format"] == "dd/mm/yyyy":
                    display = "%02d/%02d/%04d" % (day, month, year)
                elif data["format"] == "mm/dd/yyyy":
                    display = "%02d/%02d/%04d" % (month, day, year)
            data["parts"]["Label"].set_text(display or data["placeholder"])
        else:
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError("Menu selection must be an item ID")
            if value and (value not in data["items"] or data["items"][value].get("disabled", False) or value in data["parents"]):
                raise ValueError("Menu selection must identify an enabled leaf")
            data["selected"] = value
            for item_id, button in data["buttons"].items():
                _state(button, lv.STATE.CHECKED, item_id == value)
            if value:
                data["page"] = data["items"][value].get("parent", 0)
            self._menu_page(data)

    def create(self, kind, parent, settings):
        data = dict(settings)
        data["parts"] = {}
        root = lv.obj(parent)
        if kind not in ("clock", "timePicker", "advancedSlider"):
            self._column(root)
        self.entries.append((root, kind, data))
        if kind == "clock":
            self._clock(root, data)
        elif kind == "timePicker":
            self._time_picker(root, data)
        elif kind == "advancedSlider":
            self._slider(root, data)
        elif kind == "radioGroup":
            self._radio(root, data)
        elif kind in ("checkboxButton", "labeledCheckbox"):
            self._checkbox(root, data, kind == "labeledCheckbox")
        elif kind == "datePicker":
            self._date_picker(root, data)
        else:
            self._menu(root, data)
        return root

    def _slider_value(self, data, value):
        self._slider_set_units(data, _slider_value_units(value, data["minUnits"], data["maxUnits"], data["tickUnits"], data["scale"]))

    def _slider_set_units(self, data, units):
        data["updating"] = True
        try:
            data["valueUnits"] = units
            data["value"] = units / data["scale"] if data["numberType"] == "float" else units
            slider = data["parts"].get("Slider")
            if slider is not None:
                slider.set_value(units, False)
            label = data["parts"].get("Value")
            if label is not None:
                text = _slider_text(units, data["decimalPlaces"])
                if label.get_text() != text: label.set_text(text)
        finally:
            data["updating"] = False

    def slider_options(self, root, minimum, maximum, tick, value, disabled=False, show_ticks=True,
                       number_type=None, decimal_places=None):
        kind, data = self._find(root)
        if kind != "advancedSlider":
            raise ValueError("Object is not an Advanced Slider")
        number_type = data.get("numberType", "integer") if number_type is None else number_type
        if decimal_places is None and number_type == data.get("numberType"):
            decimal_places = data.get("decimalPlaces")
        low, high, step, scale, places = _slider_grid(minimum, maximum, tick, number_type, decimal_places)
        if isinstance(value, bool): raise ValueError("Slider value must be a number")
        units = _slider_value_units(value, low, high, step, scale)
        if type(disabled) is not bool or type(show_ticks) is not bool:
            raise ValueError("Slider options must be boolean")
        slider = data["parts"].get("Slider")
        if slider is None:
            raise ValueError("Slider value is unavailable")
        data.update(min=low / scale if number_type == "float" else low,
                    max=high / scale if number_type == "float" else high,
                    tick=step / scale if number_type == "float" else step,
                    minUnits=low, maxUnits=high, tickUnits=step, scale=scale,
                    numberType=number_type, decimalPlaces=places, disabled=disabled, showTicks=show_ticks)
        data["updating"] = True
        try:
            slider.set_range(low, high)
        finally:
            data["updating"] = False
        self._slider_set_units(data, units)
        data["parts"]["Minimum"].set_text(_slider_text(low, places))
        data["parts"]["Maximum"].set_text(_slider_text(high, places))
        _state(root, lv.STATE.DISABLED, disabled)
        _state(slider, lv.STATE.DISABLED, disabled)
        data["layout"]()
        root.invalidate()

    def _slider(self, root, data):
        minimum, maximum, tick = data.get("min", 0), data.get("max", 100), data.get("tick", 1)
        number_type, places = data.get("numberType", "integer"), data.get("decimalPlaces")
        low, high, step, scale, places = _slider_grid(minimum, maximum, tick, number_type, places)
        value = data.get("value", 50)
        if isinstance(value, bool) or not _slider_number(value): raise ValueError("Slider value must be a finite number")
        if number_type == "integer" and (value != int(value) or not -(1 << 31) <= value < (1 << 31)):
            raise ValueError("Slider value must be an integer")
        value_units = _slider_round(max(low / scale, min(high / scale, value)) * scale)
        value_units = _slider_snap(value_units, low, high, step)
        value = value_units / scale if number_type == "float" else value_units
        root.remove_flag(lv.obj.FLAG.SCROLLABLE)
        root.set_style_pad_all(0, 0)
        root.set_style_border_width(0, 0)
        root.set_style_bg_opa(0, 0)
        root.set_size(240, 90)
        slider = lv.slider(root)
        slider.set_height(8)
        slider.remove_flag(lv.obj.FLAG.EVENT_BUBBLE)
        data["parts"]["Slider"] = slider
        for name in ("Value", "Minimum", "Maximum"):
            label = lv.label(root)
            label.set_text("")
            label.set_long_mode(1)  # LV_LABEL_LONG_MODE_DOTS in the pinned binding.
            label.set_style_text_align(lv.TEXT_ALIGN.CENTER if name == "Value" else lv.TEXT_ALIGN.LEFT if name == "Minimum" else lv.TEXT_ALIGN.RIGHT, 0)
            data["parts"][name] = label
        data["deleted"], data["updating"], data["layouting"] = False, False, False
        def layout(event=None):
            if data["deleted"] or data["layouting"] or data["parts"].get("Slider") is None:
                return
            data["layouting"] = True
            try:
                width, height = max(1, root.get_width()), max(1, root.get_height())
                label = data["parts"].get("Value")
                font = label.get_style_text_font(lv.PART.MAIN) if label else root.get_style_text_font(lv.PART.MAIN)
                line = getattr(font, "line_height", 16)
                margin = min(16, max(4, width // 16))
                disabled = data.get("disabled", False) or root.has_state(lv.STATE.DISABLED)
                if bool(slider.has_state(lv.STATE.DISABLED)) != bool(disabled):
                    _state(slider, lv.STATE.DISABLED, disabled)
                bar_y = max(line + 8, (height - 8) // 2)
                bar_y = min(max(0, height - 16), bar_y)
                if slider.get_width() != max(1, width - 2 * margin):
                    slider.set_width(max(1, width - 2 * margin))
                if slider.get_x() != margin: slider.set_x(margin)
                if slider.get_y() != bar_y: slider.set_y(bar_y)
                for name in ("Value", "Minimum", "Maximum"):
                    item = data["parts"].get(name)
                    if item is None: continue
                    target_width = width if name == "Value" else max(1, width // 2 - margin)
                    x = 0 if name == "Value" else margin if name == "Minimum" else width // 2
                    caption_line = getattr(item.get_style_text_font(lv.PART.MAIN), "line_height", 16)
                    y = 0 if name == "Value" else max(0, height - caption_line)
                    if item.get_width() != max(1, target_width): item.set_width(max(1, target_width))
                    if item.get_x() != x: item.set_x(x)
                    if item.get_y() != y: item.set_y(y)
                    if name != "Value": _flag(item, lv.obj.FLAG.HIDDEN, width < 80 or height < line + caption_line + 30)
            finally:
                data["layouting"] = False
        data["layout"] = layout
        def changed(event):
            if data["deleted"] or data["updating"] or data["parts"].get("Slider") is None:
                return
            old = data["valueUnits"]
            value = old if data["disabled"] or root.has_state(lv.STATE.DISABLED) else \
                _slider_snap(slider.get_value(), data["minUnits"], data["maxUnits"], data["tickUnits"])
            self._slider_set_units(data, value)
            if value != old:
                self._emit(root)
        def key(event):
            code = event.get_key()
            if code not in (lv.KEY.LEFT, lv.KEY.RIGHT, lv.KEY.UP, lv.KEY.DOWN):
                return
            if event.get_current_target_obj() == slider:
                # Some binding revisions expose the native bitfield with the
                # same name as the helper, hiding the callable method.
                stop = event.stop_processing
                if callable(stop): stop()
                else: event.stop_processing = 1
            if data["deleted"] or data["disabled"] or root.has_state(lv.STATE.DISABLED): return
            old = data["valueUnits"]
            if code in (lv.KEY.RIGHT, lv.KEY.UP):
                value = min(data["maxUnits"], old + data["tickUnits"])
            else:
                last = data["minUnits"] + (data["maxUnits"] - data["minUnits"]) // data["tickUnits"] * data["tickUnits"]
                value = last if old == data["maxUnits"] and last != old else max(data["minUnits"], old - data["tickUnits"])
            self._slider_set_units(data, value)
            if value != old: self._emit(root)
        self.owner._on(slider, changed, lv.EVENT.VALUE_CHANGED)
        self.owner._on(slider, key, lv.EVENT.KEY | lv.EVENT.PREPROCESS)
        self.owner._on(root, key, lv.EVENT.KEY)
        for code in (lv.EVENT.SIZE_CHANGED, lv.EVENT.STYLE_CHANGED):
            self.owner._on(root, layout, code)
            for name in ("Value", "Minimum", "Maximum"):
                self.owner._on(data["parts"][name], layout, code)
        def deleted(event):
            data["deleted"] = True
            data["parts"].clear()
        self.owner._on(root, deleted, lv.EVENT.DELETE)
        for name, obj in tuple(data["parts"].items()):
            def child_deleted(event, name=name):
                data["parts"][name] = None
            self.owner._on(obj, child_deleted, lv.EVENT.DELETE)
        # Core drawing primitives keep tick memory constant even for a range
        # with billions of increments. No Line or Scale widget is required.
        descriptor, area = lv.draw_line_dsc_t(), lv.area_t()
        descriptor.init()
        descriptor.width, descriptor.opa = 1, 96
        data["tickDescriptor"], data["tickArea"] = descriptor, area
        def draw(event):
            if data["deleted"] or not data["showTicks"] or data["parts"].get("Slider") is None: return
            slider.get_coords(area)
            width = max(1, area.x2 - area.x1)
            marks = min(21, max(2, width // 14 + 1))
            count = (data["maxUnits"] - data["minUnits"]) // data["tickUnits"] + 1
            stride = max(1, (count + marks - 2) // (marks - 1))
            descriptor.color = root.get_style_text_color(lv.PART.MAIN)
            layer, last = event.get_layer(), None
            for index in range(0, count, stride):
                last = data["minUnits"] + index * data["tickUnits"]
                x = area.x1 + (last - data["minUnits"]) * width // (data["maxUnits"] - data["minUnits"])
                descriptor.p1.x, descriptor.p2.x = x, x
                descriptor.p1.y, descriptor.p2.y = area.y2 + 6, area.y2 + 10
                lv.draw_line(layer, descriptor)
            if last != data["maxUnits"]:
                descriptor.p1.x, descriptor.p2.x = area.x2, area.x2
                lv.draw_line(layer, descriptor)
        self.owner._on(root, draw, lv.EVENT.DRAW_POST)
        self.slider_options(root, minimum, maximum, tick, value, data.get("disabled", False), data.get("showTicks", True), number_type, places)

    def _time_picker(self, root, data):
        data.setdefault("time", "09:30")
        data.setdefault("use24Hour", False)
        data.setdefault("minuteStep", 1)
        data.setdefault("disabled", False)
        if type(data["use24Hour"]) is not bool or type(data["disabled"]) is not bool:
            raise ValueError("Time picker format and disabled options must be booleans")
        _time(data["time"], data["minuteStep"])
        root.remove_flag(lv.obj.FLAG.SCROLLABLE)
        root.set_style_pad_all(0, 0)
        root.set_size(180, 48)
        display = lv.obj(root)
        display.remove_flag(lv.obj.FLAG.SCROLLABLE)
        display.add_flag(lv.obj.FLAG.CLICKABLE)
        display.set_style_pad_all(0, 0)
        display.set_size(lv.pct(100), lv.pct(100))
        label = lv.label(display)
        label.center()
        data["parts"].update(Display=display, Label=label)
        data["popup"], data["draft"], data["popupCallbacks"] = None, None, []
        self.owner._on(display, lambda event: self.open_time(root), lv.EVENT.CLICKED)
        # Native binding proxies may already be invalid during DELETE. Close
        # from the captured state rather than comparing or looking up roots.
        self.owner._on(root, lambda event: self._close_time_state(data), lv.EVENT.DELETE)
        def inherit_font(event):
            if data["popup"] is not None:
                data["parts"]["Picker"].set_style_text_font(root.get_style_text_font(lv.PART.MAIN), lv.PART.MAIN)
        self.owner._on(root, inherit_font, lv.EVENT.STYLE_CHANGED)
        self.time_options(root, data["use24Hour"], data["minuteStep"], data["disabled"])

    def _time_display(self, data):
        hour, minute = _time(data["time"], data["minuteStep"])
        text = "%02d:%02d" % (hour, minute) if data["use24Hour"] else "%d:%02d %s" % (hour % 12 or 12, minute, "PM" if hour >= 12 else "AM")
        data["parts"]["Label"].set_text(text)
        data["parts"]["Label"].center()

    def close_time(self, root):
        kind, data = self._find(root)
        if kind != "timePicker":
            raise ValueError("Object is not a time picker")
        return self._close_time_state(data)

    def _close_time_state(self, data):
        # Also used by destruction after the entry/proxy has been detached.
        # Clear ownership before deleting so recursive DELETE stays harmless.
        popup = data.get("popup")
        if popup is None:
            return False
        data["popup"], data["draft"] = None, None
        for name in ("Popup", "Picker", "Hour", "Hours", "Minute", "Minutes", "Period", "Colon", "Done", "Cancel"):
            data["parts"].pop(name, None)
        popup.delete()
        data["popupCallbacks"].clear()
        return True

    def confirm_time(self, root):
        kind, data = self._find(root)
        if kind != "timePicker":
            raise ValueError("Object is not a time picker")
        if data["popup"] is None:
            return False
        if data["disabled"] or root.has_state(lv.STATE.DISABLED):
            self.close_time(root)
            return False
        value, changed = data["draft"], data["draft"] != data["time"]
        self.close_time(root)
        self.set(root, value)
        if changed:
            self._emit(root)
        return True

    def open_time(self, root):
        kind, data = self._find(root)
        if kind != "timePicker":
            raise ValueError("Object is not a time picker")
        if data["disabled"] or root.has_state(lv.STATE.DISABLED):
            return False
        if data["popup"] is not None:
            return True
        screen = root.get_screen()
        screen.update_layout()
        popup = lv.obj(screen)
        popup.set_size(lv.pct(100), lv.pct(100))
        popup.set_style_bg_opa(96, 0)
        popup.set_style_pad_all(0, 0)
        popup.remove_flag(lv.obj.FLAG.SCROLLABLE)
        popup.add_flag(lv.obj.FLAG.CLICKABLE)
        picker = lv.obj(popup)
        picker.set_size(max(1, min(340, screen.get_width() - 16)), max(1, min(280, screen.get_height() - 16)))
        picker.set_style_pad_all(8, 0)
        picker.remove_flag(lv.obj.FLAG.SCROLLABLE)
        picker.center()
        picker.set_style_text_font(root.get_style_text_font(lv.PART.MAIN), lv.PART.MAIN)
        data["popup"], data["draft"] = popup, data["time"]
        data["parts"].update(Popup=popup, Picker=picker)
        def on(obj, callback, code):
            data["popupCallbacks"].append(callback)
            obj.add_event_cb(callback, code, None)
        for name in ("Hour", "Minute", "Period"):
            wheel = lv.roller(picker)
            wheel.set_visible_row_count(5)
            wheel.set_style_bg_opa(0, 0)
            wheel.set_style_border_width(0, 0)
            wheel.set_style_radius(8, lv.PART.SELECTED)
            wheel.set_style_bg_opa(32, lv.PART.SELECTED)
            wheel.set_style_text_opa(120, 0)
            wheel.set_style_text_opa(255, lv.PART.SELECTED)
            data["parts"][name] = wheel
        colon = lv.label(picker)
        colon.set_text(":")
        data["parts"]["Colon"] = colon
        data["parts"]["Hours"] = data["parts"]["Hour"]
        data["parts"]["Minutes"] = data["parts"]["Minute"]

        def changed(event):
            if data.get("updating") or data["disabled"] or root.has_state(lv.STATE.DISABLED):
                return
            hour = data["parts"]["Hour"].get_selected()
            if not data["use24Hour"]:
                hour = (hour + 1) % 12 + 12 * data["parts"]["Period"].get_selected()
            minute = data["parts"]["Minute"].get_selected() * data["minuteStep"]
            value = "%02d:%02d" % (hour, minute)
            data["draft"] = value
        for name in ("Hour", "Minute", "Period"):
            on(data["parts"][name], changed, lv.EVENT.VALUE_CHANGED)

        def layout(event=None):
            width, height = max(1, picker.get_width()), max(1, picker.get_height() - 60)
            count = 2 if data["use24Hour"] else 3
            gap = max(8, width // 20)
            wheel_width = max(1, (width - gap * (count + 1)) // count)
            for index, name in enumerate(("Hour", "Minute", "Period")):
                wheel = data["parts"][name]
                wheel.set_size(wheel_width, height)
                wheel.set_x(gap + index * (wheel_width + gap))
                wheel.set_y(8)
            colon.set_x(gap + wheel_width + gap // 2 - 2)
            colon.set_y(max(0, height // 2))
        for name in ("Cancel", "Done"):
            button = lv.obj(picker)
            button.set_size(max(1, (picker.get_width() - 28) // 2), 38)
            button.set_x(8 if name == "Cancel" else picker.get_width() // 2 + 4)
            button.set_y(max(0, picker.get_height() - 46))
            button.remove_flag(lv.obj.FLAG.SCROLLABLE)
            button.add_flag(lv.obj.FLAG.CLICKABLE)
            caption = lv.label(button)
            caption.set_text(name)
            caption.center()
            data["parts"][name] = button
        on(data["parts"]["Done"], lambda event: self.confirm_time(root), lv.EVENT.CLICKED)
        on(data["parts"]["Cancel"], lambda event: self.close_time(root), lv.EVENT.CLICKED)
        def outside(event):
            if event.get_target_obj() == popup:
                self.close_time(root)
        on(popup, outside, lv.EVENT.CLICKED)
        def key(event):
            if event.get_key() == lv.KEY.ESC:
                self.close_time(root)
        for obj in (popup, picker, data["parts"]["Hour"], data["parts"]["Minute"], data["parts"]["Period"], data["parts"]["Done"], data["parts"]["Cancel"]):
            on(obj, key, lv.EVENT.KEY)
        def deleted(event):
            if data["popup"] is popup:
                data["popup"], data["draft"] = None, None
                for name in ("Popup", "Picker", "Hour", "Hours", "Minute", "Minutes", "Period", "Colon", "Done", "Cancel"):
                    data["parts"].pop(name, None)
                data["popupCallbacks"].clear()
        on(popup, deleted, lv.EVENT.DELETE)
        data["updating"] = True
        try:
            data["parts"]["Hour"].set_options("\n".join("%02d" % hour for hour in range(24)) if data["use24Hour"] else "\n".join(str(hour) for hour in range(1, 13)), lv.roller.MODE.INFINITE)
            data["parts"]["Minute"].set_options("\n".join("%02d" % minute for minute in range(0, 60, data["minuteStep"])), lv.roller.MODE.INFINITE)
            data["parts"]["Period"].set_options("AM\nPM", lv.roller.MODE.NORMAL)
            _flag(data["parts"]["Period"], lv.obj.FLAG.HIDDEN, data["use24Hour"])
            hour, minute = _time(data["time"], data["minuteStep"])
            data["parts"]["Hour"].set_selected(hour if data["use24Hour"] else (hour + 11) % 12, False)
            data["parts"]["Minute"].set_selected(minute // data["minuteStep"], False)
            data["parts"]["Period"].set_selected(hour // 12, False)
            layout()
        finally:
            data["updating"] = False
        return True

    def time_options(self, root, use_24_hour=False, minute_step=1, disabled=False):
        kind, data = self._find(root)
        if kind != "timePicker":
            raise ValueError("Object is not a time picker")
        if type(use_24_hour) is not bool or type(disabled) is not bool:
            raise ValueError("Time picker format and disabled options must be booleans")
        _time(data["time"], minute_step)
        self.close_time(root)
        data["use24Hour"], data["minuteStep"], data["disabled"] = use_24_hour, minute_step, disabled
        _state(root, lv.STATE.DISABLED, disabled)
        _state(data["parts"]["Display"], lv.STATE.DISABLED, disabled)
        self._time_display(data)

    def _clock(self, root, data):
        import time as clock_time
        data.setdefault("use24Hour", False)
        data.setdefault("showDate", False)
        data.setdefault("useCompactFont", False)
        if type(data["use24Hour"]) is not bool or type(data["showDate"]) is not bool or type(data["useCompactFont"]) is not bool:
            raise ValueError("Clock format options must be booleans")
        root.remove_flag(lv.obj.FLAG.SCROLLABLE)
        label = lv.label(root)
        label.set_width(lv.pct(100))
        label.set_height(lv.SIZE_CONTENT)
        label.set_style_text_align(lv.TEXT_ALIGN.CENTER, 0)
        label.center()
        data["parts"].update(Label=label, Display=label)
        if data["useCompactFont"]:
            label.set_style_text_font(self.owner._compact_clock_font(data.get("compactFontAsset")), 0)
        data["alive"] = True
        data["lastText"] = None
        data["timer"] = None

        def update(timer=None):
            if not data["alive"]:
                return
            try:
                stamp = clock_time.localtime()
                year, month, day, hour, minute = stamp[:5]
                if not 1 <= year <= 9999 or not 1 <= month <= 12 or not 1 <= day <= _days(year, month) or not 0 <= hour <= 23 or not 0 <= minute <= 59:
                    raise ValueError("Clock source returned an invalid local time")
                text = "%02d:%02d" % (hour, minute) if data["use24Hour"] else "%d:%02d %s" % (hour % 12 or 12, minute, "AM" if hour < 12 else "PM")
                if data["showDate"]:
                    text += "\n%04d-%02d-%02d" % (year, month, day)
            except (OSError, ValueError, TypeError, IndexError, OverflowError):
                text = "--:--" + ("\n---- -- --" if data["showDate"] else "")
            if text != data["lastText"]:
                label.set_text(text)
                data["lastText"] = text

        def deleting(event):
            data["alive"] = False
            timer, data["timer"] = data["timer"], None
            # UI.deinit deletes and clears its timers before deleting screens.
            # An independently deleted clock cancels its own timer immediately.
            if timer in self.owner._timers:
                self.owner._timers.remove(timer)
                timer.delete()
            for callback in (update, deleting):
                if callback in self.owner._callbacks:
                    self.owner._callbacks.remove(callback)
            self.entries[:] = [entry for entry in self.entries if entry[0] != root]

        data["update"] = update
        update()
        self.owner._callbacks.append(update)
        self.owner._on(root, deleting, lv.EVENT.DELETE)

        try:
            data["timer"] = lv.timer_create(update, 30000, None)
            if data["timer"] is None:
                raise MemoryError("Unable to create the clock refresh timer")
            self.owner._timers.append(data["timer"])
        except Exception:
            root.delete()
            raise

    def clock_format(self, root, use_24_hour=False, show_date=False):
        kind, data = self._find(root)
        if kind != "clock":
            raise ValueError("Object is not a clock")
        if type(use_24_hour) is not bool or type(show_date) is not bool:
            raise ValueError("Clock format options must be booleans")
        data["use24Hour"], data["showDate"] = use_24_hour, show_date
        data["update"]()

    def clock_refresh(self, root):
        kind, data = self._find(root)
        if kind != "clock":
            raise ValueError("Object is not a clock")
        data["update"]()

    def clock_compact_font(self, root, enabled):
        kind, data = self._find(root)
        if kind != "clock":
            raise ValueError("Object is not a clock")
        if type(enabled) is not bool:
            raise ValueError("Compact font selection must be a boolean")
        label = data["parts"]["Label"]
        if enabled:
            label.set_style_text_font(self.owner._compact_clock_font(data.get("compactFontAsset")), 0)
        elif data["useCompactFont"]:
            label.remove_local_style_prop(lv.STYLE.TEXT_FONT, 0)
        data["useCompactFont"] = enabled

    def _radio(self, root, data):
        title = lv.label(root)
        title.set_text(data.get("title", "Location"))
        content = lv.obj(root)
        content.set_size(lv.pct(100), lv.SIZE_CONTENT)
        content.set_style_pad_all(0, 0)
        content.set_style_border_width(0, 0)
        content.set_flex_flow(lv.FLEX_FLOW.ROW_WRAP if data.get("horizontal", True) else lv.FLEX_FLOW.COLUMN)
        data["parts"].update(Title=title, Content=content)
        data["buttons"] = []
        data["options"] = data.get("options", [{"text": "Option 1"}, {"text": "Option 2"}])
        if not isinstance(data["options"], list):
            raise ValueError("Radio options must be an array")
        for index, option in enumerate(data["options"]):
            button, label = self._button(content, option.get("text", "Option"))
            button.add_flag(lv.obj.FLAG.CHECKABLE)
            _state(button, lv.STATE.DISABLED, option.get("disabled", False))
            data["buttons"].append(button)
            data["parts"]["Option" + str(index)] = button
            def choose(event, choice=index):
                if root.has_state(lv.STATE.DISABLED) or data["options"][choice].get("disabled", False):
                    self.set(root, data["selected"])
                    return
                self.set(root, choice)
                self._emit(root)
            self.owner._on(button, choose, lv.EVENT.CLICKED)
        self.set(root, data.get("selected", 0 if data["options"] else -1))

    def _checkbox(self, root, data, nested):
        checkbox = lv.checkbox(root)
        checkbox.set_text(data.get("text", "Option"))
        data["parts"].update(Checkbox=checkbox, Label=checkbox)
        if nested and data.get("description"):
            label = lv.label(root)
            label.set_text(data["description"])
            label.set_width(lv.pct(100))
            data["parts"]["Description"] = label
        root.add_flag(lv.obj.FLAG.CLICKABLE)
        _state(root, lv.STATE.DISABLED, data.get("disabled", False))
        _state(checkbox, lv.STATE.DISABLED, data.get("disabled", False))
        def toggle(event):
            if event.get_target_obj() != root or root.has_state(lv.STATE.DISABLED):
                return
            self.set(root, not data["checked"])
            self._emit(root)
        self.owner._on(root, toggle, lv.EVENT.CLICKED)
        def checked(event):
            if root.has_state(lv.STATE.DISABLED):
                self.set(root, data["checked"])
                return
            self.set(root, checkbox.has_state(lv.STATE.CHECKED))
            self._emit(root)
        self.owner._on(checkbox, checked, lv.EVENT.VALUE_CHANGED)
        self.set(root, data.get("checked", False))

    def _date_picker(self, root, data):
        data.setdefault("format", "yyyy-mm-dd")
        if data["format"] not in ("yyyy-mm-dd", "dd/mm/yyyy", "mm/dd/yyyy"):
            raise ValueError("Unknown date display format")
        data.setdefault("placeholder", "Select date")
        first = data.get("firstDay", 0)
        if not isinstance(first, int) or isinstance(first, bool) or not 0 <= first <= 6:
            raise ValueError("First day must be from 0 (Sunday) through 6")
        for field in ("minDate", "maxDate"):
            if data.get(field):
                _date(data[field])
        if data.get("minDate") and data.get("maxDate") and data["minDate"] > data["maxDate"]:
            raise ValueError("Minimum date exceeds maximum date")
        button, label = self._button(root, "")
        button.set_width(lv.pct(100))
        data["parts"].update(Display=button, Label=label)
        _state(root, lv.STATE.DISABLED, data.get("disabled", False))
        _state(button, lv.STATE.DISABLED, data.get("disabled", False))
        data["popup"] = None
        self.set(root, data.get("date", ""))
        self.owner._on(button, lambda event: self.open_date(root), lv.EVENT.CLICKED)
        def deleting(event):
            if data["popup"] is not None:
                popup, data["popup"] = data["popup"], None
                popup.delete()
        self.owner._on(root, deleting, lv.EVENT.DELETE)
        def inherit_font(event):
            if data["popup"] is not None:
                data["popup"].set_style_text_font(root.get_style_text_font(lv.PART.MAIN), lv.PART.MAIN)
        self.owner._on(root, inherit_font, lv.EVENT.STYLE_CHANGED)

    def close_date(self, root):
        kind, data = self._find(root)
        if kind != "datePicker":
            raise ValueError("Object is not a date picker")
        if data["popup"] is not None:
            data["popup"].add_flag(lv.obj.FLAG.HIDDEN)

    def open_date(self, root):
        kind, data = self._find(root)
        if kind != "datePicker":
            raise ValueError("Object is not a date picker")
        if root.has_state(lv.STATE.DISABLED):
            return
        if data["popup"] is None:
            screen = root.get_screen()
            screen.update_layout()
            popup = lv.obj(screen)
            data["popup"] = popup
            popup.set_size(lv.pct(100), lv.pct(100))
            popup.set_style_bg_opa(96, 0)
            popup.set_style_pad_all(0, 0)
            popup.remove_flag(lv.obj.FLAG.SCROLLABLE)
            popup.add_flag(lv.obj.FLAG.CLICKABLE)
            calendar = lv.obj(popup)
            calendar.set_size(max(1, min(280, screen.get_width() - 16)),
                              max(1, min(290, screen.get_height() - 16)))
            calendar.center()
            self._column(calendar)
            header = lv.obj(calendar)
            header.set_size(lv.pct(100), 40)
            header.set_style_pad_all(0, 0)
            header.set_flex_flow(lv.FLEX_FLOW.ROW)
            previous, unused = self._button(header, "<")
            previous.set_width(36)
            title = lv.label(header)
            title.set_flex_grow(1)
            following, unused = self._button(header, ">")
            following.set_width(36)
            matrix = lv.buttonmatrix(calendar)
            matrix.set_size(lv.pct(100), 1)
            matrix.set_flex_grow(1)
            data["parts"].update(Popup=popup, Calendar=calendar, Month=title, Previous=previous, Next=following, Days=matrix)
            self.owner._on(previous, lambda event: self._month(root, -1), lv.EVENT.CLICKED)
            self.owner._on(following, lambda event: self._month(root, 1), lv.EVENT.CLICKED)
            def outside(event):
                if event.get_target_obj() == popup:
                    self.close_date(root)
            self.owner._on(popup, outside, lv.EVENT.CLICKED)
            def escape(event):
                if event.get_key() == lv.KEY.ESC:
                    self.close_date(root)
            self.owner._on(popup, escape, lv.EVENT.KEY)
            self.owner._on(matrix, escape, lv.EVENT.KEY)
            def select(event):
                index = matrix.get_selected_button()
                if index >= len(data["dates"]) or not data["dates"][index]:
                    return
                value = data["dates"][index]
                if (data.get("minDate") and value < data["minDate"]) or (data.get("maxDate") and value > data["maxDate"]):
                    return
                self.set(root, value)
                self.close_date(root)
                self._emit(root)
            self.owner._on(matrix, select, lv.EVENT.VALUE_CHANGED)
        initial = data["date"] or data.get("minDate") or "2026-01-01"
        data["year"], data["month"], unused = _date(initial)
        data["popup"].set_style_text_font(root.get_style_text_font(lv.PART.MAIN), lv.PART.MAIN)
        self._calendar(root)
        data["popup"].remove_flag(lv.obj.FLAG.HIDDEN)
        data["popup"].move_to_index(-1)

    def _month(self, root, delta):
        unused, data = self._find(root)
        month = data["year"] * 12 + data["month"] - 1 + delta
        if not 12 <= month < 120000:
            return
        data["year"], data["month"] = month // 12, month % 12 + 1
        self._calendar(root)

    def _calendar(self, root):
        unused, data = self._find(root)
        year, month, first = data["year"], data["month"], data.get("firstDay", 0)
        data["parts"]["Month"].set_text("%04d-%02d" % (year, month))
        labels, values = [], []
        days = ("Su", "Mo", "Tu", "We", "Th", "Fr", "Sa")
        for column in range(7):
            labels.append(days[(column + first) % 7])
            values.append("")
        labels.append("\n")
        start = (_weekday(year, month) - first) % 7
        for cell in range(42):
            day = cell - start + 1
            valid = 1 <= day <= _days(year, month)
            labels.append(str(day) if valid else " ")
            values.append("%04d-%02d-%02d" % (year, month, day) if valid else "")
            if cell % 7 == 6 and cell != 41:
                labels.append("\n")
        labels.append("")
        # LVGL borrows this map. Replace the retained roots after set_map so GC
        # can release the previous month without accumulating allocations.
        pointers = self.owner._string_pointers(labels)
        matrix = data["parts"]["Days"]
        matrix.set_map(pointers)
        old_roots = data.get("mapRoots")
        data["mapRoots"] = (labels, pointers)
        if old_roots:
            self.owner._resources.remove(old_roots[0])
            self.owner._resources.remove(old_roots[1])
        data["dates"] = values
        matrix.set_one_checked(True)
        for index, value in enumerate(values):
            matrix.clear_button_ctrl(index, lv.buttonmatrix.CTRL.DISABLED | lv.buttonmatrix.CTRL.CHECKED)
            if not value or (data.get("minDate") and value < data["minDate"]) or (data.get("maxDate") and value > data["maxDate"]):
                matrix.set_button_ctrl(index, lv.buttonmatrix.CTRL.DISABLED)
            elif value == data["date"]:
                matrix.set_button_ctrl(index, lv.buttonmatrix.CTRL.CHECKED)

    def _menu(self, root, data):
        title = lv.label(root)
        title.set_text(data.get("title", "Menu"))
        back, unused = self._button(root, "< Back")
        content = lv.obj(root)
        content.set_size(lv.pct(100), lv.pct(100))
        self._column(content)
        data["parts"].update(Title=title, Content=content, Back=back)
        entries = data.get("items", [])
        data["items"], data["buttons"], data["parents"] = {}, {}, set()
        for item in entries:
            item_id, parent = item.get("id", 0), item.get("parent", 0)
            if not isinstance(item_id, int) or isinstance(item_id, bool) or item_id <= 0 or item_id > 2147483647 or item_id in data["items"]:
                raise ValueError("Menu item IDs must be positive and unique")
            data["items"][item_id] = item
            if parent:
                data["parents"].add(parent)
        for item_id, item in data["items"].items():
            visited, parent = {item_id}, item.get("parent", 0)
            while parent:
                if parent not in data["items"] or parent in visited:
                    raise ValueError("Menu parent is missing or cyclic")
                visited.add(parent)
                parent = data["items"][parent].get("parent", 0)
        for item_id, item in data["items"].items():
            button, unused = self._button(content, item.get("text", "Item") + (" >" if item_id in data["parents"] else ""))
            button.set_width(lv.pct(100))
            _state(button, lv.STATE.DISABLED, item.get("disabled", False))
            data["buttons"][item_id] = button
            data["parts"]["Item" + str(item_id)] = button
            def choose(event, selected=item_id):
                if root.has_state(lv.STATE.DISABLED) or data["items"][selected].get("disabled", False):
                    return
                if selected in data["parents"]:
                    data["page"] = selected
                    self._menu_page(data)
                else:
                    self.set(root, selected)
                    self._emit(root)
            self.owner._on(button, choose, lv.EVENT.CLICKED)
        def previous(event):
            data["page"] = data["items"].get(data["page"], {}).get("parent", 0)
            self._menu_page(data)
        self.owner._on(back, previous, lv.EVENT.CLICKED)
        data["page"] = 0
        self.set(root, data.get("selected", 0))
        self._menu_page(data)

    def _menu_page(self, data):
        data["parts"]["Title"].set_text(data["items"][data["page"]].get("text", "Item") if data["page"] else data.get("title", "Menu"))
        _flag(data["parts"]["Back"], lv.obj.FLAG.HIDDEN, not data["page"])
        for item_id, button in data["buttons"].items():
            _flag(button, lv.obj.FLAG.HIDDEN, data["items"][item_id].get("parent", 0) != data["page"])
