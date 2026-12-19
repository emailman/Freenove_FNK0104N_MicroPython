"""Stopping Distance for MicroPythonOS on the FNK0104N
How far does a car travel before it stops?

Pick a speed and a road surface, tap Start, and watch the road (a top-down view
on the left of the 480x320 screen). At a random moment a crate appears ahead.
Press BRAKE as fast as you can. The app measures your reaction time, then shows
the two parts of the stopping distance:

    reaction distance = speed x reaction time      (the car hasn't slowed yet)
    braking distance  = speed^2 / (2 x deceleration)

The deceleration is the road's friction coefficient times g (32.2 ft/s^2), so a
wet or icy road stretches the braking part, and doubling the speed makes it four
times longer. A bar under the results shows both parts to scale, with a tick
where the crate was.

The road is drawn at 2 ft per pixel (the car is drawn larger than that).
BRAKE is gray while driving (it gives no hint when the crate appears), flashes red
while the car brakes, and stays solid red for a second once the car has stopped, before
the results page comes up.
Pressing BRAKE before the crate appears cancels the run.

Rendering: LVGL costs ~3 ms per dirty area on this board, so the road scrolls by
moving just three tall "strip" objects (the center dashes and the marker posts on
each shoulder). Each one's old and new areas overlap, so LVGL merges them into a
single area per strip. Everything runs off one lv.timer on the LVGL thread.
Positions are worked out from timestamps with the exact formulas, not by adding
up steps, so the animation ends exactly where the numbers say it does.
"""

import math
import random
import time

import lvgl as lv
from mpos import Activity, SharedPreferences

PREFS = "edu.ericm.stopping"
TICK_MS = 30

# --- physics ---------------------------------------------------------------------------
G = 32.2                            # ft/s^2
FT_S_PER_MPH = 5280 / 3600          # 1.4667
# (button label, friction coefficient, word used in the text)
SURFACES = (("Dry", 0.7, "dry"), ("Wet", 0.4, "wet"), ("Snow", 0.2, "snowy"), ("Ice", 0.1, "icy"))
MPH_MIN, MPH_MAX, MPH_STEP = 20, 70, 5
TYPICAL_REACTION_S = 1.5
DELAY_MIN_S, DELAY_MAX_S = 1.5, 5.0     # time from Start until the crate appears
FT_PER_PX = 2.0

# --- layout (screen pixels; MPOS's top bar covers y 0..31) -------------------------------
TOP = 32
ROAD_W, ROAD_H = 192, 320 - TOP     # the road view, left side
GRASS = 24                          # grass strip on each side
LINE_W = 4
ASPHALT_X, ASPHALT_W = GRASS, ROAD_W - 2 * GRASS
CENTER_X = ROAD_W // 2 - LINE_W // 2
DASH_LEN, DASH_PERIOD = 10, 24      # px (20 ft dash, 48 ft period)
POST_LEN, POST_PERIOD = 8, 25       # px; a marker post every 50 ft
POST_LX, POST_RX = 10, ROAD_W - 14

CAR_W, CAR_H = 26, 46
CAR_X = 115                         # right lane
CAR_Y = ROAD_H - CAR_H - 20         # top of the car = front bumper, in road coords
CRATE_W, CRATE_H = 30, 20
CRATE_X = CAR_X + CAR_W // 2 - CRATE_W // 2
# the crate appears this far ahead of the car's front bumper (ft); the far end fits on screen
AHEAD_MAX = (CAR_Y - CRATE_H) * FT_PER_PX
AHEAD_MIN = 0.6 * AHEAD_MAX

PANEL_X = ROAD_W + 8
PANEL_W = 480 - PANEL_X - 4
TEXT_W = 480 - 24                   # full-screen text page, 12 px margins
BAR_W = TEXT_W

