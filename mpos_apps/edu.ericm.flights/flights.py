"""Flights: flight_tracker.py as a MicroPythonOS app on the FNK0104N (480x320 landscape).

A radar-style map of the aircraft within an adjustable radius of an airport: the airport in
the center, range rings, one arrowhead per aircraft pointing along its track and colored by
altitude (a dot if it reports no track), a trail of shrinking dots at its earlier positions
(their spacing shows its speed), and its callsign. Tap a plane for
details and its route. The side panel has the airport (tap it to type another code), the
radius (- / + step through 5..250 nm) and the status of the last update. The airport and
radius are saved in the edu.ericm.flights preferences.

Data: adsb.lol's free ADS-B API (no key), https://api.adsb.lol/v2/point/{lat}/{lon}/{nm},
polled every POLL_S seconds while the app is in the foreground. Each aircraft comes with its
distance ("dst", nm) and bearing ("dir") from the point, which is all the map needs. Routes
come from adsb.lol's copy of the VRS standing data (schedules, so they can be missing or out
of date). If adsb.lol answers 429, the next poll waits RATE_LIMIT_S.

WiFi is MPOS's own connection. MicroPython's requests (and MPOS's aiohttp DownloadManager)
aren't used: requests sends HTTP/1.0, which adsb.lol rejects with 426, so http_get() speaks
HTTP/1.1 itself. A fetch takes seconds (mostly the TLS handshake), so it runs on a _thread
that only does network and JSON work; the LVGL timer does all the drawing.

Airport codes are looked up in airports.txt next to this file (built on the PC with the
repo's make_airports.py). It is only read when you type a new code; the current airport's
position is kept in the preferences.

Drawing: every update repositions a fixed pool of plain lv.obj dots, arrowhead images and
labels (nothing is created or deleted per update) after one map.invalidate(). The arrowhead is
one small ARGB8888 image per altitude color, pointing north, that LVGL rotates to the track
(lv.image.set_rotation), so no lv.line is needed (it crashed the old firmware).
"""

import gc
import json
import math
import time

import lvgl as lv
from mpos import Activity, SharedPreferences

from airlines import airline_name

PREFS = "edu.ericm.flights"
API_URL = "https://api.adsb.lol/v2/point/%.4f/%.4f/%d"
ROUTE_URL = "https://vrs-standing-data.adsb.lol/routes/%s/%s.json"
USER_AGENT = "fnk0104n-flight-tracker"
try:
    AIRPORTS_FILE = __file__.rsplit("/", 1)[0] + "/airports.txt"
except (NameError, AttributeError):
    AIRPORTS_FILE = "/apps/edu.ericm.flights/airports.txt"

DEFAULT_AIRPORT = ("MSO", 46.9158, -114.0911, "Missoula Montana Airport")
RADII = (5, 10, 25, 50, 100, 250)   # nm
POLL_S = 10
RATE_LIMIT_S = 60                   # wait after a 429 Too Many Requests
MIN_GAP_MS = 1500                   # stay well under the API's rate limit
MAX_AC = 60                         # the closest MAX_AC aircraft are drawn
TRAIL_SIZES = (5, 4, 3, 2)          # trail dot diameters, newest past position first
TRAIL_LEN = len(TRAIL_SIZES)
CLIMB_FPM = 200                     # vertical rate (ft/min) that counts as climbing/descending
FL_ALT_FT = 18000                   # US transition altitude: at/above this, show a flight level
ARROW = 15                          # arrowhead image size (px), odd so it has a center pixel
THREAD_STACK = 32 * 1024            # TLS needs more than the default thread stack

# Per-update log lines. Off: a print() nobody reads can fill the USB buffer and block.
DEBUG = False

SCREEN_W = 480
SCREEN_H = 320
TOP = 32                            # below MPOS's top bar
MAP_SIZE = SCREEN_H - TOP           # 288
MAP_C = MAP_SIZE // 2
MAP_R = MAP_C - 10                  # pixels for the full radius
PANEL_W = SCREEN_W - MAP_SIZE       # 192

