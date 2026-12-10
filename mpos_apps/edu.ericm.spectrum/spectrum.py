"""Spectrum analyzer for MicroPythonOS on the FNK0104N: the onboard mic's spectrum as 32
log-spaced bars (86 Hz to 16 kHz) with peak-hold caps, plus the loudest frequency.

A port of the repo's spectrum_analyzer.py (old lvgl_micropython firmware, portrait) to an MPOS
app, in landscape. The FFT, bands, dB scale and bar behavior are the same; see that file's
docstring for how the viper FFT works and why the bars bypass LVGL.

Audio capture is the same as the dB Meter app (edu.ericm.soundmeter, see its docstring): MPOS's
playback output is released, I2S(0) RX runs at 44100 Hz, 16-bit mono, and a thread reads one
FRAME at a time with paced blocking readinto() calls (I2S IRQ callbacks drop under MPOS, and a
plain blocking read holds the GIL). The thread only fills two buffers in turn; the 10 Hz UI
timer runs the FFT on the newest complete one, so the ~21 ms FFT runs 10 times a second, not
21.5. The thread can't overwrite that buffer while the FFT windows it: it reads into the other
buffer first, which takes a whole frame (~46 ms).

Drawing in landscape. MPOS drives the panel with ST77922Landscape, which renders LVGL into a
full-panel staging buffer in physical (portrait) order and sends full-width physical rows.
Logical pixel (lx, ly) is physical (px, py) = (ly, 479 - lx). So each logical bar column is a
run of pixels inside one physical row. Each tick, viper redraws only the rows that changed
(the span between the old and new bar tops and caps) straight into that staging buffer. That
window, rounded out to 8 px physical columns, is copied (_gather) into the driver's send buffer
and sent synchronously, as ST77922Landscape._flush_cb does: the bus byte-swaps tx_color() data
in place, so the staging buffer itself is never sent. Because the bars live in the staging
buffer, LVGL's own later flushes of those rows send them unchanged.

Measured on hardware (2026-12-10): FFT ~21 ms, bar redraw ~4-7 ms, send ~6-8 ms per tick;
the UI runs at ~9.7 of 10 ticks/s and capture at the full 21.5 frames/s. Redrawing and
sending all 208 rows of every bar as full 320 px rows took ~24 + 29 ms instead.

Testing gotcha: don't call the draw/send functions from the REPL (mpremote exec). LVGL's
scheduled refresh can run between REPL bytecodes, in the middle of a send, and use the same
send buffer; that rebooted the board twice. Inside the app the sends run within LVGL's own
timer, so they can't overlap a refresh.

LVGL draws everything else: the title, the readout, the scale labels and a plain background
panel under the bars (the same color as the bars' background, so an LVGL redraw there looks
the same until the bars are drawn again). The bars are redrawn in full when the app resumes
and when MPOS's drawer closes; while the drawer is open the app draws nothing, so it doesn't
paint over the drawer.

Known limitation (as in dB Meter): touch can't be switched off under MPOS, and its I2C polling
adds faint clicks to the mic.
"""
import math
import sys
import time
from array import array

import micropython
from micropython import const
import lvgl as lv
import mpos.ui
from mpos import Activity, AudioManager

BOARD_MODULE = "mpos.board.freenove_fnk0104n"

DEBUG = False  # prints frames/s, FFT time, pixels sent and UI tick time once a second

# --- Audio ---------------------------------------------------------------------------------

I2S_ID = 0
I2S_IBUF = 32000  # keep modest: the I2S ibuf comes from the small internal DMA pool
RATE = 44100
FRAME = 2048  # samples per capture buffer (~46 ms)
MIC_GAIN = 6  # 0..7 = 0..42 dB, same as spectrum_analyzer.py
MIC_ADC_VOLUME = 0xC8  # +4.5 dB, spectrum_analyzer.py's (es8311.py's) value
FRAME_US = FRAME * 1_000_000 // RATE
READ_MARGIN_MS = 4  # wake this long before a frame is due -- see dB Meter's _capture_thread