# --- colors ----------------------------------------------------------------------------
BG = 0x101418
TEXT = 0xE8EDF2
DIM = 0x9AA5B1
GRASS_COLOR = 0x2F6B2F
ASPHALT = 0x4A4F55
WHITE = 0xF2F2F2
CAR_COLOR = 0xD62828
GLASS = 0x1B2A3A
TIRE = 0x111111
CRATE = 0xE0901C
CRATE_EDGE = 0x7A4A0E
REACT_COLOR = 0xF2C94C              # yellow
BRAKE_COLOR = 0xE5484D              # red
BAR_BG = 0x2A3038
GOOD = 0x5BD17A
BAD = 0xFF5A5A
BRAKE_GRAY = 0x6B7280               # live, before it is pressed
BRAKE_RED = 0xC81E1E
BRAKE_DARK = 0x4A0808               # the dark half of the flash while braking
BRAKE_IDLE = 0x3A3F45               # disabled, between runs
BLINK_MS = 200
HOLD_MS = 1000                      # solid red after the stop, before the results


def _box(parent, x, y, w, h, color, radius=0):
    """A plain filled rectangle that takes no input."""
    o = lv.obj(parent)
    o.remove_style_all()
    o.set_pos(x, y)
    o.set_size(w, h)
    o.set_style_bg_color(lv.color_hex(color), 0)
    o.set_style_bg_opa(lv.OPA.COVER, 0)
    if radius:
        o.set_style_radius(radius, 0)
    o.remove_flag(lv.obj.FLAG.CLICKABLE)
    o.remove_flag(lv.obj.FLAG.SCROLLABLE)
    return o


def _label(parent, x, y, text, font=lv.font_montserrat_14, color=TEXT, width=0):
    l = lv.label(parent)
    l.set_pos(x, y)
    if width:
        l.set_width(width)
        l.set_long_mode(lv.label.LONG_MODE.WRAP)
    l.set_style_text_font(font, 0)
    l.set_style_text_color(lv.color_hex(color), 0)
    l.set_text(text)
    return l


def _button(parent, x, y, w, h, text, cb, font=lv.font_montserrat_16):
    b = lv.button(parent)
    b.set_pos(x, y)
    b.set_size(w, h)
    b.add_event_cb(lambda e: cb(), lv.EVENT.CLICKED, None)
    l = lv.label(b)
    l.set_text(text)
    l.set_style_text_font(font, 0)
    l.center()
    return b


def _strip(parent, x, length, period):
    """A tall column of marks, one period taller than the road, to slide down the road.
    Only its y changes while scrolling, so it makes a single dirty area per frame."""
    count = ROAD_H // period + 2
    s = _box(parent, x, -period, LINE_W, count * period, ASPHALT)
    s.set_style_bg_opa(lv.OPA.TRANSP, 0)
    for i in range(count):
        _box(s, 0, i * period, LINE_W, length, WHITE)
    return s


