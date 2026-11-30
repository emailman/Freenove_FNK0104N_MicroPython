"""Echo: a melody memory game for MicroPythonOS on the FNK0104N.

Five xylophone bars, each with its own pentatonic note. The game plays a tune one
note longer each round; tap the bars back in the same order. A wrong bar, or no
tap for INPUT_TIMEOUT_MS, ends the game. The best round is kept in the
edu.ericm.echo preferences.

The tones are WAV files next to this script (tone0..4.wav, fail.wav: 44.1 kHz
16-bit mono), played through MPOS's AudioManager. The speaker output stays warm
between plays (warm_ms in the board file), so a tone starts ~55 ms after start().
All timing runs off one lv.timer on the LVGL thread; nothing touches LVGL from the
audio threads.
"""
import random
import time

import lvgl as lv
from mpos import Activity, AudioManager, SharedPreferences

PREFS = "edu.ericm.echo"
APP_DIR = "/apps/edu.ericm.echo/"

# (bright, dim) colors per bar
COLORS = (
    (0x14B8A6, 0x0A4A44),  # teal
    (0xF97362, 0x5A2C26),  # coral
    (0x8B5CF6, 0x372660),  # violet
    (0xF5B700, 0x5C4508),  # gold
    (0x38BDF8, 0x16495E),  # sky
)
BAR_W = 80
BAR_GAP = 12
BAR_HEIGHTS = (200, 186, 172, 158, 144)  # xylophone: longest bar = lowest note

TICK_MS = 20
INPUT_TIMEOUT_MS = 5000
NEXT_ROUND_DELAY_MS = 800
FAIL_FLASH_MS = 900

IDLE, SHOWING, INPUT, OVER = range(4)


