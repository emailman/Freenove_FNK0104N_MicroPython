"""Weather: current conditions and a 5-day forecast for MicroPythonOS on the FNK0104N.

The location comes from the Weather Zip Code app (edu.ericm.weatherzip
preferences: zip, lat, lon, place), the same one the top bar uses. Weather data
is one open-meteo.com request (current + daily, Fahrenheit, mph, the location's
own time zone), fetched in an asyncio task so the UI never blocks. It is fetched
when the app opens, every 15 minutes while it stays open, and when Refresh is
tapped; a reading less than 10 minutes old is reused when the app reopens.

Layout (480x320 landscape, below the top bar): place name and update time, a
current-conditions panel (temperature, description, feels like, humidity, wind,
wind gusts, today's high/low, today's sunrise/sunset), and five forecast cards (today plus the next four days) with
a small icon built from plain lv.obj shapes, high/low and chance of rain.
"""
import time

import lvgl as lv
from mpos import Activity, DownloadManager, SharedPreferences, TaskManager

PREFS = "edu.ericm.weatherzip"
URL = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
       "&current=temperature_2m,apparent_temperature,relative_humidity_2m,"
       "weather_code,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
       "&daily=weather_code,temperature_2m_max,temperature_2m_min,"
       "precipitation_probability_max,sunrise,sunset"
       "&temperature_unit=fahrenheit&wind_speed_unit=mph"
       "&timezone=auto&forecast_days=5")

REFRESH_S = 15 * 60
REUSE_MS = 10 * 60 * 1000
RETRY_S = 2 * 60
FETCH_TIMEOUT_S = 30
DAYS = 5

TOP = 32             # below the top bar
BG = 0x101418
PANEL = 0x1C232B
TEXT = 0xE8EDF2
DIM = 0x8C99A6
HIGH = 0xF9A65A
LOW = 0x7FB2F0
SUN = 0xFFC83D
CLOUD = 0xC9D1DA
DARK_CLOUD = 0x7D8793
RAIN = 0x4C9BFF
SNOW = 0xFFFFFF
BOLT = 0xFFE04D

_WEEKDAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
            "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")

# WMO weather code -> (description, icon kind)
_CODES = (
    ((0,), "Clear", "sun"), ((1,), "Mostly clear", "fair"),
    ((2,), "Partly cloudy", "fair"), ((3,), "Overcast", "cloud"),
    ((45, 48), "Fog", "fog"), ((51, 53, 55), "Drizzle", "rain"),
    ((56, 57), "Freezing drizzle", "sleet"), ((61, 63, 65), "Rain", "rain"),
    ((66, 67), "Freezing rain", "sleet"), ((71, 73, 75, 77), "Snow", "snow"),
    ((80, 81, 82), "Showers", "rain"), ((85, 86), "Snow showers", "snow"),
    ((95,), "Thunderstorm", "storm"), ((96, 99), "Storm, hail", "storm"),
)


def describe(code):
    for codes, text, kind in _CODES:
        if code in codes:
            return text, kind
    return "", "cloud"


