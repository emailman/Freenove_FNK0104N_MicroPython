"""Gravity Funnel for MicroPythonOS on the FNK0104N.

A port of "Project 15.py", a Python turtle program.

Looking straight down into a funnel with a hole in the middle. Ten balls wait in a
tray. Tap Drop Ball to move the ball at the left end of the tray. It goes up the riser
and along the chute, and the other balls move over to fill its spot.

The ball moves at the same speed until it reaches the top of the funnel. Then it
spirals down toward the hole, going faster and faster, until it falls in. One second
later, it magically appears at the right end of the tray!

The ball draws its path in the funnel, in its own color. The path is erased when the
ball falls in the hole. Tap the Track button to turn the path on or off.

While the ball is in the funnel, the speaker plays a tone. The closer the ball is to the
hole, the higher the pitch! The tone stops when the ball falls in.

Two things make the ball spiral:
Gravity pulls the ball toward the hole. The funnel gets steeper near the hole, so the
pull gets stronger there.
Friction slows the ball a tiny bit, so it can't stay in the same circle. It slides
closer to the hole, where gravity speeds it up again!

Try changing START_SPEED, GRAVITY, and FRICTION to see what happens!

What changed from the turtle version:
- The settings, sizes and math are the same, but the tray and the buttons moved to the
  left of the funnel, because this screen is wide (480x320) instead of square.
- On this screen y gets bigger going DOWN (in turtle it gets bigger going up).
- The funnel and the path are pixels in a picture (an RGB565 buffer in an lv.image).
  Drawing a bit of path changes a few pixels, and erasing it copies back a clean
  picture. The balls are lv.obj circles on top.
- The physics still takes 20 ms steps. If the screen can't redraw that often, a tick
  takes 2 or more steps, so the ball's speed on screen stays right.
- The tone is new. funnel_tone.py makes the sound.
"""

import gc
import math
import random
import time

import lvgl as lv
from mpos import Activity

from funnel_tone import Tone  # this app's folder is on sys.path while the app loads

# milliseconds between steps of the animation
DELAY = 20
# 1000 milliseconds in a second, so 50 steps
STEPS_PER_SECOND = 1000 / DELAY
# the most steps to catch up on in one tick
MAX_STEPS = 5

# milliseconds before a ball that fell in the hole is back in the tray
RETURN_DELAY = 1000

# Ball settings (try changing these!)
START_SPEED = 200  # speed in the riser and the chute, in pixels/sec
GRAVITY = 267      # the pull at the edge of the funnel, in pixels/sec^2
FRICTION = 0.06    # the part of its speed the ball loses each second

# The animation moves the ball in steps, not seconds, so change these to "per step".
# GRAVITY changes the speed every second, so divide by 50 twice.
START_SPEED_PER_STEP = START_SPEED / STEPS_PER_SECOND
GRAVITY_PER_STEP = GRAVITY / STEPS_PER_SECOND / STEPS_PER_SECOND
FRICTION_PER_STEP = FRICTION / STEPS_PER_SECOND

# The funnel: where its middle is, and how big it is, in pixels
MIDDLE_X = 334
MIDDLE_Y = 176
FUNNEL_RADIUS = 140
HOLE_RADIUS = 20
BALL_RADIUS = 6

# The picture of the funnel: a square, just under MPOS's 32 px top bar
PICTURE_SIZE = 288
PICTURE_X = MIDDLE_X - PICTURE_SIZE // 2
PICTURE_Y = MIDDLE_Y - PICTURE_SIZE // 2

# The tray has 10 spots that are 18 wide, so it's 180 wide
BALL_SPACING = 18
TRAY_LEFT = 8
TRAY_RIGHT = 188
TRAY_TOP = 290
TRAY_BOTTOM = 312
TRAY_Y = 301  # halfway between the top and the bottom

# The riser goes straight up from the first spot in the tray to the chute
RISER_LEFT = TRAY_LEFT
RISER_RIGHT = TRAY_LEFT + BALL_SPACING

# The chute goes from the top of the riser to the top center of the funnel
CHUTE_RIGHT = MIDDLE_X
CHUTE_TOP = MIDDLE_Y - FUNNEL_RADIUS  # touches the top of the funnel
CHUTE_BOTTOM = CHUTE_TOP + 18
CHUTE_Y = CHUTE_TOP + 9               # halfway between the walls