_bufs = (bytearray(FRAME * 2), bytearray(FRAME * 2))
_latest = 0  # most recently completed buffer
_new_frame = False  # set by the thread, cleared when the UI timer analyzes _latest
_running = False
_thread_alive = False
_frames = 0


def _capture_thread(i2s):
    """Paced blocking reads into the two buffers in turn until _running is cleared; then
    shuts the channel down (the thread owns it, so it's never deinitialized mid-read)."""
    global _latest, _new_frame, _frames, _running, _thread_alive
    cur = 0
    due = time.ticks_us()
    try:
        while _running:
            due = time.ticks_add(due, FRAME_US)
            wait = time.ticks_diff(due, time.ticks_us()) // 1000 - READ_MARGIN_MS
            if wait < -FRAME_US // 1000:
                due = time.ticks_us()  # far behind (e.g. a long GC): don't race to catch up
            time.sleep_ms(max(1, wait))  # releases the GIL; readinto() would hold it
            i2s.readinto(_bufs[cur])
            _latest = cur
            _new_frame = True
            _frames += 1
            cur ^= 1
    except Exception as e:
        _running = False
        print("Spectrum: capture stopped:", e)
    finally:
        try:
            i2s.deinit()
        except Exception:
            pass
        _thread_alive = False


def _start_capture(board):
    """Frees I2S(0) from MPOS playback, starts RX, configures the codec once BCLK runs, then
    starts the reader thread. Same sequence as dB Meter."""
    global _running, _new_frame, _thread_alive
    import _thread
    from machine import I2S, Pin
    from mpos import TaskManager
    _wait_thread_exit()
    try:
        AudioManager.stop()
    except Exception as e:
        print("Spectrum: AudioManager.stop failed:", e)
    try:
        from mpos.audio.stream_wav import WAVStream
        WAVStream.release_warm()
    except Exception as e:
        print("Spectrum: release_warm failed:", e)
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
        _new_frame = False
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


# --- FFT (same as spectrum_analyzer.py) ----------------------------------------------------

FFT_BITS = 11
N = 1 << FFT_BITS  # == FRAME

# Window + bit-reversal table: (bit-reversed index << 16) | Q15 Hann coefficient.
_wr = array("i", bytes(4 * N))
for _i in range(N):
    _r = 0
    for _b in range(FFT_BITS):
        _r |= ((_i >> _b) & 1) << (FFT_BITS - 1 - _b)
    _w = min(32767, round(32767 * (0.5 - 0.5 * math.cos(2 * math.pi * _i / N))))
    _wr[_i] = (_r << 16) | _w

