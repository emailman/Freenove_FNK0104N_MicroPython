"""Tilt Table for MicroPythonOS on the FNK0104N
Tilt the board to roll a ball around in a square.

A simplified edu.ericm.imu1 (Tilt Maze): no maze, no goal, no clock.
Just a ball rolling on a 256 px square table centered on the 480x320
screen (it fits exactly under MPOS's 32 px top bar),
bouncing off the table's edges.

The board has no IMU of its own, so this uses a GY-521
(MPU-6050, address 0x68) on the P4 "I2C" header, taped flat to the board,
through the mpu6050.py driver copied into this app folder.
The I2C bus is the one the board file already opened
(touch and the codec share it; host 0 can't be opened twice),
taken from sys.modules so the board file isn't run again.

When the app opens (and whenever it comes back to the foreground,
or Level/Center is tapped) the current position is zeroed as level
and the ball goes back to the center.  Hold the board the way you
want "flat" to be for the first half-second.

Everything runs off one lv.timer (TICK_MS) on the LVGL thread.
Only the ball moves, so plain LVGL objects are fast enough.
"""

import math
import sys
import time

import lvgl as lv
from mpos import Activity

import mpu6050  # this app's folder is on sys.path while the app loads

BOARD_MODULE = "mpos.board.freenove_fnk0104n"
MPU_ADDRESS = 0x68

SCREEN_W, SCREEN_H = 480, 320
SIZE = 256                          # table side, border included
EDGE = 4                            # border width
TABLE_X = (SCREEN_W - SIZE) // 2    # 112
TABLE_Y = (SCREEN_H - SIZE) // 2    # 32, just under MPOS's top bar
INNER = SIZE - 2 * EDGE             # the floor the ball rolls on
BALL_R = 12

TICK_MS = 30
CALIB_TICKS = 10                    # show "Hold level..." timer
CALIB_SAMPLES = 50
# Screen axis <- (sensor accel index, sign)
AXIS_X = (0, -1)
AXIS_Y = (1, 1)
DEAD_ZONE = 0.02                    # g
ACCEL_PX = 1500.0                   # px/s^2 per g of tilt
FRICTION = 0.985                    # velocity multiplier per tick
MAX_SPEED = 600.0                   # px/s
BOUNCE = 0.4

BG = 0x101418                       # dark gray
FLOOR = 0x14532D                    # dark green
EDGE_COLOR = 0x8FB3D9               # light blue
BALL_COLOR = 0xF97362               # salmon
TEXT = 0xE8EDF2                     # off-white