# The buttons, in the space between the riser and the funnel
BUTTON_X = 42
BUTTON_W = 136
BUTTON_H = 56
DROP_Y = 100
TRACK_Y = 176

# Colors (the same ones turtle uses for these names)
BLACK = 0x000000
LIGHTBLUE = 0xADD8E6
SILVER = 0xC0C0C0
TAN = 0xD2B48C
LIGHTGREEN = 0x90EE90
LIGHTPINK = 0xFFB6C1
BALL_COLORS = (
    0xFF0000,  # red
    0xFFA500,  # orange
    0xFFFF00,  # yellow
    0x32CD32,  # limegreen
    0x0000FF,  # blue
    0x800080,  # purple
    0xFF69B4,  # hotpink
    0xFFFFFF,  # white
    0x8B4513,  # saddlebrown
    0x00FFFF,  # cyan
)


def rgb565(color):
    """Change a 0xRRGGBB color to the 2 bytes the picture uses."""
    v = ((color >> 8) & 0xF800) | ((color >> 5) & 0x07E0) | ((color >> 3) & 0x1F)
    return bytes((v & 0xFF, v >> 8))


def mix(under, over, amount):
    """Mix two colors. amount 0 is all under, and 1 is all over."""
    result = 0
    for shift in (16, 8, 0):
        a = (under >> shift) & 0xFF
        b = (over >> shift) & 0xFF
        result |= int(a + (b - a) * amount + 0.5) << shift
    return result


def put(view, k, data):
    """Copy data into the picture, starting at byte k.

    view[k:k + len(data)] = data would do the same thing, but MicroPython then also
    moves every byte after it: 11 ms for one dot! Taking a small piece of the view
    first, and filling all of that piece, takes 0.05 ms.
    """
    view[k:k + len(data)][:] = data


def draw_disc(view, radius, under, color):
    """Draw a filled circle with smooth edges in the middle of the picture."""
    middle = PICTURE_SIZE // 2
    solid = rgb565(color)
    # rows come in pairs, the same distance above and below the middle,
    # and so do the pixels to the left and right of it
    for row in range(int(radius + 1)):
        dy = row + 0.5
        inside = (radius - 0.5) ** 2 - dy * dy
        full = int(math.sqrt(inside) + 0.5) if inside > 0 else 0
        edge = []
        x = full
        while True:
            coverage = radius + 0.5 - math.sqrt((x + 0.5) ** 2 + dy * dy)
            if coverage <= 0:
                break
            edge.append((x, rgb565(mix(under, color, min(coverage, 1)))))
            x += 1
        span = solid * (2 * full)
        for y in (middle + row, middle - 1 - row):
            start = y * PICTURE_SIZE + middle
            if full:
                k = (start - full) * 2
                put(view, k, span)
            for x, c in edge:
                k = (start + x) * 2
                put(view, k, c)
                k = (start - 1 - x) * 2
                put(view, k, c)


def make_funnel():
    """Draw the silver funnel, with a black outline and a black hole."""
    buf = bytearray(rgb565(LIGHTBLUE) * (PICTURE_SIZE * PICTURE_SIZE))
    view = memoryview(buf)
    draw_disc(view, FUNNEL_RADIUS + 2, LIGHTBLUE, BLACK)
    draw_disc(view, FUNNEL_RADIUS, BLACK, SILVER)
    draw_disc(view, HOLE_RADIUS, SILVER, BLACK)
    return buf


def make_box(parent, left, top, right, bottom, color):
    """Make a plain filled rectangle."""
    box = lv.obj(parent)
    box.remove_style_all()
    box.set_pos(left, top)
    box.set_size(right - left, bottom - top)
    box.set_style_bg_color(lv.color_hex(color), 0)
    box.set_style_bg_opa(lv.OPA.COVER, 0)
    box.remove_flag(lv.obj.FLAG.SCROLLABLE)
    box.remove_flag(lv.obj.FLAG.CLICKABLE)
    return box


class Ball:
    """One ball: its color, where it is, and its circle on the screen."""

    def __init__(self, parent, color):
        self.color = color
        self.x = self.y = 0.0
        self.shown = None
        size = 2 * BALL_RADIUS
        self.circle = make_box(parent, 0, 0, size, size, color)
        self.circle.set_style_radius(lv.RADIUS_CIRCLE, 0)
        self.circle.set_style_border_width(1, 0)
        self.circle.set_style_border_color(lv.color_hex(BLACK), 0)
        self.circle.set_style_border_opa(lv.OPA.COVER, 0)

    def goto(self, x, y):
        self.x = x
        self.y = y

    def show(self):
        """Move the circle to where the ball is now."""
        spot = (int(self.x + 0.5) - BALL_RADIUS, int(self.y + 0.5) - BALL_RADIUS)
        if spot != self.shown:
            self.shown = spot
            self.circle.set_pos(spot[0], spot[1])