# Twiddles W^k = cos - i*sin (2*pi*k/N), interleaved cos, sin, Q15, k < N/2.
_tw = array("i", bytes(4 * N))
for _i in range(N // 2):
    _a = 2 * math.pi * _i / N
    _tw[2 * _i] = min(32767, round(32767 * math.cos(_a)))
    _tw[2 * _i + 1] = min(32767, round(32767 * math.sin(_a)))

_re = array("i", bytes(4 * N))
_im = array("i", bytes(4 * N))


@micropython.viper
def _window(src: ptr16, re: ptr32, wr: ptr32, nbits: int):
    """re[rev(i)] = Hann(i) * (src[i] - mean), for 1 << nbits int16 samples."""
    n = 1 << nbits
    s = 0
    for i in range(n):
        x = src[i]
        if x & 0x8000:
            x -= 0x10000
        s += x
    mean = s >> nbits
    for i in range(n):
        x = src[i]
        if x & 0x8000:
            x -= 0x10000
        x -= mean
        if x > 32767:
            x = 32767
        if x < -32767:
            x = -32767
        e = wr[i]
        re[e >> 16] = (x * (e & 0xFFFF)) >> 15


@micropython.viper
def _fft(re: ptr32, im: ptr32, tw: ptr32, nbits: int) -> int:
    """In-place radix-2 DIT FFT of real input re[] (bit-reversed order); im[] is cleared here.

    Block floating point: a stage halves its outputs only if the previous stage's largest
    component exceeded 8192. Returns the number of halvings: the true DFT is the result times
    2 ** returned value.
    """
    n = 1 << nbits
    mx = 0
    i = 0
    while i < n:
        im[i] = 0
        v = re[i]
        if v < 0:
            v = 0 - v
        if v > mx:
            mx = v
        i += 1
    shifts = 0
    size = 2
    step = n << 1  # index step into tw (cos/sin pairs): 2 * n / size, halved per stage below
    while size <= n:
        half = size >> 1
        step >>= 1
        sh = 0
        if mx > 8192:
            sh = 1
            shifts += 1
        mx = 0
        start = 0
        while start < n:
            k = 0
            a = start
            end = start + half
            while a < end:
                c = tw[k]
                s = tw[k + 1]
                b = a + half
                xr = re[b]
                xi = im[b]
                tr = (xr * c + xi * s) >> 15
                ti = (xi * c - xr * s) >> 15
                ur = re[a]
                ui = im[a]
                v = (ur + tr) >> sh
                re[a] = v
                if v < 0:
                    v = 0 - v
                if v > mx:
                    mx = v
                v = (ui + ti) >> sh
                im[a] = v
                if v < 0:
                    v = 0 - v
                if v > mx:
                    mx = v
                v = (ur - tr) >> sh
                re[b] = v
                if v < 0:
                    v = 0 - v
                if v > mx:
                    mx = v
                v = (ui - ti) >> sh
                im[b] = v
                if v < 0:
                    v = 0 - v
                if v > mx:
                    mx = v
                k += step
                a += 1
            start += size
        size <<= 1
    return shifts


@micropython.viper
def _band_power(re: ptr32, im: ptr32, edges: ptr32, out: ptr32):
    """Per band b (edges[0] bands, bins edges[b+1]..edges[b+2]-1): sum of re^2 + im^2, as
    out[2b] = sum of low 16 bits, out[2b+1] = sum of high bits (caller: hi * 65536 + lo)."""
    nb = edges[0]
    b = 0
    while b < nb:
        lo = 0
        hi = 0
        k = edges[b + 1]
        end = edges[b + 2]
        while k < end:
            r = re[k]
            q = im[k]
            p = r * r + q * q
            lo += p & 0xFFFF
            hi += p >> 16
            k += 1
        out[2 * b] = lo
        out[2 * b + 1] = hi
        b += 1


@micropython.viper
def _loudest_bin(re: ptr32, im: ptr32, span: int) -> int:
    """Index of the strongest bin in (span >> 16) .. (span & 0xFFFF) - 1. Components stay
    within +-32767 (block floating point), so re^2 + im^2 fits in 31 bits."""
    k = span >> 16
    end = span & 0xFFFF
    best = k
    best_p = -1
    while k < end:
        r = re[k]
        q = im[k]
        p = r * r + q * q
        if p > best_p:
            best_p = p
            best = k
        k += 1
    return best


BANDS = 32
F_LO = 86
F_HI = 16000
BIN_HZ = RATE / N


def _make_edges():
    e = [max(1, round(F_LO / BIN_HZ))]
    for b in range(1, BANDS + 1):
        f = F_LO * (F_HI / F_LO) ** (b / BANDS)
        e.append(max(e[-1] + 1, min(N // 2, round(f / BIN_HZ))))
    return array("i", [BANDS] + e)


_edges = _make_edges()
_bin_span = (_edges[1] << 16) | _edges[BANDS + 1]
_power = array("i", bytes(8 * BANDS))
_band_db = [float(-80)] * BANDS

DB_FLOOR = -80  # bottom of the bars; quieter bands are drawn at the floor
DB_TOP = -20  # real band levels sit far below full scale (voice ~-40 dB)
DB_YELLOW = -45
DB_RED = -30
DB_READOUT = -60  # show the loudest frequency only when its band is above this
_DB_RANGE = DB_TOP - DB_FLOOR
# Total power of a full-scale Hann-windowed sine in one band: 3 * A^2 * N^2 / 32.
_DB_REF = 10 * math.log10(3 * 32767 * 32767 * N * N / 32)
_DB_PER_SHIFT = 20 * math.log10(2)
_fft_us = 0
_draw_us = 0  # last bar redraw and send times -- diagnostics
_send_us = 0
_loudest_hz = 0


def _analyze():
    """FFT of the newest frame into _band_db (dB re full-scale sine, floored at DB_FLOOR)
    and _loudest_hz."""
    global _fft_us, _loudest_hz
    t0 = time.ticks_us()
    _window(_bufs[_latest], _re, _wr, FFT_BITS)
    shifts = _fft(_re, _im, _tw, FFT_BITS)
    _band_power(_re, _im, _edges, _power)
    _loudest_hz = _loudest_bin(_re, _im, _bin_span) * BIN_HZ
    offset = shifts * _DB_PER_SHIFT - _DB_REF
    log10 = math.log10
    for b in range(BANDS):
        p = _power[2 * b + 1] * 65536 + _power[2 * b]
        _band_db[b] = max(DB_FLOOR, 10 * log10(p) + offset) if p > 0 else DB_FLOOR
    _fft_us = time.ticks_diff(time.ticks_us(), t0)


# --- Bars, drawn straight into ST77922Landscape's staging buffer ----------------------------

SCREEN_W = 480
SCREEN_H = 320
_PHYS_W = const(320)  # physical (portrait) panel
_PHYS_H = const(480)

# Logical bar area. The viper code has these built in. _VIEW_Y and _VIEW_H are multiples of
# 8 (logical rows are physical columns, and windows must be 8 px column aligned), and _VIEW_H
# must stay below 256 (_draw_bars packs rows into 8 bits).
_PITCH = const(12)  # one bar per 12 logical columns
_BAR_W = const(10)
_CAP_H = const(2)
_VIEW_X = const(48)
_VIEW_Y = const(80)
_VIEW_H = const(208)
VIEW_W = BANDS * _PITCH  # 384

PEAK_HOLD_MS = 1000
PEAK_DECAY_DB = 2  # per UI tick after the hold: 20 dB/s
BAR_FALL_DB = 4  # per UI tick: bars rise at once and fall at 40 dB/s
UI_MS = 100
FULL_TICKS = 5  # full bar redraws after resume, while MPOS's screen animation settles
DRAWER_SETTLE_MS = 150  # after the drawer's close animation, before drawing again


def _rgb565(rgb):
    """0xRRGGBB as native RGB565 (the staging buffer is native; the bus swaps on send)."""
    return ((rgb >> 8) & 0xF800) | ((rgb >> 5) & 0x07E0) | ((rgb & 0xFF) >> 3)


BG = 0x101010


def _db_y(db):
    """Pixel row of a dB level (0 = top of the bars)."""
    return (DB_TOP - db) * _VIEW_H // _DB_RANGE


def _db_to_px(db):
    return max(0, min(_VIEW_H, int((db - DB_FLOOR) * _VIEW_H) // _DB_RANGE))


# Per logical pixel row of the bar area: (bar color << 16) | background color. Bars are zoned
# by height: red above DB_RED, yellow above DB_YELLOW, green below. Grid lines every 10 dB.
_grid_rows = set(_db_y(_g) for _g in range(DB_TOP - 10, DB_FLOOR, -10))
_rows = array("i", bytes(4 * _VIEW_H))
for _y in range(_VIEW_H):
    _d = DB_TOP - _DB_RANGE * (_y + 0.5) / _VIEW_H
    _fg = 0xE00000 if _d > DB_RED else 0xE0C000 if _d > DB_YELLOW else 0x00C000
    _bg = 0x303030 if _y in _grid_rows else BG
    _rows[_y] = (_rgb565(_fg) << 16) | _rgb565(_bg)

# Per bar: fill top row (_VIEW_H = empty), peak cap top row.
_bar_rows = array("i", bytes(8 * BANDS))
_bar_db = [float(DB_FLOOR)] * BANDS
_peak_db = [float(DB_FLOOR)] * BANDS
_peak_ms = [0] * BANDS


def _reset_bars():
    for b in range(BANDS):
        _bar_rows[2 * b] = _VIEW_H
        _bar_rows[2 * b + 1] = _VIEW_H - _CAP_H
        _bar_db[b] = _peak_db[b] = _band_db[b] = float(DB_FLOOR)


@micropython.viper
def _draw_bars(fb: ptr16, rows: ptr32, bars: ptr32, span: int):
    """Draws logical rows y_lo .. y_hi - 1 of bars b_lo .. b_hi - 1 into the physical staging
    buffer, with span = b_lo << 24 | b_hi << 16 | y_lo << 8 | y_hi.

    Logical column lx is physical row 479 - lx, and logical row ly is physical column ly, so
    each logical column of a bar is a run of consecutive pixels in one physical row.
    """
    b = (span >> 24) & 0xFF
    b_end = (span >> 16) & 0xFF
    y_lo = (span >> 8) & 0xFF
    y_hi = span & 0xFF
    white = 0xFFFF
    while b < b_end:
        top = bars[2 * b]
        cap = bars[2 * b + 1]
        cap_end = cap + _CAP_H
        c = 0
        while c < _PITCH:
            lx = _VIEW_X + b * _PITCH + c
            o = (_PHYS_H - 1 - lx) * _PHYS_W + _VIEW_Y
            i = y_lo
            if c < _BAR_W:
                while i < y_hi:
                    rc = rows[i]
                    if i >= cap and i < cap_end:
                        col = white
                    elif i >= top:
                        col = (rc >> 16) & 0xFFFF
                    else:
                        col = rc & 0xFFFF
                    fb[o + i] = col
                    i += 1
            else:
                while i < y_hi:
                    fb[o + i] = rows[i] & 0xFFFF
                    i += 1
            c += 1
        b += 1


@micropython.viper
def _gather(src: ptr16, dst: ptr16, spec: ptr32):
    """Copies spec[1] physical rows from spec[0], columns spec[2] .. spec[2] + spec[3] - 1,
    from the staging buffer into dst, packed (one window's worth of pixels)."""
    y = spec[0]
    n = spec[1]
    x0 = spec[2]
    w = spec[3]
    o = 0
    r = 0
    while r < n:
        s = (y + r) * _PHYS_W + x0
        end = s + w
        while s < end:
            dst[o] = src[s]
            o += 1
            s += 1
        r += 1


_spec = array("i", (0, 0, 0, 0))


def _send_bars(disp, b_lo, b_hi, y_lo, y_hi):
    """Sends what changed: the physical rows of bars b_lo .. b_hi - 1, physical columns
    _VIEW_Y + y_lo .. _VIEW_Y + y_hi - 1 rounded out to 8 px (the panel needs 8 px aligned
    windows; the extra columns are already correct in the staging buffer).

    Like ST77922Landscape._flush_cb, each window is copied out of the staging buffer into the
    driver's send buffer first (the bus byte-swaps tx_color() data in place) and sent
    synchronously. Safe from an LVGL timer: LVGL has finished its own flush by then.
    Returns the number of pixels sent."""
    x0 = (_VIEW_Y + y_lo) & ~7
    x1 = (_VIEW_Y + y_hi + 7) & ~7  # exclusive
    w = x1 - x0
    y = _PHYS_H - 1 - (_VIEW_X + b_hi * _PITCH - 1)
    y_end = _PHYS_H - 1 - (_VIEW_X + b_lo * _PITCH)  # inclusive
    send_buf = disp._send_buf
    send_mv = memoryview(send_buf)
    band = len(send_buf) // (w * 2)
    fb = disp._landscape_fb
    bus = disp._data_bus
    bus.register_callback(None)  # synchronous tx_color, no LVGL flush_ready callback
    try:
        while y <= y_end:
            y2 = min(y + band - 1, y_end)
            _spec[0], _spec[1], _spec[2], _spec[3] = y, y2 - y + 1, x0, w
            _gather(fb, send_buf, _spec)
            cmd = disp._set_memory_location(x0, y, x1 - 1, y2)
            bus.tx_color(cmd, send_mv[:(y2 - y + 1) * w * 2], x0, y, x1 - 1, y2,
                         disp._rotation, y2 == y_end)
            y = y2 + 1
    finally:
        bus.register_callback(disp._flush_ready_cb)
    return (b_hi - b_lo) * _PITCH * w


def _update_bars(disp, full=False):
    """Applies _band_db to the bars and peak caps, then redraws and sends only the bars and
    rows that changed. Returns the number of pixels sent."""
    now = time.ticks_ms()
    b_lo, b_hi = BANDS, 0
    y_lo, y_hi = _VIEW_H, 0
    for b in range(BANDS):
        db = max(_band_db[b], _bar_db[b] - BAR_FALL_DB)
        _bar_db[b] = db
        if db >= _peak_db[b]:
            _peak_db[b], _peak_ms[b] = db, now
        elif time.ticks_diff(now, _peak_ms[b]) > PEAK_HOLD_MS:
            _peak_db[b] = max(db, _peak_db[b] - PEAK_DECAY_DB)
        top = _VIEW_H - _db_to_px(db)
        cap = _VIEW_H - max(_CAP_H, _db_to_px(_peak_db[b]))
        old_top, old_cap = _bar_rows[2 * b], _bar_rows[2 * b + 1]
        if top == old_top and cap == old_cap:
            continue
        y_lo = min(y_lo, top, old_top, cap, old_cap)
        y_hi = max(y_hi, top, old_top, cap + _CAP_H, old_cap + _CAP_H)
        _bar_rows[2 * b], _bar_rows[2 * b + 1] = top, cap
        b_lo = min(b_lo, b)
        b_hi = b + 1
    if full:
        b_lo, b_hi, y_lo, y_hi = 0, BANDS, 0, _VIEW_H
    y_hi = min(y_hi, _VIEW_H)
    if b_lo >= b_hi or y_lo >= y_hi:
        return 0
    global _draw_us, _send_us
    t0 = time.ticks_us()
    _draw_bars(disp._landscape_fb, _rows, _bar_rows, (b_lo << 24) | (b_hi << 16) | (y_lo << 8) | y_hi)
    t1 = time.ticks_us()
    n = _send_bars(disp, b_lo, b_hi, y_lo, y_hi)
    _draw_us, _send_us = time.ticks_diff(t1, t0), time.ticks_diff(time.ticks_us(), t1)
    return n


# --- UI ------------------------------------------------------------------------------------

HEADER_Y = 34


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


def _small_label(parent, text):
    label = lv.label(parent)
    label.set_text(text)
    label.set_style_text_font(lv.font_montserrat_14, 0)
    label.set_style_text_color(lv.color_hex(0x808080), 0)
    return label


def _band_of(freq):
    for b in range(BANDS):
        if _edges[b + 2] * BIN_HZ > freq:
            return b
    return BANDS - 1


def _format_hz(hz):
    if hz >= 10000:
        return "%.1f kHz" % (hz / 1000)
    if hz >= 1000:
        return "%.2f kHz" % (hz / 1000)
    return "%d Hz" % round(hz)


class Spectrum(Activity):

    def onCreate(self):
        self.timer = None
        self.board = sys.modules.get(BOARD_MODULE)

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(0x000000), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        title = lv.label(screen)
        title.set_text("Spectrum")
        title.set_style_text_font(lv.font_montserrat_20, 0)
        title.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        title.set_pos(_VIEW_X, HEADER_Y + 8)

        # Readout in its own fixed box, so a text change only redraws that box.
        self.readout_box = _panel(screen, SCREEN_W - 8 - 220, HEADER_Y, 220, 38, 0x000000)
        self.readout = lv.label(self.readout_box)
        self.readout.set_style_text_font(lv.font_montserrat_20, 0)
        self.readout.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        self.readout.set_text("")
        self.readout.align(lv.ALIGN.RIGHT_MID, 0, 0)
        self.readout_text = None

        # What LVGL draws under the bars if it redraws this area; the bars cover it.
        _panel(screen, _VIEW_X, _VIEW_Y, VIEW_W, _VIEW_H, BG)

        for db in range(DB_TOP, DB_FLOOR - 1, -20):
            label = _small_label(screen, str(db))
            label.align(lv.ALIGN.TOP_RIGHT, _VIEW_X - 4 - SCREEN_W,
                        _VIEW_Y + min(_VIEW_H - 1, _db_y(db)) - 8)
        for f, text in ((100, "100"), (300, "300"), (1000, "1k"), (3000, "3k"), (10000, "10k")):
            label = _small_label(screen, text)
            label.align(lv.ALIGN.TOP_MID,
                        _VIEW_X + _band_of(f) * _PITCH + _BAR_W // 2 - SCREEN_W // 2,
                        _VIEW_Y + _VIEW_H + 6)
        label = _small_label(screen, "Hz")
        label.set_pos(_VIEW_X + VIEW_W + 6, _VIEW_Y + _VIEW_H + 6)
        label = _small_label(screen, "dB")
        label.set_pos(_VIEW_X + VIEW_W + 6, _VIEW_Y - 8)

        self.setContentView(screen)

    # --- lifecycle --------------------------------------------------------------

    def onResume(self, screen):
        super().onResume(screen)
        self.disp = mpos.ui.main_display
        if not hasattr(self.disp, "_landscape_fb"):
            self._set_readout("Needs landscape")
            return
        board = self.board
        if board is None or getattr(board, "_codec", None) is None:
            self._set_readout("No mic")
            return
        try:
            _start_capture(board)
        except Exception as e:
            print("Spectrum: capture failed:", e)
            _stop_capture()
            self._set_readout("Mic error")
            return
        _reset_bars()
        self.full_ticks = FULL_TICKS
        self.drawer_ms = None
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
        """(frames captured, last FFT us, last draw us, last send us, loudest Hz, capture on,
        thread alive) -- for checking
        from mpremote via mpos.ui.view.screen_stack[-1][0], since MPOS doesn't leave the app
        module in sys.modules."""
        return _frames, _fft_us, _draw_us, _send_us, _loudest_hz, _running, _thread_alive

    # --- updates ------------------------------------------------------------------

    def _set_readout(self, text):
        if text != self.readout_text:
            self.readout_text = text
            self.readout.set_text(text)

    def _drawer_blocks(self, now):
        """True while MPOS's drawer is open or still closing: drawing then would paint over
        it. When it has closed, the next draw is a full one (LVGL repainted the area)."""
        from mpos.ui import topmenu
        if topmenu.drawer_open:
            self.drawer_ms = now
            return True
        if self.drawer_ms is not None:
            if time.ticks_diff(now, self.drawer_ms) < topmenu.DRAWER_ANIM_DURATION + DRAWER_SETTLE_MS:
                return True
            self.drawer_ms = None
            self.full_ticks = 1
        return False

    def _refresh(self, _timer):
        global _new_frame
        t0 = time.ticks_us()
        now = time.ticks_ms()
        if self._drawer_blocks(now):
            return
        full = self.full_ticks > 0
        if not _new_frame and not full:
            return
        if _new_frame:
            _new_frame = False
            _analyze()
        if full:
            self.full_ticks -= 1
        rows = _update_bars(self.disp, full)
        self.tick += 1

        if self.tick % 2 == 0:  # 5 Hz, so the number is readable
            if max(_band_db) > DB_READOUT:
                self._set_readout(_format_hz(_loudest_hz))
            else:
                self._set_readout("")

        if DEBUG and time.ticks_diff(now, self.debug_ms) >= 1000:
            print("frames/s %d  fft %dus  pixels %d  ui %dus  loudest %d Hz" % (
                _frames - self.debug_frames, _fft_us, rows,
                time.ticks_diff(time.ticks_us(), t0), _loudest_hz))
            self.debug_ms, self.debug_frames = now, _frames