def weekday(date):
    """Weekday name for 'YYYY-MM-DD' (Sakamoto's method)."""
    y, m, d = int(date[0:4]), int(date[5:7]), int(date[8:10])
    t = (0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4)
    if m < 3:
        y -= 1
    return _WEEKDAYS[(y + y // 4 - y // 100 + y // 400 + t[m - 1] + d) % 7]


def compass(deg):
    return _COMPASS[int((deg % 360) / 22.5 + 0.5) % 16]


def clock12(stamp):
    """'YYYY-MM-DDTHH:MM' (local time) -> '7:52 AM'."""
    h, m = int(stamp[11:13]), int(stamp[14:16])
    return "%d:%02d %s" % (h % 12 or 12, m, "AM" if h < 12 else "PM")


def deg(value):
    return "%d°" % round(value)


def _shape(parent, x, y, w, h, color, radius):
    o = lv.obj(parent)
    o.remove_style_all()
    o.set_pos(x, y)
    o.set_size(w, h)
    o.set_style_radius(radius, 0)
    o.set_style_bg_color(lv.color_hex(color), 0)
    o.set_style_bg_opa(lv.OPA.COVER, 0)
    o.remove_flag(lv.obj.FLAG.CLICKABLE)
    return o


def draw_icon(box, kind):
    """Draw a weather icon in a 48x36 box out of circles and rounded bars."""
    box.clean()
    if kind in ("sun", "fair"):
        sx, sy = (14, 4) if kind == "sun" else (20, 0)
        _shape(box, sx, sy, 22, 22, SUN, lv.RADIUS_CIRCLE)
        if kind == "sun":
            return
    cloud = DARK_CLOUD if kind == "storm" else CLOUD
    cy = 4 if kind in ("rain", "snow", "sleet", "storm") else 8
    _shape(box, 8, cy + 6, 16, 16, cloud, lv.RADIUS_CIRCLE)
    _shape(box, 17, cy, 20, 20, cloud, lv.RADIUS_CIRCLE)
    _shape(box, 4, cy + 12, 40, 12, cloud, 6)
    below = cy + 26
    if kind == "fog":
        for i in range(2):
            _shape(box, 6 + 4 * i, below + 4 * i - 4, 36 - 8 * i, 3, DIM, 1)
    elif kind == "rain":
        for x in (12, 22, 32):
            _shape(box, x, below, 3, 8, RAIN, 1)
    elif kind == "snow":
        for x in (11, 21, 31):
            _shape(box, x, below + 1, 5, 5, SNOW, lv.RADIUS_CIRCLE)
    elif kind == "sleet":
        _shape(box, 12, below, 3, 8, RAIN, 1)
        _shape(box, 21, below + 1, 5, 5, SNOW, lv.RADIUS_CIRCLE)
        _shape(box, 32, below, 3, 8, RAIN, 1)
    elif kind == "storm":
        _shape(box, 22, below - 2, 5, 7, BOLT, 1)
        _shape(box, 18, below + 4, 5, 6, BOLT, 1)


class Weather(Activity):

    def onCreate(self):
        self.task = None
        self.loc = None
        self.ok_ms = None

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(BG), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        self.place = self._label(screen, 10, TOP, lv.font_montserrat_18, TEXT)
        self.place.set_text("Weather")
        self.status = self._label(screen, 0, TOP + 4, lv.font_montserrat_12, DIM)

        refresh = lv.button(screen)
        refresh.set_size(84, 28)
        refresh.align(lv.ALIGN.TOP_RIGHT, -8, TOP - 4)
        refresh.add_event_cb(lambda e: self._refresh(force=True), lv.EVENT.CLICKED, None)
        rl = lv.label(refresh)
        rl.set_text(lv.SYMBOL.REFRESH + " Refresh")
        rl.set_style_text_font(lv.font_montserrat_12, 0)
        rl.center()

        # current conditions
        now = self._panel(screen, 8, TOP + 30, 464, 116)
        # (no transform_scale here: a scaled label whose text changes can leave
        # stale fragments on screen; font 28 is compiled into the MPOS image)
        self.icon_now = self._icon_box(now, 14, 16)
        self.temp = self._label(now, 76, 12, lv.font_montserrat_28, TEXT)
        self.desc = self._label(now, 14, 56, lv.font_montserrat_20, TEXT)
        self.desc.set_width(240)
        self.desc.set_long_mode(lv.label.LONG_MODE.DOTS)
        self.sun = self._label(now, 14, 94, lv.font_montserrat_14, SUN)
        self.sun.set_width(250)
        self.sun.set_long_mode(lv.label.LONG_MODE.DOTS)
        self.details = self._label(now, 272, 6, lv.font_montserrat_16, TEXT)
        self.details.set_style_text_line_space(2, 0)
        self.temp.set_text("--°")

        # forecast cards
        self.cards = []
        card_w = 88
        gap = (464 - DAYS * card_w) // (DAYS - 1)
        for i in range(DAYS):
            card = self._panel(screen, 8 + i * (card_w + gap), TOP + 154, card_w, 126)
            day = self._label(card, 0, 4, lv.font_montserrat_16, TEXT)
            icon = self._icon_box(card, 20, 26)
            hi = self._label(card, 0, 66, lv.font_montserrat_18, HIGH)
            lo = self._label(card, 0, 88, lv.font_montserrat_14, LOW)
            pop = self._label(card, 0, 106, lv.font_montserrat_12, RAIN)
            for lab in (day, hi, lo, pop):
                lab.set_width(card_w)
                lab.set_style_text_align(lv.TEXT_ALIGN.CENTER, 0)
            self.cards.append((day, icon, hi, lo, pop))

        self.setContentView(screen)

    # --- widgets -------------------------------------------------------------

    def _label(self, parent, x, y, font, color):
        lab = lv.label(parent)
        lab.set_pos(x, y)
        lab.set_style_text_font(font, 0)
        lab.set_style_text_color(lv.color_hex(color), 0)
        lab.set_text("")
        return lab

    def _panel(self, parent, x, y, w, h):
        p = lv.obj(parent)
        p.set_pos(x, y)
        p.set_size(w, h)
        p.set_style_bg_color(lv.color_hex(PANEL), 0)
        p.set_style_border_width(0, 0)
        p.set_style_radius(8, 0)
        p.set_style_pad_all(0, 0)
        p.remove_flag(lv.obj.FLAG.SCROLLABLE)
        return p

    def _icon_box(self, parent, x, y):
        box = lv.obj(parent)
        box.remove_style_all()
        box.set_pos(x, y)
        box.set_size(48, 36)
        box.remove_flag(lv.obj.FLAG.SCROLLABLE)
        return box

    def _set_status(self, text):
        self.status.set_text(text)
        self.status.align(lv.ALIGN.TOP_RIGHT, -100, TOP + 4)

    # --- lifecycle ------------------------------------------------------------

    def onResume(self, screen):
        super().onResume(screen)
        self._refresh(force=False)

    def onPause(self, screen):
        super().onPause(screen)
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.task = None

    def _refresh(self, force):
        prefs = SharedPreferences(PREFS)
        lat, lon = prefs.get_string("lat"), prefs.get_string("lon")
        if not lat or not lon:
            self.place.set_text("No location set")
            self._set_status("")
            self.desc.set_text("")
            self.details.set_text("Set a zip code in the\nWeather Zip Code app.")
            return
        loc = (lat, lon)
        name = prefs.get_string("place") or prefs.get_string("zip") or ""
        self.place.set_text(name)
        if loc != self.loc:
            self.loc, self.ok_ms = loc, None
        fresh = (self.ok_ms is not None
                 and time.ticks_diff(time.ticks_ms(), self.ok_ms) < REUSE_MS)
        if self.task is not None and not self.task.done():
            if not force:
                return
            self.task.cancel()
        self.task = TaskManager.create_task(self._loop(loc, skip_first=fresh and not force))

    async def _loop(self, loc, skip_first):
        if skip_first:
            delay = REFRESH_S - time.ticks_diff(time.ticks_ms(), self.ok_ms) // 1000
            await TaskManager.sleep(max(delay, 1))
        while True:
            ok = await self._fetch(loc)
            await TaskManager.sleep(REFRESH_S if ok else RETRY_S)

    async def _fetch(self, loc):
        import ujson
        self._set_status("Updating...")
        try:
            # MPOS's aiohttp has no timeout on the request write (where the TLS
            # handshake happens), so a stalled fetch could otherwise hang for
            # minutes until TCP gives up (seen 2026-12-02).
            data = await TaskManager.wait_for(DownloadManager.download_url(URL % loc),
                                              FETCH_TIMEOUT_S)
            reply = ujson.loads(data)
            current, daily = reply["current"], reply["daily"]
        except Exception as e:
            print("Weather fetch failed:", e)
            self._set_status("Update failed - check WiFi")
            return False
        if loc != self.loc:
            return True  # the location changed meanwhile; the new task takes over
        try:
            self._show(current, daily)
        except Exception as e:
            print("Weather reply not understood:", e)
            self._set_status("Unexpected reply")
            return False
        self.ok_ms = time.ticks_ms()
        stamp = ""
        try:
            import mpos.time
            lt = mpos.time.localtime()  # the Settings time zone, as the top bar
            if lt[0] >= 2024:
                h = lt[3]
                stamp = " %d:%02d %s" % (h % 12 or 12, lt[4], "AM" if h < 12 else "PM")
        except Exception:
            pass
        self._set_status("Updated" + stamp)
        return True

    def _show(self, current, daily):
        text, kind = describe(current["weather_code"])
        self.temp.set_text("%d°F" % round(current["temperature_2m"]))
        self.desc.set_text(text)
        draw_icon(self.icon_now, kind)
        self.details.set_text(
            "Feels like %s\nHumidity %d%%\nWind %s %d mph\nGusts %d mph\nHigh %s   Low %s" % (
                deg(current["apparent_temperature"]),
                round(current["relative_humidity_2m"]),
                compass(current["wind_direction_10m"]),
                round(current["wind_speed_10m"]),
                round(current["wind_gusts_10m"]),
                deg(daily["temperature_2m_max"][0]),
                deg(daily["temperature_2m_min"][0])))

        rise, sset = daily.get("sunrise") or [], daily.get("sunset") or []
        self.sun.set_text("Sunrise %s   Sunset %s" % (clock12(rise[0]), clock12(sset[0]))
                          if rise and sset else "")

        pops = daily.get("precipitation_probability_max") or []
        for i, (day, icon, hi, lo, pop) in enumerate(self.cards):
            if i >= len(daily["time"]):
                day.set_text("")
                continue
            day.set_text("Today" if i == 0 else weekday(daily["time"][i]))
            draw_icon(icon, describe(daily["weather_code"][i])[1])
            hi.set_text(deg(daily["temperature_2m_max"][i]))
            lo.set_text(deg(daily["temperature_2m_min"][i]))
            p = pops[i] if i < len(pops) else None
            pop.set_text("" if p is None else "%d%% rain" % p)