class Echo(Activity):

    def onCreate(self):
        self.timer = None
        self.state = IDLE
        self.sequence = []
        self.pos = 0          # SHOWING: note being shown; INPUT: next expected note
        self.lit = -1         # SHOWING: bar currently lit
        self.due_ms = 0       # when the next timed step happens
        self.player = None
        self.best = SharedPreferences(PREFS).get_int("best", 0)

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(0x101418), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        title = lv.label(screen)
        title.set_text('Echo')
        title.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        title.align(lv.ALIGN.TOP_LEFT, 12, 36)

        self.status = lv.label(screen)
        self.status.set_style_text_color(lv.color_hex(0xC8D0D8), 0)
        self.status.align(lv.ALIGN.TOP_LEFT, 12, 66)

        self.score = lv.label(screen)
        self.score.set_style_text_color(lv.color_hex(0xC8D0D8), 0)
        self.score.align(lv.ALIGN.TOP_LEFT, 80, 36)

        self.start_btn = lv.button(screen)
        self.start_btn.set_size(104, 36)
        self.start_btn.align(lv.ALIGN.TOP_RIGHT, -12, 28)
        self.start_btn.add_event_cb(lambda e: self._start_game(), lv.EVENT.CLICKED, None)
        start_label = lv.label(self.start_btn)
        start_label.set_text('Start')
        start_label.center()

        self.bars = []
        total_w = 5 * BAR_W + 4 * BAR_GAP
        x0 = (480 - total_w) // 2
        mid_y = 96 + (320 - 96) // 2
        for i in range(5):
            bar = lv.obj(screen)
            bar.set_size(BAR_W, BAR_HEIGHTS[i])
            bar.set_pos(x0 + i * (BAR_W + BAR_GAP), mid_y - BAR_HEIGHTS[i] // 2)
            bar.set_style_radius(14, 0)
            bar.set_style_border_width(0, 0)
            bar.remove_flag(lv.obj.FLAG.SCROLLABLE)
            bar.add_flag(lv.obj.FLAG.CLICKABLE)
            bar.add_event_cb(lambda e, i=i: self._on_press(i), lv.EVENT.PRESSED, None)
            bar.add_event_cb(lambda e, i=i: self._light(i, False), lv.EVENT.RELEASED, None)
            bar.add_event_cb(lambda e, i=i: self._light(i, False), lv.EVENT.PRESS_LOST, None)
            # two small "mallet pegs", for the xylophone look
            for dy in (18, BAR_HEIGHTS[i] - 30):
                peg = lv.obj(bar)
                peg.set_size(12, 12)
                peg.set_style_radius(6, 0)
                peg.set_style_border_width(0, 0)
                peg.set_style_bg_color(lv.color_hex(0x101418), 0)
                peg.set_style_bg_opa(110, 0)
                peg.remove_flag(lv.obj.FLAG.CLICKABLE)
                peg.align(lv.ALIGN.TOP_MID, 0, dy - 8)
            self.bars.append(bar)
            self._light(i, False)

        self._set_idle('Tap Start, then repeat the tune')
        self.setContentView(screen)

    def onResume(self, screen):
        super().onResume(screen)
        if self.timer is None:
            self.timer = lv.timer_create(self._tick, TICK_MS, None)

    def onPause(self, screen):
        super().onPause(screen)
        if self.timer is not None:
            self.timer.delete()
            self.timer = None
        self._stop_sound()
        if self.state != IDLE:
            self._set_idle('Paused - tap Start for a new game')

    # --- display / sound helpers ---

    def _light(self, i, on):
        self.bars[i].set_style_bg_color(lv.color_hex(COLORS[i][0 if on else 1]), 0)

    def _update_score(self):
        self.score.set_text('Round %d    Best %d' % (len(self.sequence), self.best))

    def _play(self, name):
        self._stop_sound()
        try:
            self.player = AudioManager.player(file_path=APP_DIR + name)
            self.player.start()
        except Exception:
            self.player = None  # no sound is better than no game

    def _stop_sound(self):
        if self.player is not None:
            try:
                if self.player.is_playing():
                    self.player.stop()
            except Exception:
                pass
            self.player = None

    def _set_idle(self, text):
        self.state = IDLE
        for i in range(5):
            self._light(i, False)
        self.status.set_text(text)
        self.start_btn.remove_state(lv.STATE.DISABLED)
        self._update_score()

    # --- game flow ---

    def _start_game(self):
        if self.state in (SHOWING, INPUT):
            return
        self.sequence = []
        self.start_btn.add_state(lv.STATE.DISABLED)
        self._next_round(500, 'Listen...')

    def _next_round(self, delay_ms, text):
        self.sequence.append(random.randint(0, 4))
        self._update_score()
        self.status.set_text(text)
        self.state = SHOWING
        self.pos = 0
        self.lit = -1
        self.due_ms = time.ticks_add(time.ticks_ms(), delay_ms)

    def _step_times(self):
        # notes get quicker as the tune gets longer
        on_ms = max(220, 460 - 18 * len(self.sequence))
        return on_ms, max(90, on_ms // 3)

    def _tick(self, timer):
        now = time.ticks_ms()
        if self.state == SHOWING:
            if time.ticks_diff(now, self.due_ms) < 0:
                return
            on_ms, gap_ms = self._step_times()
            if self.lit >= 0:                       # end of a note
                self._light(self.lit, False)
                self.lit = -1
                self.pos += 1
                self.due_ms = time.ticks_add(now, gap_ms)
            elif self.pos < len(self.sequence):     # start of a note
                if self.pos == 0:
                    self.status.set_text('Listen...')
                self.lit = self.sequence[self.pos]
                self._light(self.lit, True)
                self._play('tone%d.wav' % self.lit)
                self.due_ms = time.ticks_add(now, on_ms)
            else:                                   # tune done: player's turn
                self.state = INPUT
                self.pos = 0
                self.status.set_text('Your turn')
                self.due_ms = time.ticks_add(now, INPUT_TIMEOUT_MS)
        elif self.state == INPUT:
            if time.ticks_diff(now, self.due_ms) >= 0:
                self._game_over('Too slow!')
        elif self.state == OVER:
            if time.ticks_diff(now, self.due_ms) >= 0:
                done = len(self.sequence) - 1
                self.sequence = self.sequence[:done]
                self._set_idle('Game over: %d tune%s right - tap Start' % (done, '' if done == 1 else 's'))

    def _on_press(self, i):
        if self.state in (SHOWING, OVER):
            return  # ignore taps while the tune plays or the miss flashes
        self._light(i, True)
        if self.state == IDLE:
            self._play('tone%d.wav' % i)    # free play between games
            return
        if i != self.sequence[self.pos]:
            self._game_over('Wrong bar!')
            return
        self._play('tone%d.wav' % i)
        self.pos += 1
        now = time.ticks_ms()
        if self.pos == len(self.sequence):
            if len(self.sequence) > self.best:
                self.best = len(self.sequence)
                editor = SharedPreferences(PREFS).edit()
                editor.put_int("best", self.best)
                editor.commit()
            self._next_round(NEXT_ROUND_DELAY_MS, 'Nice!')
        else:
            self.due_ms = time.ticks_add(now, INPUT_TIMEOUT_MS)

    def _game_over(self, why):
        self.state = OVER
        self._play('fail.wav')
        expected = self.sequence[self.pos]
        for i in range(5):
            self._light(i, i == expected)   # show the bar that was due
        self.status.set_text(why)
        self.due_ms = time.ticks_add(time.ticks_ms(), FAIL_FLASH_MS)