C_BG = 0x000000
C_PANEL = 0x202020
C_RING = 0x1E5A1E
C_TEXT = 0xC0C0C0
C_SELECT = 0xFFFF00
C_GROUND = 0x808080
C_LOW = 0x30D030      # below 10,000 ft
C_MID = 0xF0D020      # 10,000 - 25,000 ft
C_HIGH = 0x30C0FF     # above 25,000 ft

FONT_12 = lv.font_montserrat_12
FONT_16 = lv.font_montserrat_16


def _log(*args):
    if DEBUG:
        print(*args)


# ---- airport lookup + HTTP (no LVGL) ---------------------------------------------------------

_airports_data = None


def lookup_airport(code):
    """Returns (code, lat, lon, name) for an IATA, ICAO/ident or local code, or None.

    IATA matches win over ident/local ones (so MSO is Missoula, not some airport whose ident
    happens to be MSO).
    """
    code = code.strip().upper()
    if not code or "," in code:
        return None
    global _airports_data
    if _airports_data is None:
        # ~490 KB, read once (~2.7 s from flash) and kept in PSRAM; bytes.find on it is fast.
        try:
            with open(AIRPORTS_FILE, "rb") as f:
                _airports_data = b"\n" + f.read()
        except OSError:
            return None
    data = _airports_data
    key = b"," + code.encode() + b","
    fallback = None
    pos = data.find(key)
    while pos >= 0:
        start = data.rfind(b"\n", 0, pos) + 1
        end = data.find(b"\n", pos)
        ident, iata, local, lat, lon, name = data[start:end].decode().split(",", 5)
        if code in (ident, iata, local):
            hit = (code, float(lat), float(lon), name)
            if code == iata:
                return hit
            fallback = fallback or hit
        pos = data.find(key, pos + 1)
    if fallback is None:  # ident is the first field, so it has no leading comma
        pos = data.find(b"\n" + code.encode() + b",")
        if pos >= 0:
            end = data.find(b"\n", pos + 1)
            ident, iata, local, lat, lon, name = data[pos + 1:end].decode().split(",", 5)
            fallback = (code, float(lat), float(lon), name)
    return fallback


