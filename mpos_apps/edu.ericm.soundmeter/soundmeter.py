"""Sound Meter for MicroPythonOS on the FNK0104N: the onboard mic's level in dBFS, as a ~10 s
sweeping history chart plus a VU bar with a peak-hold marker.

A port of the repo's sound_meter.py (old lvgl_micropython firmware) to an MPOS app, in
landscape. MPOS's AudioManager.recorder() only writes WAV files, with no sample callback, so
this app captures the mic itself: I2S(0) RX at 44100 Hz, 16-bit mono, read one FRAME at a
time by a thread with blocking readinto() calls (see _capture_thread for why not
sound_meter.py's IRQ chain), and a viper RMS (_level16) of each frame. The codec, the I2C bus and the pin numbers come
from the board module MPOS already imported (taken from sys.modules so it isn't run again).

Before opening I2S(0) the app stops any playback and releases MPOS's "warm" playback output,
which otherwise holds I2S(0) and keeps the speaker amp on (stream_record_i2s.py does the same).
The codec is configured after BCLK is running, with the ADC volume sound_meter.py used (0xC8,
+4.5 dB) rather than the board's +20 dB recording boost, so readings match sound_meter.py's.
On pause, I2S is shut down; the next playback's on_open re-powers the codec for output.

Level is the RMS of one FRAME (2048 samples, ~46 ms) with its DC offset removed, in dBFS
(0 = a full-scale square wave). The UI timer runs at 10 Hz and plots the loudest frame since
its previous tick. The chart uses CIRCULAR update mode (a sweeping cursor), since SHIFT
redraws the whole chart every point and starved the audio callbacks in sound_meter.py.

Known limitation: touch can't be switched off under MPOS (the back swipe needs it), and its
I2C polling adds faint ~33 ms clicks to the mic, so the noise floor can read a little higher
than sound_meter.py's.
"""
import math
import sys
import time
from array import array

import micropython
import lvgl as lv
from mpos import Activity, AudioManager

BOARD_MODULE = "mpos.board.freenove_fnk0104n"

DEBUG = False  # prints frames/s and level once a second (only with mpremote attached)

# --- Audio ---------------------------------------------------------------------------------

I2S_ID = 0
I2S_IBUF = 32000  # keep modest: the I2S ibuf comes from the small internal DMA pool
RATE = 44100
FRAME_BITS = 11
FRAME = 1 << FRAME_BITS  # samples per analysis frame (~46 ms)
MIC_GAIN = 6  # 0..7 = 0..42 dB, same as sound_meter.py
FRAME_US = FRAME * 1_000_000 // RATE  # 46439
READ_MARGIN_MS = 4  # wake this long before a frame is due -- see _capture_thread
MIC_ADC_VOLUME = 0xC8  # +4.5 dB, sound_meter.py's (es8311.py's) value
DB_FLOOR = -70

_bufs = (bytearray(FRAME * 2), bytearray(FRAME * 2))
_running = False
_thread_alive = False
_stats = array("i", (0, 0, 0, 0))  # _level16 output: sumsq lo, sumsq hi, peak, mean
_pend_db = None
_frames = 0


@micropython.viper
def _level16(buf: ptr16, nbits: int, out: ptr32):
    """DC-removed sum of squares and peak of 1 << nbits int16 samples.

    Viper ints are 32-bit and the sum of 2048 squared samples can reach 2^41, so each square
    is split into its low and high 16 bits and those are summed separately; the caller
    recombines them as hi * 65536 + lo.
    """
    n = 1 << nbits
    s = 0
    for i in range(n):
        x = buf[i]
        if x & 0x8000:
            x -= 0x10000
        s += x
    mean = s >> nbits
    lo = 0
    hi = 0
    peak = 0
    for i in range(n):
        x = buf[i]
        if x & 0x8000:
            x -= 0x10000
        d = x - mean
        if d < 0:
            d = 0 - d
        if d > 32767:
            d = 32767
        if d > peak:
            peak = d
        sq = d * d
        lo += sq & 0xFFFF
        hi += sq >> 16
    out[0] = lo
    out[1] = hi
    out[2] = peak
    out[3] = mean