class GravityFunnel(Activity):

    def onCreate(self):
        self.timer = None
        self.last_ms = 0
        self.velocity_x = 0.0
        self.velocity_y = 0.0
        self.return_steps = 0
        self.pen = None  # where the path has been drawn to
        self.tone = Tone()

        # Where the ball is now: 'tray', 'riser', 'chute', 'funnel', or 'hole'
        self.ball_place = 'tray'
        # Does the ball draw its path? The Track button changes this.
        self.track_on = True

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(LIGHTBLUE), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        # The clean picture is for erasing the path. The descriptor doesn't own the
        # pixels, so keep them in self too.
        self.clean = make_funnel()
        self.pixels = bytearray(self.clean)
        self.view = memoryview(self.pixels)  # for put()
        self.picture_dsc = lv.image_dsc_t({
            "header": {"magic": lv.IMAGE_HEADER_MAGIC, "w": PICTURE_SIZE,
                       "h": PICTURE_SIZE, "stride": PICTURE_SIZE * 2,
                       "cf": lv.COLOR_FORMAT.RGB565},
            "data_size": len(self.pixels),
            "data": self.pixels,
        })
        self.picture = lv.image(screen)
        self.picture.set_src(self.picture_dsc)
        self.picture.set_pos(PICTURE_X, PICTURE_Y)
        self.area = lv.area_t()

        self._make_tray(screen)
        self._make_button(screen, DROP_Y, self._on_drop).set_text('Drop Ball')
        self.track_label = self._make_button(screen, TRACK_Y, self._on_track)
        self._show_track_button()

        # Mix up the colors, so they're in a different order every time
        colors = list(BALL_COLORS)
        self.balls = []
        while colors:
            color = colors.pop(random.randrange(len(colors)))
            self.balls.append(Ball(screen, color))
        # The ball that rolls. _on_drop() changes this to the next ball.
        self.ball = self.balls[0]
        self._line_up_balls()

        self.setContentView(screen)

    def _make_tray(self, screen):
        """Make the tray, the riser and the chute: tan strips with 3 px black walls."""
        make_box(screen, TRAY_LEFT - 1, TRAY_TOP - 1, TRAY_RIGHT + 2, TRAY_BOTTOM + 2, BLACK)
        make_box(screen, TRAY_LEFT + 2, TRAY_TOP + 2, TRAY_RIGHT - 1, TRAY_BOTTOM - 1, TAN)
        # The riser goes 3 into the tray, to make an opening in the tray's top wall.
        # The ends have no walls, so the ball can roll in and out.
        make_box(screen, RISER_LEFT, CHUTE_TOP, RISER_RIGHT, TRAY_TOP + 3, TAN)
        make_box(screen, RISER_LEFT, CHUTE_TOP, CHUTE_RIGHT, CHUTE_BOTTOM, TAN)
        # The outside wall: the left side and the top
        make_box(screen, RISER_LEFT - 1, CHUTE_TOP - 1, RISER_LEFT + 2, TRAY_TOP + 3, BLACK)
        make_box(screen, RISER_LEFT - 1, CHUTE_TOP - 1, CHUTE_RIGHT, CHUTE_TOP + 2, BLACK)
        # The inside wall: the right side and the bottom
        make_box(screen, RISER_RIGHT - 1, CHUTE_BOTTOM - 1, RISER_RIGHT + 2, TRAY_TOP + 2, BLACK)
        make_box(screen, RISER_RIGHT - 1, CHUTE_BOTTOM - 1, CHUTE_RIGHT, CHUTE_BOTTOM + 2, BLACK)

    def _make_button(self, screen, y, callback):
        """Make a button, and return its label."""
        button = lv.button(screen)
        button.set_pos(BUTTON_X, y)
        button.set_size(BUTTON_W, BUTTON_H)
        button.set_style_radius(6, 0)
        button.set_style_shadow_width(0, 0)
        button.set_style_bg_color(lv.color_hex(LIGHTGREEN), 0)
        button.set_style_border_width(3, 0)
        button.set_style_border_color(lv.color_hex(BLACK), 0)
        button.add_event_cb(callback, lv.EVENT.CLICKED, None)
        label = lv.label(button)
        label.set_style_text_font(lv.font_montserrat_20, 0)
        label.set_style_text_color(lv.color_hex(BLACK), 0)
        label.center()
        return label

    # --- lifecycle: the ball only rolls while the app is on the screen ---

    def onResume(self, screen):
        super().onResume(screen)
        self.tone.open()
        if self.ball_place == 'funnel':
            self._play_tone()
        if self.timer is None:
            self.last_ms = time.ticks_ms()
            self.timer = lv.timer_create(self._tick, DELAY, None)

    def onPause(self, screen):
        super().onPause(screen)
        if self.timer is not None:
            self.timer.delete()
            self.timer = None
        self.tone.close()

    # --- buttons ---------------------------------------------------------

    def _on_drop(self, event):
        """Take the first ball out of the tray and start it up the riser."""
        # Only one ball at a time: wait until the last ball is back in the tray
        if self.ball_place != 'tray':
            return
        # Clean up memory now, while nothing is moving. It takes 0.15 seconds, and if
        # MicroPython had to do it during the roll, the tone could skip.
        gc.collect()
        self.ball = self.balls.pop(0)
        # Start out moving straight up
        self.velocity_x = 0.0
        self.velocity_y = -START_SPEED_PER_STEP
        self.ball_place = 'riser'

    def _on_track(self, event):
        """Turn the path off if it's on, or on if it's off."""
        self.track_on = not self.track_on
        self._show_track_button()
        # If a ball is in the funnel, change its path right now
        if self.ball_place == 'funnel':
            if self.track_on:
                self._start_track()
            else:
                self._erase_track()

    def _show_track_button(self):
        """Show the Track button: green for on, or pink for off."""
        self.track_label.set_text('Track: ON' if self.track_on else 'Track: OFF')
        color = LIGHTGREEN if self.track_on else LIGHTPINK
        self.track_label.get_parent().set_style_bg_color(lv.color_hex(color), 0)

    # --- the path --------------------------------------------------------

    def _start_track(self):
        """Start drawing a path from where the ball is, in the ball's color."""
        self.pen = (self.ball.x, self.ball.y)
        self.pen_color = rgb565(self.ball.color) * 2  # 2 pixels wide

    def _draw_track(self):
        """Draw the path from where the pen is to where the ball is."""
        x0, y0 = self.pen
        x1, y1 = self.pen = (self.ball.x, self.ball.y)
        dx, dy = x1 - x0, y1 - y0
        dots = int(max(abs(dx), abs(dy))) + 1
        view = self.view
        color = self.pen_color
        row = PICTURE_SIZE * 2
        for i in range(1, dots + 1):
            # the top left of a 2x2 dot
            x = int(x0 + dx * i / dots - 0.5) - PICTURE_X
            y = int(y0 + dy * i / dots - 0.5) - PICTURE_Y
            if 0 <= x < PICTURE_SIZE - 1 and 0 <= y < PICTURE_SIZE - 1:
                k = y * row + x * 2
                put(view, k, color)
                put(view, k + row, color)
        # Tell LVGL which part of the screen changed
        area = self.area
        area.x1 = int(min(x0, x1)) - 2
        area.y1 = int(min(y0, y1)) - 2
        area.x2 = int(max(x0, x1)) + 2
        area.y2 = int(max(y0, y1)) + 2
        self.picture.invalidate_area(area)

    def _erase_track(self):
        """Put the clean picture back."""
        if self.pen is not None:
            self.pen = None
            self.view[:] = self.clean
            self.picture.invalidate()

    # --- the animation ---------------------------------------------------

    def _line_up_balls(self):
        """Put every ball in the list in its spot in the tray."""
        # The middle of the first spot is half a spot from the tray's edge
        x = TRAY_LEFT + BALL_SPACING / 2
        for tray_ball in self.balls:
            tray_ball.goto(x, TRAY_Y)
            tray_ball.show()
            # The next ball goes one spot to the right
            x += BALL_SPACING

    def _tick(self, timer):
        """Move the ball as many 20 ms steps as it's time for."""
        steps = time.ticks_diff(time.ticks_ms(), self.last_ms) // DELAY
        if steps <= 0:
            return
        if steps > MAX_STEPS:
            steps = MAX_STEPS
            self.last_ms = time.ticks_ms()
        else:
            self.last_ms = time.ticks_add(self.last_ms, steps * DELAY)
        if self.ball_place == 'tray':
            return
        for _ in range(steps):
            self._step()
        self.ball.show()
        if self.ball_place == 'funnel':
            self._play_tone()

    def _play_tone(self):
        """Play a higher pitch the closer the ball is to the hole."""
        to_x = MIDDLE_X - self.ball.x
        to_y = MIDDLE_Y - self.ball.y
        from_middle = math.sqrt(to_x * to_x + to_y * to_y)
        # 0 at the edge of the funnel, and 1 at the edge of the hole
        self.tone.play((FUNNEL_RADIUS - from_middle) / (FUNNEL_RADIUS - HOLE_RADIUS))

    def _step(self):
        """Move the ball one step, wherever it is."""
        if self.ball_place == 'riser':
            self._move_up_riser()
        elif self.ball_place == 'chute':
            self._roll_in_chute()
        elif self.ball_place == 'funnel':
            self._roll_in_funnel()
        elif self.ball_place == 'hole':
            self.return_steps -= 1
            if self.return_steps <= 0:
                self._return_ball()

    def _move_up_riser(self):
        ball = self.ball
        y = ball.y + self.velocity_y

        # When the ball is one spot above the tray, it's out of the way,
        # so the other 9 balls each move one spot to the left
        if ball.y > TRAY_Y - BALL_SPACING >= y:
            self._line_up_balls()

        # At the top of the riser, turn right into the chute.
        # The ball keeps the same speed.
        if y <= CHUTE_Y:
            y = CHUTE_Y
            self.velocity_x = START_SPEED_PER_STEP
            self.velocity_y = 0.0
            self.ball_place = 'chute'
        ball.goto(ball.x, y)

    def _roll_in_chute(self):
        """Nothing changes velocity_x here, so the ball's speed stays the same."""
        ball = self.ball
        x = ball.x + self.velocity_x

        # At the end of the chute, the ball is at the top center of the funnel,
        # and gravity takes over
        if x >= CHUTE_RIGHT:
            x = CHUTE_RIGHT
            self.ball_place = 'funnel'
        ball.goto(x, ball.y)

        # Start drawing the ball's path when it gets to the funnel
        if self.ball_place == 'funnel' and self.track_on:
            self._start_track()

    def _roll_in_funnel(self):
        """Move the ball one step along its spiral."""
        ball = self.ball

        # How far is the ball from the middle of the hole?
        to_x = MIDDLE_X - ball.x
        to_y = MIDDLE_Y - ball.y
        from_middle = math.sqrt(to_x * to_x + to_y * to_y)

        # Gravity pulls harder when the ball is closer to the hole.
        # Half as far away means 4 times the pull!
        pull = GRAVITY_PER_STEP * (FUNNEL_RADIUS / from_middle) ** 2

        # Split the pull into a left-right part and an up-down part, so that together
        # they point at the hole. Gravity changes the ball's velocity.
        self.velocity_x += pull * to_x / from_middle
        self.velocity_y += pull * to_y / from_middle

        # Friction takes away a tiny part of the velocity
        self.velocity_x -= self.velocity_x * FRICTION_PER_STEP
        self.velocity_y -= self.velocity_y * FRICTION_PER_STEP

        # Move the ball, and draw the next piece of its path
        ball.goto(ball.x + self.velocity_x, ball.y + self.velocity_y)
        if self.track_on:
            self._draw_track()

        # Did the ball fall in the hole? Or did it fly out of the funnel?
        # (That can happen if START_SPEED is too fast.)
        to_x = MIDDLE_X - ball.x
        to_y = MIDDLE_Y - ball.y
        from_middle = math.sqrt(to_x * to_x + to_y * to_y)
        if from_middle < HOLE_RADIUS or from_middle > FUNNEL_RADIUS + BALL_RADIUS:
            self._finish_roll()

    def _finish_roll(self):
        """Hide the ball, stop its tone and erase its path. It's back in the tray 1 second later."""
        self.ball_place = 'hole'
        self.tone.silence()
        self.return_steps = RETURN_DELAY // DELAY
        self.ball.circle.add_flag(lv.obj.FLAG.HIDDEN)
        self._erase_track()

    def _return_ball(self):
        """Put the ball back in the tray, at the right end."""
        self.ball_place = 'tray'
        self.balls.append(self.ball)
        self._line_up_balls()
        self.ball.circle.remove_flag(lv.obj.FLAG.HIDDEN)