def http_get(url, timeout=15, not_found_ok=False):
    """Minimal HTTPS GET returning the body as bytes (HTTP/1.1, Connection: close;
    content-length or chunked bodies). Returns None for a 404 when not_found_ok is set."""
    import socket
    import ssl
    _, _, host, path = url.split("/", 3)
    ai = socket.getaddrinfo(host, 443, 0, socket.SOCK_STREAM)[0]
    s = socket.socket(ai[0], socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(ai[-1])
        s = ssl.wrap_socket(s, server_hostname=host)
        s.write(("GET /%s HTTP/1.1\r\nHost: %s\r\nUser-Agent: %s\r\n"
                 "Accept: application/json\r\nConnection: close\r\n\r\n"
                 % (path, host, USER_AGENT)).encode())
        status = s.readline().split(None, 2)
        code = int(status[1])
        length = None
        chunked = False
        while True:
            line = s.readline()
            if not line or line == b"\r\n":
                break
            k, _, v = line.partition(b":")
            k = k.strip().lower()
            if k == b"content-length":
                length = int(v)
            elif k == b"transfer-encoding" and b"chunked" in v.lower():
                chunked = True
        if code == 404 and not_found_ok:
            return None
        if code != 200:
            raise OSError("HTTP %d" % code)
        if chunked:
            parts = []
            while True:
                n = int(s.readline().split(b";")[0], 16)
                if n == 0:
                    break
                parts.append(_read_exact(s, n))
                s.readline()  # CRLF after each chunk
            return b"".join(parts)
        if length is not None:
            return _read_exact(s, length)
        parts = []
        while True:
            b = s.read(4096)
            if not b:
                return b"".join(parts)
            parts.append(b)
    finally:
        s.close()


def _read_exact(s, n):
    buf = bytearray(n)
    mv = memoryview(buf)
    got = 0
    while got < n:
        k = s.readinto(mv[got:])
        if not k:
            raise OSError("connection closed early")
        got += k
    return buf


# ---- network threads -------------------------------------------------------------------------
# Module-level so a thread still running after the app closes has somewhere harmless to put
# its result (MPOS keeps the module imported between launches). One thread at a time: each
# TLS connection needs its own internal RAM.

_busy = False
_result = None        # (gen, aircraft or None, error or None, fetch_ms, parse_ms)
_route_result = None  # (callsign, text)


def _wifi_up():
    try:
        import network
        return network.WLAN(network.STA_IF).isconnected()
    except Exception:  # NOQA
        return False


def _fetch_worker(gen, lat, lon, radius):
    """Runs on its own thread: network + JSON only, never LVGL (it isn't thread-safe)."""
    global _result, _busy
    t0 = time.ticks_ms()
    try:
        if not _wifi_up():
            raise OSError("No WiFi")
        body = http_get(API_URL % (lat, lon, radius))
        t1 = time.ticks_ms()
        data = json.loads(body)
        body = None
        acs = []
        for ac in data.get("ac", ()):
            dst, brg = ac.get("dst"), ac.get("dir")
            if dst is None or brg is None or dst > radius:
                continue
            acs.append((ac.get("hex", "?"), dst, brg, ac))
        data = None
        acs.sort(key=lambda a: a[1])
        _result = (gen, acs, None, time.ticks_diff(t1, t0), time.ticks_diff(time.ticks_ms(), t1))
    except Exception as e:  # NOQA -- network errors of every kind, shown and retried
        msg = str(e) or repr(e)
        if "429" in msg:
            msg = "Rate limited"
        elif msg != "No WiFi":
            msg = ("Error: %s" % msg)[:40]
        _result = (gen, None, msg, 0, 0)
    gc.collect()
    _busy = False


def _route_worker(cs):
    """Runs on its own thread, like _fetch_worker: looks up one callsign's route."""
    global _route_result, _busy
    try:
        body = http_get(ROUTE_URL % (cs[:2], cs), not_found_ok=True)
        text = "no route"
        if body:
            r = json.loads(body)
            codes = r.get("_airport_codes_iata") or r.get("airport_codes") or ""
            if codes:
                text = " > ".join(codes.split("-"))
        _route_result = (cs, text)
    except Exception as e:  # NOQA -- shown, and retried on the next tap
        _route_result = (cs, "route error")
        _log("Route lookup failed:", cs, repr(e))
    gc.collect()
    _busy = False


def _start_thread(fn, args):
    global _busy
    import _thread
    _busy = True
    _thread.stack_size(THREAD_STACK)
    try:
        _thread.start_new_thread(fn, args)
    except Exception as e:  # NOQA
        _busy = False
        _log("Thread start failed:", e)


# ---- small helpers ---------------------------------------------------------------------------


def _alt_color(alt):
    if alt is None or alt == "ground":
        return C_GROUND
    if alt < 10000:
        return C_LOW
    if alt < 25000:
        return C_MID
    return C_HIGH


def _flight(ac):
    """The broadcast callsign (e.g. DAL354), or "" if there isn't one."""
    return (ac.get("flight") or "").strip()


def _callsign(ac):
    return (ac.get("flight") or "").strip() or ac.get("r") or ac.get("hex", "?")


def _map_xy(dst, brg, scale):
    b = math.radians(brg)
    return (int(MAP_C + dst * scale * math.sin(b) + 0.5),
            int(MAP_C - dst * scale * math.cos(b) + 0.5))


_arrows = {}  # color -> (image_dsc, pixel buffer); the buffer must stay referenced


def _arrow_src(color):
    """An ARROW x ARROW ARGB8888 arrowhead pointing up (north), antialiased by 4x4 supersampling."""
    hit = _arrows.get(color)
    if hit is not None:
        return hit[0]
    n = ARROW
    c = (n - 1) / 2
    # Concave arrowhead: tip, right corner, notch, left corner.
    poly = ((c, 0.5), (n - 1.5, n - 1.5), (c, n - 5.0), (1.5, n - 1.5))

    def inside(px, py):
        hit = False
        j = len(poly) - 1
        for i in range(len(poly)):
            xi, yi = poly[i]
            xj, yj = poly[j]
            if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
                hit = not hit
            j = i
        return hit

    r, g, b = (color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF
    buf = bytearray(n * n * 4)
    for y in range(n):
        for x in range(n):
            a = 0
            for sy in range(4):
                for sx in range(4):
                    if inside(x + (sx + 0.5) / 4, y + (sy + 0.5) / 4):
                        a += 1
            if a:
                k = (y * n + x) * 4
                buf[k] = b
                buf[k + 1] = g
                buf[k + 2] = r
                buf[k + 3] = a * 255 // 16
    dsc = lv.image_dsc_t({
        "header": {"magic": lv.IMAGE_HEADER_MAGIC, "w": n, "h": n, "stride": n * 4,
                   "cf": lv.COLOR_FORMAT.ARGB8888},
        "data_size": len(buf),
        "data": buf,
    })
    _arrows[color] = (dsc, buf)
    return dsc


def _box(parent, x, y, w, h, color, radius=0):
    """A plain filled rectangle (no theme styling)."""
    o = lv.obj(parent)
    o.remove_style_all()
    o.set_style_bg_color(lv.color_hex(color), 0)
    o.set_style_bg_opa(lv.OPA.COVER, 0)
    o.set_style_radius(radius, 0)
    o.set_pos(x, y)
    o.set_size(w, h)
    o.remove_flag(lv.obj.FLAG.CLICKABLE)
    o.remove_flag(lv.obj.FLAG.SCROLLABLE)
    return o


def _label(parent, text, x, y, color=C_TEXT, font=FONT_12):
    lb = lv.label(parent)
    lb.set_text(text)
    lb.set_style_text_color(lv.color_hex(color), 0)
    lb.set_style_text_font(font, 0)
    lb.set_pos(x, y)
    return lb


def _button(parent, text, x, y, w, h):
    b = lv.button(parent)
    b.set_pos(x, y)
    b.set_size(w, h)
    lb = lv.label(b)
    lb.set_text(text)
    lb.set_style_text_font(FONT_16, 0)
    lb.center()
    return b, lb


# ---- the app ---------------------------------------------------------------------------------


class Flights(Activity):

    def onCreate(self):
        global _result, _route_result
        self.timer = None
        self.gen = 0                  # bumped when the airport/radius changes
        self.want_fetch = True
        self.last_fetch = time.ticks_add(time.ticks_ms(), -MIN_GAP_MS)
        self.poll_ms = POLL_S * 1000
        self.last_ok = None
        self.error = None
        self.aircraft = []            # (hex, dst, dir, record), closest first
        self.trails = {}              # hex -> [(dst, dir), ...], current position first
        self.selected = None
        self.routes = {}              # callsign -> "DEN > ONT", "no route", or None (looking up)
        self.route_want = None
        self.status_text = None
        self.kb_overlay = None
        _result = None                # drop anything left over from an earlier launch
        _route_result = None
        self._load_settings()

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(C_BG), 0)
        screen.set_style_bg_opa(lv.OPA.COVER, 0)
        screen.set_style_pad_all(0, 0)
        screen.set_style_border_width(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)
        self.screen = screen

        self._build_map(screen)
        self._build_panel(screen)
        self._show_airport()
        self._update_status()

        self.setContentView(screen)

    # --- UI construction ----------------------------------------------------------------------

    def _build_map(self, screen):
        m = _box(screen, 0, TOP, MAP_SIZE, MAP_SIZE, C_BG)
        m.add_flag(lv.obj.FLAG.CLICKABLE)  # tapping empty map clears the selection
        m.add_event_cb(self._on_map, lv.EVENT.CLICKED, None)
        self.map = m

        for frac in (1, 2):
            r = MAP_R * frac // 2
            ring = lv.obj(m)
            ring.remove_style_all()
            ring.set_style_border_color(lv.color_hex(C_RING), 0)
            ring.set_style_border_width(1, 0)
            ring.set_style_radius(lv.RADIUS_CIRCLE, 0)
            ring.set_size(2 * r + 1, 2 * r + 1)
            ring.set_pos(MAP_C - r, MAP_C - r)
            ring.remove_flag(lv.obj.FLAG.CLICKABLE)
        # Each ring's label just inside the bottom of its ring, right of center (clears "S").
        self.ring_labels = [_label(m, "", MAP_C + 10, MAP_C + MAP_R * f // 2 - 16, C_RING)
                            for f in (1, 2)]
        _box(m, MAP_C - 5, MAP_C, 11, 1, 0xFFFFFF)
        _box(m, MAP_C, MAP_C - 5, 1, 11, 0xFFFFFF)
        _label(m, "N", MAP_C - 4, 0, C_RING, FONT_16)
        _label(m, "S", MAP_C - 4, MAP_SIZE - 18, C_RING, FONT_16)
        _label(m, "E", MAP_SIZE - 15, MAP_C - 9, C_RING, FONT_16)
        _label(m, "W", 2, MAP_C - 9, C_RING, FONT_16)

        # Aircraft pool: trail dots first so the plane draws on top, then the plane (an arrowhead,
        # or a dot when there's no track) and its callsign.
        self.pool = []
        for _ in range(MAX_AC):
            trail = [_box(m, 0, 0, s, s, C_LOW, lv.RADIUS_CIRCLE) for s in TRAIL_SIZES]
            dot = _box(m, 0, 0, 7, 7, C_LOW, lv.RADIUS_CIRCLE)
            dot.add_flag(lv.obj.FLAG.CLICKABLE)
            dot.set_ext_click_area(10)
            dot.add_event_cb(self._on_dot, lv.EVENT.CLICKED, None)
            arrow = lv.image(m)
            arrow.set_src(_arrow_src(C_LOW))
            arrow.set_size(ARROW, ARROW)
            arrow.set_pivot(ARROW // 2, ARROW // 2)
            arrow.add_flag(lv.obj.FLAG.CLICKABLE)
            arrow.set_ext_click_area(6)
            arrow.add_event_cb(self._on_dot, lv.EVENT.CLICKED, None)
            lb = _label(m, "", 0, 0)
            for o in trail + [dot, arrow, lb]:
                o.add_flag(lv.obj.FLAG.HIDDEN)
            self.pool.append((dot, arrow, trail, lb))

    def _build_panel(self, screen):
        p = _box(screen, MAP_SIZE, TOP, PANEL_W, MAP_SIZE, C_PANEL)
        w = PANEL_W - 10

        btn, self.airport_btn_label = _button(p, "", 5, 4, w, 36)
        btn.add_event_cb(self._open_keyboard, lv.EVENT.CLICKED, None)
        self.airport_name = _label(p, "", 5, 44)
        self.airport_name.set_width(w)
        self.airport_name.set_height(30)  # two lines at most
        self.airport_name.set_long_mode(lv.label.LONG_MODE.DOTS)

        minus, _ = _button(p, "-", 5, 78, 44, 34)
        minus.add_event_cb(lambda _e: self._change_radius(-1), lv.EVENT.CLICKED, None)
        plus, _ = _button(p, "+", PANEL_W - 49, 78, 44, 34)
        plus.add_event_cb(lambda _e: self._change_radius(1), lv.EVENT.CLICKED, None)
        self.radius_label = lv.label(p)
        self.radius_label.set_style_text_font(FONT_16, 0)
        self.radius_label.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        self.radius_label.align(lv.ALIGN.TOP_MID, 0, 86)

        self.status_label = _label(p, "", 5, 118)
        self.status_label.set_width(w)
        _box(p, 5, 150, w, 1, 0x505050)
        self.details_label = _label(p, "Tap a plane\nfor details", 5, 156, 0xFFFFFF)
        self.details_label.set_width(w)

        # Altitude legend, two columns at the bottom.
        for n, (c, t) in enumerate(((C_GROUND, "ground"), (C_LOW, "< 10k ft"),
                                    (C_MID, "10-25k ft"), (C_HIGH, "> 25k ft"))):
            x = 8 + (n % 2) * (PANEL_W // 2)
            y = 252 + (n // 2) * 16
            _box(p, x, y + 4, 7, 7, c, lv.RADIUS_CIRCLE)
            _label(p, t, x + 14, y)

    # --- lifecycle ----------------------------------------------------------------------------

    def onResume(self, screen):
        super().onResume(screen)
        self.want_fetch = True
        if self.timer is None:
            self.timer = lv.timer_create(self._tick, 200, None)

    def onPause(self, screen):
        super().onPause(screen)
        if self.timer is not None:
            self.timer.delete()
            self.timer = None
        self.gen += 1  # drop the result of a fetch still in flight

    # --- settings -----------------------------------------------------------------------------

    def _load_settings(self):
        prefs = SharedPreferences(PREFS)
        radius = prefs.get_int("radius", 25)
        self.radius = radius if radius in RADII else 25
        try:
            self.airport = (prefs.get_string("code"), float(prefs.get_string("lat")),
                            float(prefs.get_string("lon")), prefs.get_string("name") or "")
            if not self.airport[0]:
                raise ValueError
        except (TypeError, ValueError):
            self.airport = DEFAULT_AIRPORT

    def _save_settings(self):
        editor = SharedPreferences(PREFS).edit()
        editor.put_string("code", self.airport[0])
        editor.put_string("lat", "%.6f" % self.airport[1])
        editor.put_string("lon", "%.6f" % self.airport[2])
        editor.put_string("name", self.airport[3])
        editor.put_int("radius", self.radius)
        editor.commit()

    # --- display ------------------------------------------------------------------------------

    def _set_status(self, text):
        if text != self.status_text:  # set_text always invalidates; skip when unchanged
            self.status_text = text
            self.status_label.set_text(text)

    def _update_status(self):
        lines = []
        if self.last_ok is not None:
            lines.append("%d aircraft" % len(self.aircraft))
        if _busy:
            lines.append("Updating...")
        elif self.error:
            lines.append(self.error)
        elif self.last_ok is not None:
            # Count down to the next poll, which _tick times from self.last_fetch.
            left = self.poll_ms - time.ticks_diff(time.ticks_ms(), self.last_fetch)
            lines.append("next update in %ds" % max(0, (left + 999) // 1000))
        else:
            lines.append("Starting...")
        self._set_status("\n".join(lines))

    def _show_airport(self):
        self.airport_btn_label.set_text(self.airport[0])
        self.airport_name.set_text(self.airport[3])
        self.radius_label.set_text("%d nm" % self.radius)
        for f, lb in zip((1, 2), self.ring_labels):
            v = self.radius * f / 2
            lb.set_text(("%d" % v if v == int(v) else "%.1f" % v) + " nm")

    def _show_details(self):
        for hx, dst, brg, ac in self.aircraft:
            if hx != self.selected:
                continue
            alt = ac.get("alt_baro")
            if alt == "ground":
                alt_s = "ground"
            elif alt is None:
                alt_s = "?"
            elif alt >= FL_ALT_FT:
                # alt_baro is pressure altitude (29.92 inHg), which is what a flight level is.
                alt_s = "FL%03d" % ((alt + 50) // 100)
            else:
                alt_s = "%d ft" % alt
            # Vertical rate in ft/min; small rates are just noise in level flight.
            rate = ac.get("baro_rate", ac.get("geom_rate"))
            if alt != "ground" and rate is not None:
                if rate >= CLIMB_FPM:
                    alt_s += " " + lv.SYMBOL.UP
                elif rate <= -CLIMB_FPM:
                    alt_s += " " + lv.SYMBOL.DOWN
            trk = ac.get("track", ac.get("true_heading"))
            cs = _flight(ac)
            route = self.routes.get(cs, "") if cs else "no callsign"
            self.details_label.set_text(
                "%s  %s\n%s\n%s\n%s  %s kt\ntrk %s  %.1f nm" % (
                    _callsign(ac), ac.get("t", ""),
                    route if route is not None else "route...",
                    airline_name(cs) or ac.get("r", hx),  # no airline: the tail number
                    alt_s,
                    "%d" % ac["gs"] if "gs" in ac else "?",
                    "%d" % trk if trk is not None else "?",
                    dst,
                ))
            return
        self.details_label.set_text("Tap a plane\nfor details")

    def _update_trails(self):
        """Adds each shown aircraft's position to its history; forgets the rest."""
        trails = {}
        for hx, dst, brg, _ac in self.aircraft:
            pts = self.trails.get(hx) or []
            if not pts or pts[0] != (dst, brg):  # skip repeats when the position wasn't updated
                pts.insert(0, (dst, brg))
                del pts[TRAIL_LEN + 1:]
            trails[hx] = pts
        self.trails = trails

    def _draw_aircraft(self):
        scale = MAP_R / self.radius
        self.map.invalidate()  # one big dirty area; the per-object ones below merge into it
        for i, (dot, arrow, trail, lb) in enumerate(self.pool):
            if i >= len(self.aircraft):
                for o in trail:
                    o.add_flag(lv.obj.FLAG.HIDDEN)
                dot.add_flag(lv.obj.FLAG.HIDDEN)
                arrow.add_flag(lv.obj.FLAG.HIDDEN)
                lb.add_flag(lv.obj.FLAG.HIDDEN)
                continue
            hx, dst, brg, ac = self.aircraft[i]
            x, y = _map_xy(dst, brg, scale)
            rgb = _alt_color(ac.get("alt_baro"))
            color = lv.color_hex(rgb)
            trk = ac.get("track", ac.get("true_heading"))
            if trk is None:
                arrow.add_flag(lv.obj.FLAG.HIDDEN)
                dot.set_pos(x - 3, y - 3)
                dot.set_style_bg_color(color, 0)
                dot.remove_flag(lv.obj.FLAG.HIDDEN)
            else:
                dot.add_flag(lv.obj.FLAG.HIDDEN)
                arrow.set_src(_arrow_src(rgb))
                arrow.set_pos(x - ARROW // 2, y - ARROW // 2)
                arrow.set_rotation(int(trk * 10 + 0.5) % 3600)  # 0.1 degree units, clockwise
                arrow.remove_flag(lv.obj.FLAG.HIDDEN)
            past = (self.trails.get(hx) or [])[1:]  # [0] is the current position
            for k, t in enumerate(trail):
                if k < len(past):
                    tx, ty = _map_xy(past[k][0], past[k][1], scale)
                    r = TRAIL_SIZES[k] // 2
                    t.set_pos(tx - r, ty - r)
                    t.set_style_bg_color(color, 0)
                    t.remove_flag(lv.obj.FLAG.HIDDEN)
                else:
                    t.add_flag(lv.obj.FLAG.HIDDEN)
            lb.set_text(_callsign(ac))
            lb.set_pos(x + 9, y - 2)  # clear of the arrowhead
            lb.set_style_text_color(lv.color_hex(C_SELECT if hx == self.selected else C_TEXT), 0)
            lb.remove_flag(lv.obj.FLAG.HIDDEN)
        self._show_details()

    # --- polling ------------------------------------------------------------------------------

    def _apply_result(self, res):
        gen, acs, err, fetch_ms, parse_ms = res
        if gen != self.gen:
            return  # the airport or radius changed while this was in flight
        self.poll_ms = RATE_LIMIT_S * 1000 if err == "Rate limited" else POLL_S * 1000
        if err:
            self.error = err
            _log("Fetch failed:", err)
            return
        t0 = time.ticks_ms()
        self.aircraft = acs[:MAX_AC]
        self.last_ok = t0
        self.error = None
        self._update_trails()
        self._draw_aircraft()
        _log("%d aircraft (%d shown), fetch %dms, parse %dms, draw %dms, free %d"
             % (len(acs), len(self.aircraft), fetch_ms, parse_ms,
                time.ticks_diff(time.ticks_ms(), t0), gc.mem_free()))

    def _request_fetch(self):
        self.gen += 1
        self.want_fetch = True

    def _tick(self, _t):
        global _result, _route_result
        if _route_result is not None:
            cs, text = _route_result
            _route_result = None
            self.routes[cs] = text
            self._show_details()
        if _result is not None:
            res, _result = _result, None
            self._apply_result(res)
            # Time the next poll from when this result arrived, not when the fetch started.
            self.last_fetch = time.ticks_ms()
        now = time.ticks_ms()
        since = time.ticks_diff(now, self.last_fetch)
        # One network thread at a time; a route lookup goes first, since someone is waiting.
        if not _busy and self.route_want:
            cs, self.route_want = self.route_want, None
            _start_thread(_route_worker, (cs,))
        elif (not _busy and since >= MIN_GAP_MS
              and (self.want_fetch or since >= self.poll_ms)):
            self.want_fetch = False
            self.last_fetch = now
            _start_thread(_fetch_worker,
                          (self.gen, self.airport[1], self.airport[2], self.radius))
        self._update_status()

    # --- events -------------------------------------------------------------------------------

    def _on_dot(self, e):
        dot = e.get_target_obj()
        for i, p in enumerate(self.pool):
            if (p[0] == dot or p[1] == dot) and i < len(self.aircraft):
                self.selected = self.aircraft[i][0]
                cs = _flight(self.aircraft[i][3])
                if cs and self.routes.get(cs, "route error") == "route error":
                    self.routes[cs] = None  # shows "route..." until the lookup finishes
                    self.route_want = cs
                break
        self._draw_aircraft()

    def _on_map(self, _e):
        if self.selected is not None:
            self.selected = None
            self._draw_aircraft()

    def _change_radius(self, step):
        i = RADII.index(self.radius) + step
        if 0 <= i < len(RADII):
            self.radius = RADII[i]
            self._save_settings()
            self._show_airport()
            self.aircraft = []
            self._draw_aircraft()
            self._request_fetch()

    def _open_keyboard(self, _e):
        if self.kb_overlay is not None:
            return
        overlay = _box(self.screen, 0, TOP, SCREEN_W, MAP_SIZE, C_BG)
        overlay.add_flag(lv.obj.FLAG.CLICKABLE)
        self.kb_overlay = overlay
        ta = lv.textarea(overlay)
        ta.set_size(300, 44)
        ta.set_pos(5, 2)
        ta.set_one_line(True)
        ta.set_max_length(4)
        ta.set_placeholder_text("Airport code")
        msg = _label(overlay, "e.g. MSO, DEN, KSEA", 315, 16)
        kb = lv.keyboard(overlay)
        kb.set_size(SCREEN_W, MAP_SIZE - 50)
        kb.set_pos(0, 50)
        kb.set_textarea(ta)
        kb.set_mode(lv.keyboard.MODE.TEXT_UPPER)

        def close():
            self.kb_overlay = None
            overlay.delete_async()

        def on_kb(e):
            if self.kb_overlay is not overlay:  # OK sends READY to both keyboard and textarea
                return
            if e.get_code() == lv.EVENT.CANCEL:
                close()
                return
            found = lookup_airport(ta.get_text())
            if found is None:
                msg.set_text("Unknown code")
                return
            self.airport = found
            self.selected = None
            self.trails = {}  # positions are relative to the airport, so old ones are useless
            self._save_settings()
            self._show_airport()
            self.aircraft = []
            self._draw_aircraft()
            self._request_fetch()
            close()

        # Enter on a one-line textarea sends READY to the textarea only; the OK key sends it
        # to both.
        ta.add_event_cb(on_kb, lv.EVENT.READY, None)
        kb.add_event_cb(on_kb, lv.EVENT.READY, None)
        kb.add_event_cb(on_kb, lv.EVENT.CANCEL, None)