def _to_db(rms):
    if rms <= 0:
        return DB_FLOOR
    return max(DB_FLOOR, 20 * math.log10(rms / 32768))


def _capture_thread(i2s):
    """Blocking FRAME-sized reads until _running is cleared; then shuts the channel down.

    A thread with blocking reads (as MPOS's own stream_record_i2s.py does) rather than
    sound_meter.py's IRQ chain: under MPOS, I2S IRQ callbacks (micropython.schedule) were
    dropped about twice a second, and only ~7.6 of the 21.5 frames/s arrived. The thread owns
    the channel, so it's deinitialized here, never while a read is still blocked on it.
    """
    global _frames, _pend_db, _running, _thread_alive
    buf = _bufs[0]
    due = time.ticks_us()  # when the next frame should be complete in the ibuf
    try:
        while _running:
            # A blocking readinto() holds the GIL while it waits, which starved the main
            # thread (UI, touch, REPL) on hardware. So sleep (which releases the GIL) until
            # just before the next frame is due, and the read finds it (nearly) all there.
            # A fixed sleep plus the processing time ran slower than real time (17.7 of
            # 21.5 frames/s); tracking the due time keeps up, and when behind, the ibuf
            # already holds the data and the reads return at once.
            due = time.ticks_add(due, FRAME_US)
            wait = time.ticks_diff(due, time.ticks_us()) // 1000 - READ_MARGIN_MS
            if wait < -FRAME_US // 1000:
                due = time.ticks_us()  # far behind (e.g. a long GC): don't race to catch up
            time.sleep_ms(max(1, wait))
            i2s.readinto(buf)
            _frames += 1
            _level16(buf, FRAME_BITS, _stats)
            db = _to_db(math.sqrt((_stats[1] * 65536 + _stats[0]) / FRAME))
            # The UI timer can reset _pend_db to None at any moment: compare a local copy.
            pend = _pend_db
            if pend is None or db > pend:
                _pend_db = db
    except Exception as e:
        _running = False
        print("Sound Meter: capture stopped:", e)
    finally:
        try:
            i2s.deinit()
        except Exception:
            pass
        _thread_alive = False


def _start_capture(board):
    """Frees I2S(0) from MPOS playback, starts RX, configures the codec once BCLK runs, then
    starts the reader thread."""
    global _running, _pend_db, _thread_alive
    import _thread
    from machine import I2S, Pin
    from mpos import TaskManager
    _wait_thread_exit()
    try:
        AudioManager.stop()
    except Exception as e:
        print("Sound Meter: AudioManager.stop failed:", e)
    try:
        from mpos.audio.stream_wav import WAVStream
        WAVStream.release_warm()
    except Exception as e:
        print("Sound Meter: release_warm failed:", e)
    i2s = I2S(
        I2S_ID,
        sck=Pin(board.I2S_BCK, Pin.OUT),
        ws=Pin(board.I2S_WS, Pin.OUT),
        sd=Pin(board.I2S_DIN, Pin.IN),
        mode=I2S.RX,
        bits=16,
        format=I2S.MONO,
        rate=RATE,
        ibuf=I2S_IBUF,
    )
    try:
        i2s.readinto(_bufs[1])  # one blocking read so BCLK is actually running
        time.sleep_ms(50)  # let BCLK settle before the codec locks onto it
        board._codec.power_on()
        board._codec.enable_mic(MIC_GAIN, adc_ramp=False, adc_volume=MIC_ADC_VOLUME)
        _pend_db = None
        _running = True
        _thread_alive = True
        _thread.stack_size(TaskManager.good_stack_size())
        _thread.start_new_thread(_capture_thread, (i2s,))
    except Exception:
        _running = False
        _thread_alive = False
        i2s.deinit()
        raise


def _wait_thread_exit():
    """The thread notices _running within one frame (~46 ms); give it a little longer."""
    t0 = time.ticks_ms()
    while _thread_alive and time.ticks_diff(time.ticks_ms(), t0) < 500:
        time.sleep_ms(10)