class StoppingDistance(Activity):

    def onCreate(self):
        prefs = SharedPreferences(PREFS)
        self.best_ms = prefs.get_int("best_ms", 0)
        self.mph = prefs.get_int("mph", 45)
        self.surface = prefs.get_int("surface", 0)
        self.timer = None
        self.state = "idle"
        self.scroll_px = None

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(BG), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        self._build_road(screen)
        self._build_setup(screen)
        self.run_page = self._page(screen)
        _label(self.run_page, 4, 30, "Watch the road.\n\nPress BRAKE as soon as\nthe crate appears!",
               lv.font_montserrat_20, TEXT, PANEL_W - 8)

        # BRAKE: big, red, live only during a run. PRESSED (not CLICKED), so the
        # reaction time ends when the finger lands, not when it lifts.
        self.brake = lv.button(screen)
        self.brake.set_pos(PANEL_X, 212)
        self.brake.set_size(PANEL_W, 100)
        self.brake_hex = BRAKE_GRAY
        self.brake.set_style_bg_color(lv.color_hex(BRAKE_GRAY), 0)
        self.brake.set_style_shadow_width(0, 0)     # a shadow makes every flash redraw slower
        self.brake.set_style_bg_color(lv.color_hex(BRAKE_IDLE), lv.STATE.DISABLED)
        self.brake.add_event_cb(lambda e: self._on_brake(), lv.EVENT.PRESSED, None)
        bl = lv.label(self.brake)
        bl.set_text("BRAKE")
        bl.set_style_text_font(lv.font_montserrat_28, 0)
        bl.set_style_text_color(lv.color_hex(WHITE), 0)
        bl.center()
        self.brake.add_state(lv.STATE.DISABLED)

        self._build_text_page(screen)
        self._show_page("setup")
        self.setContentView(screen)

    # --- building the screen -----------------------------------------------------------

    def _build_road(self, screen):
        road = _box(screen, 0, TOP, ROAD_W, ROAD_H, GRASS_COLOR)
        _box(road, ASPHALT_X, 0, ASPHALT_W, ROAD_H, ASPHALT)
        _box(road, ASPHALT_X + 4, 0, LINE_W, ROAD_H, WHITE)
        _box(road, ASPHALT_X + ASPHALT_W - 4 - LINE_W, 0, LINE_W, ROAD_H, WHITE)
        self.strips = (_strip(road, CENTER_X, DASH_LEN, DASH_PERIOD),
                       _strip(road, POST_LX, POST_LEN, POST_PERIOD),
                       _strip(road, POST_RX, POST_LEN, POST_PERIOD))

        # the crate (hidden until it "falls" onto the road)
        self.crate = _box(road, CRATE_X, 0, CRATE_W, CRATE_H, CRATE, radius=2)
        self.crate.set_style_border_color(lv.color_hex(CRATE_EDGE), 0)
        self.crate.set_style_border_width(2, 0)
        self.crate.set_style_border_opa(lv.OPA.COVER, 0)
        _box(self.crate, 0, CRATE_H // 2 - 3, CRATE_W - 4, 2, CRATE_EDGE)
        self.crate.add_flag(lv.obj.FLAG.HIDDEN)

        # the car, seen from above, front (top) bumper at CAR_Y; wheels first so the body
        # covers their inner halves
        for wx in (CAR_X - 3, CAR_X + CAR_W - 3):
            for wy in (CAR_Y + 6, CAR_Y + CAR_H - 16):
                _box(road, wx, wy, 6, 11, TIRE, radius=2)
        car = _box(road, CAR_X, CAR_Y, CAR_W, CAR_H, CAR_COLOR, radius=7)
        _box(car, 3, 9, CAR_W - 6, 9, GLASS, radius=3)          # windshield
        _box(car, 4, CAR_H - 11, CAR_W - 8, 6, GLASS, radius=2)  # rear window

        self.crash = _label(road, 0, 70, "CRASH!", lv.font_montserrat_28, WHITE)
        self.crash.set_style_bg_color(lv.color_hex(0xB00020), 0)
        self.crash.set_style_bg_opa(lv.OPA.COVER, 0)
        self.crash.set_style_pad_all(6, 0)
        self.crash.align(lv.ALIGN.TOP_MID, 0, 70)
        self.crash.add_flag(lv.obj.FLAG.HIDDEN)

    def _page(self, screen):
        p = _box(screen, PANEL_X, TOP + 2, PANEL_W, 172, BG)
        p.set_style_bg_opa(lv.OPA.TRANSP, 0)
        return p

    def _build_setup(self, screen):
        p = self.setup_page = self._page(screen)
        self.speed_label = _label(p, 4, 4, "", lv.font_montserrat_16)
        self.slider = lv.slider(p)
        self.slider.set_range(MPH_MIN // MPH_STEP, MPH_MAX // MPH_STEP)
        self.slider.set_value(self.mph // MPH_STEP, False)
        self.slider.set_pos(12, 32)
        self.slider.set_size(PANEL_W - 24, 14)
        self.slider.add_event_cb(lambda e: self._on_speed(), lv.EVENT.VALUE_CHANGED, None)
        self._on_speed()

        _label(p, 4, 58, "Road surface", lv.font_montserrat_16)
        self.surf = lv.buttonmatrix(p)
        self.surf.set_map([surface[0] for surface in SURFACES] + [""])
        self.surf.set_button_ctrl_all(lv.buttonmatrix.CTRL.CHECKABLE)
        self.surf.set_one_checked(True)
        self.surf.set_button_ctrl(self.surface, lv.buttonmatrix.CTRL.CHECKED)
        self.surf.set_pos(0, 80)
        self.surf.set_size(PANEL_W, 44)
        self.surf.set_style_pad_all(4, 0)
        self.surf.add_event_cb(lambda e: self._on_surface(), lv.EVENT.VALUE_CHANGED, None)

        _button(p, 0, 134, PANEL_W, 36, "Start", self._get_ready)

    def _build_text_page(self, screen):
        """A full-screen page (under the top bar) for text: the instructions before a run
        and the results after it. It covers the road and the controls; its one button
        goes back to them."""
        p = self.text_page = _box(screen, 0, TOP, 480, ROAD_H, BG)
        self.title = _label(p, 12, 8, "", lv.font_montserrat_20, TEXT, TEXT_W)
        self.body = _label(p, 12, 38, "", lv.font_montserrat_16, TEXT, TEXT_W)

        # summary bar: yellow = reaction distance, red = braking, white tick = the crate
        self.bar = _box(p, 12, 194, BAR_W, 14, BAR_BG)
        self.bar_react = _box(self.bar, 0, 0, 1, 14, REACT_COLOR)
        self.bar_brake = _box(self.bar, 0, 0, 1, 14, BRAKE_COLOR)
        self.bar_tick = _box(p, 12, 190, 3, 22, WHITE)
        self.legend = _label(p, 12, 214, "Yellow: reaction   Red: braking   White: the crate",
                             lv.font_montserrat_14, DIM)

        self.back = _button(p, 12, ROAD_H - 42, TEXT_W, 38, "Back", self._on_back)
        self.back_label = self.back.get_child(0)
        self.back_action = None
        p.add_flag(lv.obj.FLAG.HIDDEN)

    def _show_text(self, title, color, body, button, action, bar=False):
        self.title.set_text(title)
        self.title.set_style_text_color(lv.color_hex(color), 0)
        self.body.set_text(body)
        for o in (self.bar, self.bar_tick, self.legend):
            if bar:
                o.remove_flag(lv.obj.FLAG.HIDDEN)
            else:
                o.add_flag(lv.obj.FLAG.HIDDEN)
        self.back_label.set_text(button)
        self.back_action = action
        self.text_page.remove_flag(lv.obj.FLAG.HIDDEN)

    def _on_back(self):
        self.text_page.add_flag(lv.obj.FLAG.HIDDEN)
        action, self.back_action = self.back_action, None
        if action:
            action()

    def _show_page(self, name):
        for page, n in ((self.setup_page, "setup"), (self.run_page, "run")):
            if n == name:
                page.remove_flag(lv.obj.FLAG.HIDDEN)
            else:
                page.add_flag(lv.obj.FLAG.HIDDEN)

    # --- settings ----------------------------------------------------------------------

    def _on_speed(self):
        self.mph = self.slider.get_value() * MPH_STEP
        self.speed_label.set_text("Speed: %d mph  (%d ft/s)" % (self.mph, self.mph * FT_S_PER_MPH + 0.5))

    def _on_surface(self):
        i = self.surf.get_selected_button()
        if 0 <= i < len(SURFACES):
            self.surface = i

    def _get_ready(self):
        word = SURFACES[self.surface][2]
        article = "an" if word[0] in "aeiou" else "a"
        best = "%.2f s" % (self.best_ms / 1000) if self.best_ms else "none yet"
        # a warning paragraph for anything but a dry road
        warning = ("Poor road conditions cause increased stopping distance. "
                   "Consider driving more slowly than usual.\n\n") if self.surface else ""
        self._show_text(
            "Get ready: %d mph on %s %s road" % (self.mph, article, word), TEXT,
            "When you tap the button below, the car drives off. At a random moment a "
            "crate appears on the road ahead. Press BRAKE as fast as you can. "
            "Braking before the crate appears cancels the run.\n\n" + warning +
            "Your best reaction so far: %s\n"
            "The road is drawn at 2 ft per pixel (the car isn't to scale)." % best,
            "Back - start driving", self._start)

    def _save(self, **values):
        e = SharedPreferences(PREFS).edit()
        for k, v in values.items():
            e.put_int(k, v)
        e.commit()

    # --- lifecycle ---------------------------------------------------------------------

    def onResume(self, screen):
        super().onResume(screen)
        if self.timer is None:
            self.timer = lv.timer_create(self._tick, TICK_MS, None)

    def onPause(self, screen):
        super().onPause(screen)
        if self.timer is not None:
            self.timer.delete()
            self.timer = None
        if self.state in ("driving", "obstacle", "braking", "hold"):
            self.state = "idle"
            self.brake.add_state(lv.STATE.DISABLED)
            self.crate.add_flag(lv.obj.FLAG.HIDDEN)
            self._show_page("setup")
            self.text_page.add_flag(lv.obj.FLAG.HIDDEN)

    # --- a run -------------------------------------------------------------------------

    def _start(self):
        self._save(mph=self.mph, surface=self.surface)
        self.v0 = self.mph * FT_S_PER_MPH
        self.decel = SURFACES[self.surface][1] * G
        self.t0 = time.ticks_ms()
        self.appear_ms = int(random.uniform(DELAY_MIN_S, DELAY_MAX_S) * 1000)
        self.ahead = random.uniform(AHEAD_MIN, AHEAD_MAX)
        self.s_obs = None
        self.reaction_s = None
        self.ticks = 0
        self.crate.add_flag(lv.obj.FLAG.HIDDEN)
        self.crash.add_flag(lv.obj.FLAG.HIDDEN)
        self._show_page("run")
        self._brake_color(BRAKE_GRAY)
        self.brake.remove_state(lv.STATE.DISABLED)
        self.state = "driving"

    def _elapsed(self, since, now=None):
        if now is None:
            now = time.ticks_ms()
        return time.ticks_diff(now, since) / 1000

    def _on_brake(self):
        now = time.ticks_ms()
        if self.state == "driving":
            # pressed before the crate appeared
            self._finish(early=True)
        elif self.state == "obstacle":
            self.reaction_s = self._elapsed(self.t_seen, now)
            self.t_brake = now
            self.s_brake = self.s_seen + self.v0 * self.reaction_s
            # stays enabled (so it keeps its colors); presses while braking are ignored
            self._brake_color(BRAKE_RED)
            self.state = "braking"

    def _tick(self, _timer):
        st = self.state
        if st not in ("driving", "obstacle", "braking", "hold"):
            return
        now = time.ticks_ms()
        if st == "hold":
            if time.ticks_diff(now, self.t_hold) >= HOLD_MS:
                self.state = "done"
                self.brake.add_state(lv.STATE.DISABLED)
                self._show_page("setup")
                self._show_text(*self.pending)
            return
        self.ticks += 1
        if st == "driving":
            s = self.v0 * self._elapsed(self.t0, now)
            if time.ticks_diff(now, self.t0) >= self.appear_ms:
                self.s_seen = s
                self.s_obs = s + self.ahead
                self._move_road(s)
                self.crate.remove_flag(lv.obj.FLAG.HIDDEN)
                self.t_seen = time.ticks_ms()
                self.state = "obstacle"
                return
        elif st == "obstacle":
            s = self.s_seen + self.v0 * self._elapsed(self.t_seen, now)
            if s >= self.s_obs:          # never braked
                self._move_road(self.s_obs)
                self._finish(crash_mph=self.mph)
                return
        else:
            # BRAKE flashes red while the car slows (red first: it lit up on the press)
            self._brake_color(BRAKE_DARK if time.ticks_diff(now, self.t_brake) // BLINK_MS % 2
                              else BRAKE_RED)
            tb = self._elapsed(self.t_brake, now)
            t_stop = self.v0 / self.decel
            if tb >= t_stop:
                tb = t_stop
            s = self.s_brake + self.v0 * tb - self.decel * tb * tb / 2
            if s >= self.s_obs:
                self._move_road(self.s_obs)
                room = self.s_obs - self.s_brake
                v_hit = math.sqrt(max(self.v0 * self.v0 - 2 * self.decel * room, 0))
                self._finish(crash_mph=v_hit / FT_S_PER_MPH)
                return
            if tb >= t_stop:
                self._move_road(s)
                self._finish()
                return
        self._move_road(s)

    def _move_road(self, s):
        """Scroll the road so the car has gone s ft; place the crate if it's out."""
        px = int(s / FT_PER_PX)
        if px != self.scroll_px:
            self.scroll_px = px
            self.strips[0].set_y(-DASH_PERIOD + px % DASH_PERIOD)
            y = -POST_PERIOD + px % POST_PERIOD
            self.strips[1].set_y(y)
            self.strips[2].set_y(y)
        if self.s_obs is not None:
            gap = max(self.s_obs - s, 0)
            self.crate.set_y(int(CAR_Y - gap / FT_PER_PX - CRATE_H + 0.5))

    # --- results -----------------------------------------------------------------------

    def _brake_color(self, color):
        """Set BRAKE's color; only redraws on a change (the wide button is costly to redraw
        in landscape)."""
        if color != self.brake_hex:
            self.brake_hex = color
            self.brake.set_style_bg_color(lv.color_hex(color), 0)

    def _finish(self, early=False, crash_mph=None):
        self.run_s = self._elapsed(self.t0)      # for checking the frame rate
        _, mu, word = SURFACES[self.surface]
        v = self.v0
        braking = v * v / (2 * self.decel)
        typical = v * TYPICAL_REACTION_S + braking

        if early:
            self._show_page("setup")
            self.state = "done"
            self.brake.add_state(lv.STATE.DISABLED)
            self._show_text("Too early!", BAD,
                            "You braked before anything was on the road.\n"
                            "Wait for the crate to appear, then brake.",
                            "Back", None)
            return

        lines = ["%d mph = %.0f ft/s, %s road (friction %.1f)" % (self.mph, v, word, mu),
                 "Crate appeared %.0f ft ahead" % self.ahead]
        if self.reaction_s is None:
            lines.append("No brake before reaching the crate")
            react = self.ahead
        else:
            ms = int(self.reaction_s * 1000 + 0.5)
            react = v * self.reaction_s
            lines.append("Reaction %.2f s x %.0f ft/s = %.0f ft" % (self.reaction_s, v, react))
            if self.best_ms == 0 or ms < self.best_ms:
                self.best_ms = ms
                self._save(best_ms=ms)
        lines.append("Braking %.0f^2 / (2 x %.1f) = %.0f ft" % (v, self.decel, braking))
        if self.reaction_s is not None:
            lines.append("Stopping distance %.0f ft" % (react + braking))
        lines.append("Typical driver (1.5 s reaction): %.0f ft" % typical)
        if self.best_ms:
            lines.append("Your best reaction: %.2f s" % (self.best_ms / 1000))

        if crash_mph is None:
            title = "Stopped %.0f ft short of the crate" % (self.ahead - react - braking)
            color = GOOD
        else:
            self.crash.remove_flag(lv.obj.FLAG.HIDDEN)
            title, color = "Crash! You hit the crate at %.0f mph" % crash_mph, BAD
        self._bar(react, braking)
        # the car has stopped: BRAKE solid red for HOLD_MS, then the results (from _tick)
        self._brake_color(BRAKE_RED)
        self.pending = (title, color, "\n".join(lines), "Back", None, True)
        self.t_hold = time.ticks_ms()
        self.state = "hold"

    def _bar(self, react, braking=0):
        if self.reaction_s is None:
            braking = 0
        scale = BAR_W / (max(react + braking, self.ahead) * 1.05)
        rw = max(int(react * scale), 1)
        bw = max(int(braking * scale), 1) if braking else 0
        self.bar_react.set_width(rw)
        self.bar_brake.set_x(rw)
        self.bar_brake.set_width(bw)
        if bw:
            self.bar_brake.remove_flag(lv.obj.FLAG.HIDDEN)
        else:
            self.bar_brake.add_flag(lv.obj.FLAG.HIDDEN)
        self.bar_tick.set_x(12 + min(int(self.ahead * scale), BAR_W - 3))
