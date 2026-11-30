"""Color sequence memory game for MicroPythonOS on the FNK0104N.

Four colored squares. The computer picks a random square and shows it; tap it.
Each round adds one more random square to the end of the sequence, and the whole
sequence is shown again before your turn. The game ends at the first wrong tap.
The best score (longest sequence repeated) is kept in the edu.ericm.simon
preferences.

Each square has its own tone (tone0..3.wav, fail.wav for a miss: 44.1 kHz 16-bit
mono WAVs next to this script), played through MPOS's AudioManager. The speaker
output stays warm between plays (warm_ms in the board file), so a tone starts
~55 ms after start(). All timing runs off one lv.timer on the LVGL thread; nothing
touches LVGL from the audio threads.
"""
import random
import time

import lvgl as lv
from mpos import Activity, AudioManager, SharedPreferences

PREFS = "edu.ericm.simon"
APP_DIR = "/apps/edu.ericm.simon/"

# (bright, dim) color per square
COLORS = (
    (0x14B8A6, 0x0A4A44),  # teal
    (0xF97362, 0x5A2C26),  # coral
    (0x8B5CF6, 0x372660),  # violet
    (0xF5B700, 0x5C4508),  # gold
)
SQUARE = 104
GAP = 12
GRID_TOP = 92

TICK_MS = 20
START_DELAY_MS = 500
NEXT_ROUND_DELAY_MS = 800
FAIL_SHOW_MS = 1200

IDLE, SHOWING, INPUT, OVER = range(4)


class Simon(Activity):

    def onCreate(self):
        self.timer = None
        self.state = IDLE
        self.sequence = []
        self.pos = 0          # SHOWING: step being shown; INPUT: next expected step
        self.lit = -1         # SHOWING: square currently lit
        self.due_ms = 0       # when the next timed step happens
        self.player = None
        self.best = SharedPreferences(PREFS).get_int("best", 0)

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(0x101418), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        # left column: score, status, Start button; right: the 2x2 grid
        self.score = lv.label(screen)
        self.score.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        self.score.align(lv.ALIGN.TOP_LEFT, 16, 40)

        self.status = lv.label(screen)
        self.status.set_style_text_color(lv.color_hex(0xC8D0D8), 0)
        self.status.set_width(200)
        self.status.align(lv.ALIGN.TOP_LEFT, 16, 120)

        self.start_btn = lv.button(screen)
        self.start_btn.set_size(120, 44)
        self.start_btn.align(lv.ALIGN.BOTTOM_LEFT, 16, -24)
        self.start_btn.add_event_cb(lambda e: self._start_game(), lv.EVENT.CLICKED, None)
        start_label = lv.label(self.start_btn)
        start_label.set_text('Start')
        start_label.center()

        self.squares = []
        x0 = 480 - 16 - (2 * SQUARE + GAP)
        for i in range(4):
            sq = lv.obj(screen)
            sq.set_size(SQUARE, SQUARE)
            sq.set_pos(x0 + (i % 2) * (SQUARE + GAP), GRID_TOP + (i // 2) * (SQUARE + GAP))
            sq.set_style_radius(10, 0)
            sq.set_style_border_width(0, 0)
            sq.remove_flag(lv.obj.FLAG.SCROLLABLE)
            sq.add_flag(lv.obj.FLAG.CLICKABLE)
            sq.add_event_cb(lambda e, i=i: self._on_press(i), lv.EVENT.PRESSED, None)
            sq.add_event_cb(lambda e, i=i: self._on_release(i), lv.EVENT.RELEASED, None)
            sq.add_event_cb(lambda e, i=i: self._on_release(i), lv.EVENT.PRESS_LOST, None)
            self.squares.append(sq)

        self._set_idle('Tap Start. Watch the squares light up, then tap them in the same order.')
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
            self._set_idle('Paused. Tap Start for a new game.')

    # --- display / sound helpers ---

    def _light(self, i, on):
        self.squares[i].set_style_bg_color(lv.color_hex(COLORS[i][0 if on else 1]), 0)

    def _update_score(self):
        self.score.set_text('Round %d\nBest %d' % (len(self.sequence), self.best))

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
        for i in range(4):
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
        self._next_round(START_DELAY_MS, 'Watch...')

    def _next_round(self, delay_ms, text):
        self.sequence.append(random.randint(0, 3))
        self._update_score()
        self.status.set_text(text)
        self.state = SHOWING
        self.pos = 0
        self.lit = -1
        self.due_ms = time.ticks_add(time.ticks_ms(), delay_ms)

    def _step_times(self):
        # steps get quicker as the sequence gets longer
        on_ms = max(250, 500 - 20 * len(self.sequence))
        return on_ms, max(100, on_ms // 3)

    def _tick(self, timer):
        now = time.ticks_ms()
        if time.ticks_diff(now, self.due_ms) < 0:
            return
        if self.state == SHOWING:
            on_ms, gap_ms = self._step_times()
            if self.lit >= 0:                       # end of a step
                self._light(self.lit, False)
                self.lit = -1
                self.pos += 1
                self.due_ms = time.ticks_add(now, gap_ms)
            elif self.pos < len(self.sequence):     # start of a step
                if self.pos == 0:
                    self.status.set_text('Watch...')
                self.lit = self.sequence[self.pos]
                self._light(self.lit, True)
                self._play('tone%d.wav' % self.lit)
                self.due_ms = time.ticks_add(now, on_ms)
            else:                                   # sequence shown: user's turn
                self.state = INPUT
                self.pos = 0
                self.status.set_text('Your turn: tap the %d square%s in order.'
                                     % (len(self.sequence), '' if len(self.sequence) == 1 else 's'))
        elif self.state == OVER:
            done = len(self.sequence) - 1
            self.sequence = self.sequence[:done]
            self._set_idle('Game over. You repeated %d square%s. Tap Start to play again.'
                           % (done, '' if done == 1 else 's'))

    def _on_press(self, i):
        if self.state in (SHOWING, OVER):
            return  # ignore taps while the sequence plays or the miss is shown
        self._light(i, True)
        if self.state == IDLE:
            self._play('tone%d.wav' % i)    # try the squares between games
            return
        if i != self.sequence[self.pos]:
            self._game_over()
            return
        self._play('tone%d.wav' % i)
        self.pos += 1
        if self.pos == len(self.sequence):
            if len(self.sequence) > self.best:
                self.best = len(self.sequence)
                editor = SharedPreferences(PREFS).edit()
                editor.put_int("best", self.best)
                editor.commit()
            self._next_round(NEXT_ROUND_DELAY_MS, 'Correct!')

    def _on_release(self, i):
        if self.state != OVER:
            self._light(i, False)

    def _game_over(self):
        self.state = OVER
        self._play('fail.wav')
        expected = self.sequence[self.pos]
        for i in range(4):
            self._light(i, i == expected)   # show the square that was due
        self.status.set_text('Wrong square! This one was next.')
        self.due_ms = time.ticks_add(time.ticks_ms(), FAIL_SHOW_MS)