def _stop_capture():
    global _running
    _running = False
    _wait_thread_exit()


# --- UI ------------------------------------------------------------------------------------

SCREEN_W = 480
SCREEN_H = 320
HEADER_Y = 34
VIEW_Y = 78
VIEW_H = SCREEN_H - VIEW_Y - 8

CHART_X = 40
CHART_W = 376
HISTORY_POINTS = 100  # one per UI tick: ~10 s
VU_X = 428
VU_W = 44
PEAK_H = 3
PEAK_HOLD_MS = 1500
PEAK_DECAY_DB = 2  # per UI tick after the hold: 20 dB/s
UI_MS = 100

GREEN = 0x00C000
YELLOW = 0xE0C000
RED = 0xE00000


def _vu_color(db):
    return RED if db > -6 else YELLOW if db > -20 else GREEN


def _db_to_px(db, h):
    """Height in pixels of a bar reaching db, out of h for the DB_FLOOR..0 range."""
    return max(0, min(h, int((db - DB_FLOOR) * h) // -DB_FLOOR))


def _panel(parent, x, y, w, h, color):
    p = lv.obj(parent)
    p.remove_style_all()
    p.set_size(w, h)
    p.set_pos(x, y)
    p.set_style_bg_color(lv.color_hex(color), 0)
    p.set_style_bg_opa(lv.OPA.COVER, 0)
    p.remove_flag(lv.obj.FLAG.SCROLLABLE)
    p.remove_flag(lv.obj.FLAG.CLICKABLE)
    return p


class SoundMeter(Activity):

    def onCreate(self):
        self.timer = None
        self.board = sys.modules.get(BOARD_MODULE)

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(0x000000), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        title = lv.label(screen)
        title.set_text("Sound Level")
        title.set_style_text_font(lv.font_montserrat_20, 0)
        title.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        title.set_pos(CHART_X, HEADER_Y + 8)

        # Readout in its own fixed box, so a text change only redraws that box.
        self.readout_box = _panel(screen, SCREEN_W - 8 - 200, HEADER_Y, 200, 38, 0x000000)
        self.readout = lv.label(self.readout_box)
        self.readout.set_style_text_font(lv.font_montserrat_28, 0)
        self.readout.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        self.readout.set_text("")
        self.readout.align(lv.ALIGN.RIGHT_MID, 0, 0)
        self.readout_text = None

        root = _panel(screen, 0, VIEW_Y, SCREEN_W, VIEW_H, 0x000000)

        chart = lv.chart(root)
        chart.set_size(CHART_W, VIEW_H)
        chart.set_pos(CHART_X, 0)
        chart.set_type(lv.chart.TYPE.LINE)
        chart.set_update_mode(lv.chart.UPDATE_MODE.CIRCULAR)
        chart.set_point_count(HISTORY_POINTS)
        chart.set_axis_range(lv.chart.AXIS.PRIMARY_Y, DB_FLOOR, 0)
        chart.set_div_line_count(-DB_FLOOR // 10 + 1, 6)  # a line every 10 dB, every 2 s
        chart.set_style_bg_color(lv.color_hex(0x101010), 0)
        chart.set_style_border_width(0, 0)
        chart.set_style_radius(0, 0)
        chart.set_style_pad_all(0, 0)
        chart.set_style_line_color(lv.color_hex(0x303030), 0)  # grid
        chart.set_style_line_width(2, lv.PART.ITEMS)
        chart.set_style_width(0, lv.PART.INDICATOR)  # no point markers, just the line
        chart.set_style_height(0, lv.PART.INDICATOR)
        chart.remove_flag(lv.obj.FLAG.CLICKABLE)
        self.series = chart.add_series(lv.color_hex(0x00E0FF), lv.chart.AXIS.PRIMARY_Y)
        chart.set_all_values(self.series, lv.CHART_POINT_NONE)
        self.chart = chart
        # Marks where the sweep writes next; circular mode has no other "now" indicator.
        self.cursor = _panel(root, CHART_X, 0, 2, VIEW_H, 0xFFFFFF)
        self.next_point = 0

        for db in (0, -20, -40, -60):
            label = lv.label(root)
            label.set_text(str(db))
            label.set_style_text_font(lv.font_montserrat_14, 0)
            label.set_style_text_color(lv.color_hex(0x808080), 0)
            label.align(lv.ALIGN.TOP_RIGHT, CHART_X - 4 - SCREEN_W,
                        max(0, -db * (VIEW_H - 1) // -DB_FLOOR - 8))

        self.vu_track = _panel(root, VU_X, 0, VU_W, VIEW_H, 0x202020)
        self.vu_fill = _panel(self.vu_track, 0, VIEW_H, VU_W, 0, GREEN)
        self.vu_peak = _panel(self.vu_track, 0, VIEW_H - PEAK_H, VU_W, PEAK_H, 0xFFFFFF)
        self.fill_color = GREEN
        self.peak_db = DB_FLOOR
        self.peak_ms = 0

        self.setContentView(screen)

    # --- lifecycle --------------------------------------------------------------

    def onResume(self, screen):
        super().onResume(screen)
        board = self.board
        if board is None or getattr(board, "_codec", None) is None:
            self._set_readout("No mic")
            return
        try:
            _start_capture(board)
        except Exception as e:
            print("Sound Meter: capture failed:", e)
            _stop_capture()
            self._set_readout("Mic error")
            return
        self.tick = 0
        self.debug_ms = time.ticks_ms()
        self.debug_frames = _frames
        if self.timer is None:
            self.timer = lv.timer_create(self._refresh, UI_MS, None)

    def onPause(self, screen):
        super().onPause(screen)
        if self.timer is not None:
            self.timer.delete()
            self.timer = None
        _stop_capture()

    @staticmethod
    def debug_stats():
        """(frames analyzed, last frame's peak, capture on, thread alive) -- for checking the capture
        from mpremote via mpos.ui.view.screen_stack[-1][0], since MPOS doesn't leave the app
        module in sys.modules."""
        return _frames, _stats[2], _running, _thread_alive

    # --- updates ------------------------------------------------------------------

    def _set_readout(self, text):
        if text != self.readout_text:
            self.readout_text = text
            self.readout.set_text(text)

    def _refresh(self, _timer):
        global _pend_db
        db, _pend_db = _pend_db, None
        if db is None:
            return  # no new frame since the last tick
        self.tick += 1

        self.chart.set_next_value(self.series, int(db))
        self.next_point = (self.next_point + 1) % HISTORY_POINTS
        self.cursor.set_x(CHART_X + self.next_point * (CHART_W - 2) // (HISTORY_POINTS - 1))

        h = _db_to_px(db, VIEW_H)
        self.vu_fill.set_pos(0, VIEW_H - h)
        self.vu_fill.set_height(h)
        color = _vu_color(db)
        if color != self.fill_color:
            self.fill_color = color
            self.vu_fill.set_style_bg_color(lv.color_hex(color), 0)

        now = time.ticks_ms()
        if db >= self.peak_db:
            self.peak_db, self.peak_ms = db, now
        elif time.ticks_diff(now, self.peak_ms) > PEAK_HOLD_MS:
            self.peak_db = max(db, self.peak_db - PEAK_DECAY_DB)
        self.vu_peak.set_y(VIEW_H - max(PEAK_H, _db_to_px(self.peak_db, VIEW_H)))

        if self.tick % 2 == 0:  # 5 Hz, so the number is readable
            self._set_readout("%d dBFS" % round(db) if db > DB_FLOOR else "< %d dBFS" % DB_FLOOR)

        if DEBUG and time.ticks_diff(now, self.debug_ms) >= 1000:
            print("frames/s %d  level %.1f dBFS  peak %d" % (
                _frames - self.debug_frames, db, _stats[2]))
            self.debug_ms, self.debug_frames = now, _frames