class TiltTable(Activity):

    def onCreate(self):
        self.mpu = None
        self.timer = None
        self.state = "no_sensor"

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(BG), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        # status text in the left margin
        self.info = lv.label(screen)
        self.info.set_width(TABLE_X - 16)
        self.info.set_long_mode(lv.label.LONG_MODE.WRAP)
        self.info.set_pos(8, TABLE_Y + 8)
        self.info.set_style_text_font(lv.font_montserrat_16, 0)
        self.info.set_style_text_color(lv.color_hex(TEXT), 0)
        self.info.set_text("")

        # re-level (and re-center) button in the right margin
        level = lv.button(screen)
        level.set_size(SCREEN_W - TABLE_X - SIZE - 8, 36)
        level.set_pos(TABLE_X + SIZE + 4, TABLE_Y + 8)
        level.set_style_pad_hor(2, 0)
        level.add_event_cb(lambda e: self._start_calibration(),
                           lv.EVENT.CLICKED, None)
        ll = lv.label(level)
        ll.set_text("Level/Center")
        ll.set_style_text_font(lv.font_montserrat_14, 0)
        ll.center()

        # the table: border drawn as the box's own border,
        # floor inside it
        table = lv.obj(screen)
        table.remove_style_all()
        table.set_pos(TABLE_X, TABLE_Y)
        table.set_size(SIZE, SIZE)
        table.set_style_bg_color(lv.color_hex(FLOOR), 0)
        table.set_style_bg_opa(lv.OPA.COVER, 0)
        table.set_style_border_color(lv.color_hex(EDGE_COLOR), 0)
        table.set_style_border_width(EDGE, 0)
        table.set_style_border_opa(lv.OPA.COVER, 0)
        table.remove_flag(lv.obj.FLAG.SCROLLABLE)
        table.remove_flag(lv.obj.FLAG.CLICKABLE)

        # ball position is in floor coordinates (0..INNER),
        # placed relative to the table
        self.x = self.y = INNER / 2
        self.vx = self.vy = 0.0
        self.ball = lv.obj(table)
        self.ball.remove_style_all()
        self.ball.set_size(2 * BALL_R, 2 * BALL_R)
        self.ball.set_style_radius(lv.RADIUS_CIRCLE, 0)
        self.ball.set_style_bg_color(lv.color_hex(BALL_COLOR), 0)
        self.ball.set_style_bg_opa(lv.OPA.COVER, 0)
        self.ball.remove_flag(lv.obj.FLAG.CLICKABLE)
        self.shown = None
        self._move_ball()

        self.setContentView(screen)

    def _set_info(self, text):
        if self.info.get_text() != text:
            self.info.set_text(text)

    # --- lifecycle ---------------------------------------

    def onResume(self, screen):
        super().onResume(screen)
        if self.mpu is None:
            try:
                bus = sys.modules[BOARD_MODULE].i2c_bus
                self.mpu = mpu6050.MPU6050(bus, MPU_ADDRESS)
            except Exception as e:
                print("Tilt Table: no MPU-6050:", e)
                self.mpu = None
                self.state = "no_sensor"
                self._set_info("Connect the GY-521 to the I2C header")
                return
        self._start_calibration()
        if self.timer is None:
            self.last_ms = time.ticks_ms()
            self.timer = lv.timer_create(self._tick, TICK_MS, None)

    def onPause(self, screen):
        super().onPause(screen)
        if self.timer is not None:
            self.timer.delete()
            self.timer = None

    def _start_calibration(self):
        if self.mpu is None:
            return
        self.state = "calib"
        self.calib_left = CALIB_TICKS
        self.vx = self.vy = 0.0
        self._set_info("Hold level...")

    # --- loop --------------------------------------------

    def _tick(self, _timer):
        now = time.ticks_ms()
        dt = min(time.ticks_diff(now, self.last_ms), 100) / 1000
        self.last_ms = now
        try:
            if self.state == "calib":
                self.calib_left -= 1
                if self.calib_left <= 0:
                    self.mpu.calibrate(samples=CALIB_SAMPLES,
                                       zero_level=True)
                    # don't count the calibration pause
                    self.last_ms = time.ticks_ms()
                    self.state = "play"
                    self._center_ball()
                    self._set_info("Tilt to roll")
                return
            if self.state != "play":
                return
            a = self.mpu.read()[0]
        except OSError as e:
            print("Tilt Table: I2C error:", e)
            return
        self._step(a, dt)

    def _center_ball(self):
        self.x = self.y = INNER / 2
        self.vx = self.vy = 0.0
        self._move_ball()

    def _step(self, a, dt):
        ax = a[AXIS_X[0]] * AXIS_X[1]
        ay = a[AXIS_Y[0]] * AXIS_Y[1]
        if abs(ax) < DEAD_ZONE:
            ax = 0.0
        if abs(ay) < DEAD_ZONE:
            ay = 0.0
        self.vx = (self.vx + ax * ACCEL_PX * dt) * FRICTION
        self.vy = (self.vy + ay * ACCEL_PX * dt) * FRICTION
        speed = math.sqrt(self.vx * self.vx + self.vy * self.vy)
        if speed > MAX_SPEED:
            self.vx *= MAX_SPEED / speed
            self.vy *= MAX_SPEED / speed
        # An open square needs no substeps:
        # clamping to the edges can't tunnel.
        self.x += self.vx * dt
        self.y += self.vy * dt
        lo, hi = BALL_R, INNER - BALL_R
        if self.x < lo:
            self.x = lo
            self.vx = abs(self.vx) * BOUNCE
        elif self.x > hi:
            self.x = hi
            self.vx = -abs(self.vx) * BOUNCE
        if self.y < lo:
            self.y = lo
            self.vy = abs(self.vy) * BOUNCE
        elif self.y > hi:
            self.y = hi
            self.vy = -abs(self.vy) * BOUNCE
        self._move_ball()

    def _move_ball(self):
        pos = (int(self.x + 0.5), int(self.y + 0.5))
        if pos != self.shown:
            self.shown = pos
            # children of a bordered object are placed inside the border
            self.ball.set_pos(pos[0] - BALL_R, pos[1] - BALL_R)
