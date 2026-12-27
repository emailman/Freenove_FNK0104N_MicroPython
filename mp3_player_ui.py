"""
Touch-screen MP3 player for the FNK0104N (portrait). BROWSE opens a file browser for the
microSD card: tap a folder to open it, ".." to go back up, or an .mp3 file to play it. The
other .mp3 files in that folder become the playlist, so PREV / NEXT step through it, and the
next one starts by itself when a song ends.

Needs firmware/lvgl_micropy_mp3_2026-12-02.bin (the `mp3` module) and these files on the
board: st77922.py, _st77922_init.py, st77922_touch.py, es8311.py, mp3player.py, id3.py.
Copy the music onto the SD card on the PC.

The main screen shows the song's title, performer and album from its ID3 tags (id3.py), or
the file name when it has no title tag. The browser lists songs by title too (file name
when there's none), still in file-name order; titles appear a moment after a folder opens. The built-in fonts only have ASCII, so accented
letters are shown without their accents, and other non-ASCII characters as "?". Only 44.1 kHz MP3s play (see es8311.py); others show an
error. macOS "._" files and other hidden files are left out of the browser.

How it's put together (see voice_recorder.py, which this copies, for the reasons):
  - Display/QSPI first, then the loose-file imports (touch, codec, mp3player).
  - The codec shares the touch driver's I2C bus (host 0 can't be opened twice).
  - Each song gets a fresh I2S channel, and the codec is re-initialized after BCLK is
    running (it takes its clock from BCLK). The player is held in PAUSE (silence) while
    that happens, so the start of the song isn't lost.
  - I2S callbacks can be dropped when the micropython.schedule() queue is full; the UI timer
    restarts the callback chain if it hasn't run for STALL_MS.
  - Redraws are kept small: the time text changes once a second, the progress bar moves a
    few pixels, and file-list labels are clipped with "..." instead of the list's default
    scrolling text, which would redraw forever while music decodes. A track or album title
    too wide for the screen slides back and forth a few pixels per UI tick (_ScrollText); so does
    one long row of the file browser at a time.
"""

import gc
import time

import lvgl as lv
import lcd_bus
from machine import SPI

import st77922
from task_handler import TaskHandler

DISPLAY_WIDTH = 320
DISPLAY_HEIGHT = 480
BUFFER_ROWS = 40

qspi_bus = SPI.Bus(host=2, sck=12, quad_pins=(11, 13, 14, 9))
data_bus = lcd_bus.SPIBus(spi_bus=qspi_bus, dc=-1, cs=10, freq=80_000_000, spi_mode=0, quad=True)

gc.collect()
frame_buffer = data_bus.allocate_framebuffer(
    DISPLAY_WIDTH * BUFFER_ROWS * 2, lcd_bus.MEMORY_SPIRAM | lcd_bus.MEMORY_DMA
)

display = st77922.ST77922(
    data_bus=data_bus,
    display_width=DISPLAY_WIDTH,
    display_height=DISPLAY_HEIGHT,
    frame_buffer1=frame_buffer,
    backlight_pin=41,
    backlight_on_state=st77922.STATE_HIGH,
    color_space=lv.COLOR_FORMAT.RGB565,
    rgb565_byte_swap=True,
)
display.init()
display.set_power(True)
display.set_backlight(100)

# Loose-file imports only after the display's esp_lcd panel IO is up (see CLAUDE.md).
gc.collect()
import os

import i2c
import st77922_touch
from machine import Pin, SDCard
from es8311 import ES8311
from mp3player import Mp3Player
import id3

touch_i2c_bus = i2c.I2C.Bus(host=0, scl=39, sda=38, freq=100_000)
touch_device = i2c.I2C.Device(
    bus=touch_i2c_bus, dev_id=st77922_touch.I2C_ADDR, reg_bits=st77922_touch.BITS
)
touch = st77922_touch.ST77922Touch(device=touch_device, reset_pin=48, int_pin=47)

# --- Audio ---------------------------------------------------------------------------------

# Where the sound goes. Tapping the volume box switches between the two, and the choice is saved
# in OUTPUT_FILE on the board; AUDIO_OUT is only the default until then.
#   "speaker": the onboard ES8311 codec and speaker amp (I2S on internal pins 18/21/15).
#   "aux":     an external I2S DAC board with a 3.5 mm jack (e.g. a PCM5102A board), wired to
#              the "Extended IO" (P3) and "UART" (P2) headers -- for a speaker's AUX input:
#                  DAC BCK  <- GPIO46 (P3 pin 3)      DAC VIN <- 3V3 (P3 pin 1)
#                  DAC LCK  <- GPIO45 (P3 pin 4)      DAC GND <- GND (P3 pin 2)
#                  DAC DIN  <- GPIO43 (P2 pin 3, TXD0)
#                  DAC SCK  <- GND (no master clock: the DAC makes its own)
#              On the common purple PCM5102A board, solder the jumpers on the back: H3L (XSMT)
#              middle pad to H (unmutes), H1L/H2L/H4L (FLT/DEMP/FMT) middle pad to L.
#              The codec and amp stay off, and the volume buttons are hidden: turn the
#              speaker's own volume down before the first test, since the DAC puts out full
#              line level. GPIO43 is UART0's transmit pin, which this firmware only uses for a
#              copy of the REPL output (the REPL itself is on the native USB port), so taking
#              it over is harmless. GPIO44 (UART0 receive) is left alone: driving it would feed
#              noise into the REPL as if it were typed.
AUDIO_OUT = "aux"
OUTPUT_FILE = "/audio_out.txt"

I2S_ID = 0
AUX_PINS = (46, 45, 43)  # BCK, LCK, DIN
SPEAKER_PINS = (18, 21, 15)


def _load_output():
    try:
        with open(OUTPUT_FILE) as f:
            choice = f.read().strip()
        if choice in ("aux", "speaker"):
            return choice
    except OSError:
        pass
    return AUDIO_OUT


_aux = _load_output() == "aux"  # the output chosen, used from the next _start()
_on_aux = _aux  # the output the current song was started on
I2S_IBUF = 64000  # see FRAMES_PER_WRITE
AMP_ENABLE_PIN = 1  # active-LOW

SD_CLK = 5
SD_CMD = 4
SD_DATA = (6, 7, 2, 3)
SD_MOUNT = "/sd"

# MP3 frames decoded per I2S callback (26.1 ms of audio each). mp3player.py's default of 2
# keeps up on its own, but measured here, with LVGL and touch polling running too, callbacks
# came only 16 times a second: 32 frames/s for the 38.3 needed (84% speed). More frames per
# callback means fewer callbacks to wait for.
FRAMES_PER_WRITE = 6
VOLUME_STEP = 5
STALL_MS = 500

codec = ES8311(touch_i2c_bus)
amp_enable = Pin(AMP_ENABLE_PIN, Pin.OUT, value=1)  # off until something plays
volume = 70


class _Player(Mp3Player):
    """Mp3Player that counts its I2S callbacks, so a dropped callback can be spotted, and that
    can start a song part-way through (see switch_output)."""

    calls = 0
    start_at = None  # (frames, file offset) for the next play(), or None for the beginning
    quiet_start = False  # blank the frame play() sends before the song can be paused

    def position(self):
        """(frames decoded, file offset of the next one). Only while the file is open."""
        return self.frames, self.f.tell() - (self.end - self.pos)

    def _rewind(self):  # play() calls this just before it decodes the first frame
        if self.start_at is None:
            super()._rewind()
            return
        (self.frames, offset), self.start_at = self.start_at, None
        self.f.seek(offset)
        self.pos = self.end = 0
        self.eof = False
        self._fill()

    def _decode(self, out=0):
        n = super()._decode(out)
        if self.quiet_start:
            self.quiet_start = False
            self.pcm_mv[out:out + n] = bytes(n)
        return n

    def i2s_callback(self, arg):
        self.calls += 1
        super().i2s_callback(arg)


gc.collect()
player = _Player(id=I2S_ID, sck_pin=None, ws_pin=None, sd_pin=None,  # set by _use_output()
                 ibuf=I2S_IBUF, root="/", frames_per_write=FRAMES_PER_WRITE)


def _use_output():
    """Points the stopped player at the chosen output."""
    global _on_aux
    _on_aux = _aux
    player.sck_pin, player.ws_pin, player.sd_pin = AUX_PINS if _aux else SPEAKER_PINS
    player.downmix = not _aux  # the onboard speaker is mono: mix L+R
    if not _aux:
        # The DAC's pins stay routed to the I2S port after deinit(), and the speaker uses the
        # same port, so the DAC would play along with it.
        for pin in AUX_PINS:
            Pin(pin, Pin.IN, Pin.PULL_DOWN)
    amp_enable.value(1 if _aux else 0)


def _mount_sd():
    if SD_MOUNT.strip("/") in os.listdir("/"):
        return True
    try:
        os.mount(SDCard(slot=1, width=4, clk=SD_CLK, cmd=SD_CMD, data_pins=SD_DATA), SD_MOUNT)
        return True
    except OSError as e:
        print("No SD card:", e)
        return False


_sd_ok = _mount_sd()

# --- SD card browsing ----------------------------------------------------------------------


def _list_dir(path):
    """Returns (folders, mp3s) in path, each sorted by name, case ignored."""
    dirs, files = [], []
    for entry in os.ilistdir(path):
        name, kind = entry[0], entry[1]
        if name.startswith(".") or name == "System Volume Information":
            continue  # hidden: macOS "._" files, Windows' own folder
        if kind == 0x4000:
            dirs.append(name)
        elif name.lower().endswith(".mp3"):
            files.append(name)
    dirs.sort(key=lambda n: n.lower())
    files.sort(key=lambda n: n.lower())
    return dirs, files


def _join(folder, name):
    return folder + "/" + name if folder != "/" else "/" + name


def _parent(folder):
    if folder == SD_MOUNT:
        return folder
    return folder[:folder.rfind("/")] or "/"


# --- Playback ------------------------------------------------------------------------------

_playlist = []  # full paths of the .mp3 files in the folder the current song came from
_index = -1
_pending = None  # index to start once the previous song's I2S channel has shut down
_resume = None  # (position, paused, track seconds) if _pending is a song switch_output() moved
_user_stopped = True
_last_calls = 0
_last_progress = 0
_message = ""  # error/status text shown instead of the song info
_track_seconds = 0  # ID3 TLEN tag, else Xing/VBRI frame count, else size / bitrate
_tags = {}  # the current song's ID3 title/artist/album (see id3.py)


def _start(index):
    """Starts _playlist[index]. The player must be in STOP."""
    global _index, _user_stopped, _message, _track_seconds, _last_progress, _tags, _resume
    resume, _resume = _resume, None
    paused = resume is not None and resume[1]
    _index = index
    _tags = {}
    path = _playlist[index]
    # Read the tags before the audio starts: the first read after mounting took 440 ms,
    # longer than the I2S buffer lasts (later reads take ~10 ms).
    try:
        _tags = id3.read_tags(path)  # a few small reads: big frames (album art) are skipped
    except OSError:
        pass
    _titles[path] = _tags.get("title", "")
    _use_output()
    player.start_at = resume[0] if resume else None
    player.quiet_start = paused
    try:
        player.play(path.lstrip("/"))  # root is "/"
    except (OSError, ValueError) as e:
        _message = str(e).split(": ", 1)[-1] if isinstance(e, ValueError) else "Can't open file"
        _user_stopped = True
        amp_enable.value(1)
        return
    if _aux:
        if paused:
            player.state = Mp3Player.PAUSE
    else:
        player.state = Mp3Player.PAUSE  # silence while the codec locks onto BCLK
        time.sleep_ms(50)
        codec.power_on()
        codec.set_volume(volume)
        if not paused:
            player.state = Mp3Player.RESUME
    _message = ""
    _user_stopped = False
    _last_progress = time.ticks_ms()
    if resume:
        _track_seconds = resume[2]
    elif "length_ms" in _tags:
        _track_seconds = _tags["length_ms"] // 1000
    elif player.vbr_frames:  # exact: Xing/Info/VBRI frame count (1152 samples per frame)
        _track_seconds = player.vbr_frames * 1152 // player.sample_rate
    else:
        try:
            size = os.stat(path)[6] - player.audio_start
            _track_seconds = size * 8 // player.bitrate if player.bitrate else 0
        except OSError:
            _track_seconds = 0


def play_index(index):
    """Plays _playlist[index], stopping whatever is playing first."""
    global _pending, _user_stopped, _resume
    if not 0 <= index < len(_playlist):
        return
    _resume = None
    if player.state == Mp3Player.STOP:
        _pending = None  # this replaces a song _refresh_ui was about to start
        _start(index)
    else:
        _user_stopped = True
        _pending = index  # _refresh_ui starts it once the stop has finished
        _stop_now()


def toggle_pause():
    if player.state == Mp3Player.PLAY:
        player.pause()
    elif player.state == Mp3Player.PAUSE:
        player.resume()
    elif _playlist and _pending is None:
        play_index(max(_index, 0))  # stopped: start the current song again


def stop():
    global _user_stopped, _pending, _resume
    _user_stopped = True
    _pending = _resume = None
    _stop_now()


def switch_output():
    """Switches between the DAC and the onboard speaker. A song in progress moves over: what is
    already in the I2S buffer plays out on the old output, then the song goes on from the next
    frame on the new one."""
    global _aux, _pending, _resume, _user_stopped
    _aux = not _aux
    if player.state in (Mp3Player.PLAY, Mp3Player.PAUSE, Mp3Player.RESUME):
        paused = player.state == Mp3Player.PAUSE
        player.stop()  # nothing more is decoded after this, and the file stays open a while
        _resume = (player.position(), paused, _track_seconds)
        _pending = _index
        _user_stopped = True
    # Otherwise nothing is playing, or the song about to start will use the new output.
    try:
        with open(OUTPUT_FILE, "w") as f:
            f.write("aux" if _aux else "speaker")
    except OSError as e:
        print("Output choice not saved:", e)


def _stop_now():
    # The player lets its buffered audio (up to ~0.7 s) play out before stopping, which is
    # right at the end of a song but sounds sluggish after a tap: mute that part. _start()
    # sets the volume again.
    if not _on_aux and player.state not in (Mp3Player.STOP, Mp3Player.FLUSH):
        codec.set_volume(0)
    player.stop()


def step(delta):
    if _playlist:
        # Count from a song still waiting to start (_index only changes in _start()), so that
        # quick repeated presses each move one track.
        current = _index if _pending is None else _pending
        play_index((max(current, 0) + delta) % len(_playlist))


def change_volume(delta):
    global volume
    volume = max(0, min(100, volume + delta))
    if not _on_aux and player.state not in (Mp3Player.STOP, Mp3Player.FLUSH):
        codec.set_volume(volume)


def _check_stall():
    global _last_calls, _last_progress, _stalls
    if player.state == Mp3Player.STOP:
        return
    now = time.ticks_ms()
    if player.calls != _last_calls:
        _last_calls, _last_progress = player.calls, now
    elif time.ticks_diff(now, _last_progress) > STALL_MS:
        _stalls += 1
        _last_progress = now
        player.i2s_callback(None)


_stalls = 0  # REPL diagnostic

# --- UI: main screen -----------------------------------------------------------------------

BG = 0x000000
BUTTON_COLOR = 0x303030
ACCENT = 0x0080FF
DIM_TEXT = 0x808080

screen = lv.screen_active()
screen.set_style_bg_color(lv.color_hex(BG), 0)
screen.remove_flag(lv.obj.FLAG.SCROLLABLE)


def _panel(parent, x, y, w, h, color):
    panel = lv.obj(parent)
    panel.set_size(w, h)
    panel.set_pos(x, y)
    panel.set_style_bg_color(lv.color_hex(color), 0)
    panel.set_style_bg_opa(lv.OPA.COVER, 0)
    panel.set_style_border_width(0, 0)
    panel.set_style_radius(0, 0)
    panel.set_style_pad_all(0, 0)
    panel.remove_flag(lv.obj.FLAG.SCROLLABLE)
    return panel


def _scaled_label(parent, text, color, scale):
    # Only 12/14/16 px fonts on this firmware: scale around the label's center instead.
    label = lv.label(parent)
    label.set_text(text)
    label.set_style_text_color(lv.color_hex(color), 0)
    label.set_style_transform_pivot_x(lv.pct(50), 0)
    label.set_style_transform_pivot_y(lv.pct(50), 0)
    label.set_style_transform_scale(int(lv.SCALE_NONE * scale), 0)
    return label


def _button(x, y, w, h, text, action, color=BUTTON_COLOR):
    # 2 px gaps between buttons, drawn as the screen's black background.
    b = _panel(screen, x + 2, y + 2, w - 4, h - 4, color)
    b.set_style_radius(8, 0)
    b.add_flag(lv.obj.FLAG.CLICKABLE)
    b.set_style_bg_color(lv.color_hex(ACCENT), lv.STATE.PRESSED)
    b.add_event_cb(lambda _e: action(), lv.EVENT.CLICKED, None)
    label = _scaled_label(b, text, 0xFFFFFF, 2)
    label.center()
    return b, label


title = _scaled_label(screen, "MP3 Player", 0xFFFFFF, 2)
title.align(lv.ALIGN.TOP_MID, 0, 16)


def _info_line(y, h, font, color):
    # One line of song info in its own fixed strip, so a change only redraws that strip.
    # Too-long text is cut off with "..." (the label's height is one line).
    box = _panel(screen, 0, y, DISPLAY_WIDTH, h, BG)
    label = lv.label(box)
    label.set_size(DISPLAY_WIDTH - 24, h)
    label.set_long_mode(lv.label.LONG_MODE.DOTS)
    label.set_style_text_font(font, 0)
    label.set_style_text_color(lv.color_hex(color), 0)
    label.set_style_text_align(lv.TEXT_ALIGN.CENTER, 0)
    label.set_text("")
    label.center()
    return label


class _ScrollText:
    """A one-line label that can slide sideways to show text too wide for its box.

    LVGL's own SCROLL_CIRCULAR mode moves the text 1 px on every refresh (~30 redraws/s of the
    whole strip, ~10 ms each), too much alongside MP3 decoding. Instead step() moves it a few
    pixels per UI tick (10/s), pausing at each end. Text that fits never redraws.

    The main screen's title lines scroll all the time. A browser row rests with its text cut
    off by "...", and scrolls only while _scroll_rows() has picked it (one row at a time).
    """

    STEP = 4  # px moved per UI tick
    PAUSE_TICKS = 15  # UI ticks (1.5 s) to wait at each end

    def __init__(self, box, h, font, margin=0, centered=False, always=False):
        self.box, self.font, self.margin, self.always = box, font, margin, always
        label = self.label = lv.label(box)
        label.set_style_text_font(font, 0)
        label.set_height(h)
        if centered:
            label.set_style_text_align(lv.TEXT_ALIGN.CENTER, 0)
        self.scrolling = False
        self.text_w = 0
        self.set_text("")

    def set_text(self, text):
        size = lv.point_t()
        lv.text_get_size(size, text, self.font, 0, 0, 10000, lv.TEXT_FLAG.NONE)
        self.text_w = size.x
        self.label.set_text(text)
        if self.always:
            self.start_scroll()
        else:
            self.stop_scroll()

    def too_wide(self):
        return self.text_w > self.box.get_width() - 2 * self.margin

    def start_scroll(self):
        """Lays the text out for sliding; returns False (nothing to do) if it fits."""
        self.box.update_layout()
        room = self.box.get_width() - 2 * self.margin
        label = self.label
        label.set_long_mode(lv.label.LONG_MODE.CLIP)
        label.set_width(lv.SIZE_CONTENT if self.text_w > room else room)
        label.set_x(self.margin)
        # Pixel positions the text slides between; equal when it fits.
        self.start = self.margin
        self.end = min(self.start, self.start + room - self.text_w)
        self.x, self.dir, self.wait = self.start, -1, self.PAUSE_TICKS
        self.scrolling = self.end < self.start
        return self.scrolling

    def stop_scroll(self):
        """Shows the start of the text, cut off with "..." if it doesn't fit."""
        self.scrolling = False
        label = self.label
        label.set_width(lv.pct(100))  # the browser rows have no margin
        label.set_long_mode(lv.label.LONG_MODE.DOTS)
        label.set_x(self.margin)

    def step(self):
        """Moves the text one step; True when it has just slid back to its start."""
        if not self.scrolling:
            return False
        if self.wait:
            self.wait -= 1
            return False
        self.x += self.dir * self.STEP
        back = False
        if self.x <= self.end:
            self.x, self.dir, self.wait = self.end, 1, self.PAUSE_TICKS
        elif self.x >= self.start:
            self.x, self.dir, self.wait = self.start, -1, self.PAUSE_TICKS
            back = True
        self.label.set_x(self.x)
        return back


def _scroll_line(y, h, font, color):
    box = _panel(screen, 0, y, DISPLAY_WIDTH, h, BG)  # clips the label
    line = _ScrollText(box, h, font, margin=12, centered=True, always=True)
    line.label.set_style_text_color(lv.color_hex(color), 0)
    return line


song_line = _scroll_line(54, 22, lv.font_montserrat_16, 0xFFFFFF)  # track title
artist_label = _info_line(76, 22, lv.font_montserrat_16, 0xC0C0C0)  # performer
album_line = _scroll_line(98, 20, lv.font_montserrat_14, 0xA0A0A0)
folder_label = _info_line(120, 20, lv.font_montserrat_12, DIM_TEXT)

# The fonts only have ASCII glyphs (plus LVGL's symbols): anything else would come out
# blank. Swap common accented letters and typographic punctuation for plain ASCII.
_ACCENTED = "ÀÁÂÃÄÅàáâãäåÇçÈÉÊËèéêëÌÍÎÏìíîïÑñÒÓÔÕÖØòóôõöøÙÚÛÜùúûüÝýÿ"
_PLAIN = "AAAAAAaaaaaaCcEEEEeeeeIIIIiiiiNnOOOOOOooooooUUUUuuuuYyy"
_SPECIAL = {"ß": "ss", "Æ": "AE", "æ": "ae", "Œ": "OE", "œ": "oe", "‘": "'", "’": "'",
            "“": '"', "”": '"', "–": "-", "—": "-", "…": "..."}


def _ascii(text):
    if all(ord(c) < 128 for c in text):
        return text
    out = []
    for c in text:
        if ord(c) < 128:
            out.append(c)
        elif c in _SPECIAL:
            out.append(_SPECIAL[c])
        else:
            i = _ACCENTED.find(c)
            out.append(_PLAIN[i] if i >= 0 else "?")
    return "".join(out)

BAR_X = 20
BAR_Y = 150
BAR_W = DISPLAY_WIDTH - 2 * BAR_X
BAR_H = 12
bar_track = _panel(screen, BAR_X, BAR_Y, BAR_W, BAR_H, 0x303030)
bar_fill = _panel(bar_track, 0, 0, 0, BAR_H, ACCENT)

time_box = _panel(screen, 0, 168, DISPLAY_WIDTH, 24, BG)
time_label = lv.label(time_box)
time_label.set_style_text_font(lv.font_montserrat_16, 0)
time_label.set_style_text_color(lv.color_hex(0xC0C0C0), 0)
time_label.set_text("")
time_label.center()

ROW_H = 92
ROW1 = 200
ROW2 = ROW1 + ROW_H
ROW3 = ROW2 + ROW_H
QUARTER = DISPLAY_WIDTH // 4
THIRD = DISPLAY_WIDTH // 3

_button(0, ROW1, QUARTER, ROW_H, lv.SYMBOL.PREV, lambda: step(-1))
_, play_label = _button(QUARTER, ROW1, QUARTER, ROW_H, lv.SYMBOL.PLAY, toggle_pause)
_button(2 * QUARTER, ROW1, QUARTER, ROW_H, lv.SYMBOL.STOP, stop)
_button(3 * QUARTER, ROW1, QUARTER, ROW_H, lv.SYMBOL.NEXT, lambda: step(1))

minus_button, _ = _button(0, ROW2, THIRD, ROW_H, lv.SYMBOL.MINUS,
                          lambda: change_volume(-VOLUME_STEP))
plus_button, _ = _button(DISPLAY_WIDTH - THIRD, ROW2, THIRD, ROW_H, lv.SYMBOL.PLUS,
                         lambda: change_volume(VOLUME_STEP))
# The volume box is also the DAC / speaker switch.
volume_box, _old = _button(THIRD, ROW2, DISPLAY_WIDTH - 2 * THIRD, ROW_H, "", switch_output)
_old.delete()
volume_label = _scaled_label(volume_box, "", 0xFFFFFF, 1.5)
volume_label.align(lv.ALIGN.CENTER, 0, -14)
output_label = lv.label(volume_box)
output_label.set_style_text_font(lv.font_montserrat_16, 0)
output_label.set_style_text_color(lv.color_hex(ACCENT), 0)
output_label.set_text("")
output_label.align(lv.ALIGN.CENTER, 0, 18)


def _show_output():
    volume_label.set_text("AUX out" if _aux else "Vol %d" % volume)
    output_label.set_text(lv.SYMBOL.AUDIO + " DAC" if _aux else lv.SYMBOL.VOLUME_MAX + " SPK")
    for button in (minus_button, plus_button):
        if _aux:  # the DAC has no volume control: use the external speaker's own
            button.add_flag(lv.obj.FLAG.HIDDEN)
        else:
            button.remove_flag(lv.obj.FLAG.HIDDEN)
    volume_box.invalidate()


_button(0, ROW3, DISPLAY_WIDTH, DISPLAY_HEIGHT - ROW3, lv.SYMBOL.DIRECTORY + "  BROWSE",
        lambda: open_browser(), 0x004080)

# --- UI: file browser (full-screen overlay, built on demand) -------------------------------

HEADER_H = 56
ROW_HEIGHT = 52
_browser = None
_browse_dir = SD_MOUNT
# Track titles are filled into the browser's rows after it opens, a few per UI tick, from
# _fill_titles(): reading every file's tags up front would hold up the decoder for ~10 ms
# per file (440 ms for the first read after mounting). Titles are kept for later visits.
_titles = {}  # path -> title from its ID3 tags, or "" when it has none
_title_queue = []  # (row's _ScrollText, path) still to look up
_rows = []  # the open browser's rows, as _ScrollText
_row_scrolling = -1  # index in _rows of the row now scrolling, or -1
TITLE_BUDGET_MS = 20  # time per UI tick (every 100 ms) spent reading tags


def open_browser(folder=None):
    global _browser, _browse_dir, _last_ui, _title_queue, _row_scrolling
    if not _sd_ok:
        return
    folder = folder or _browse_dir
    try:
        dirs, files = _list_dir(folder)
    except OSError:
        if folder != SD_MOUNT:
            open_browser(SD_MOUNT)
        return
    _browse_dir = folder
    _rows.clear()
    _row_scrolling = -1
    old = _browser
    _browser = _panel(screen, 0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, BG)
    _browser.set_style_text_font(lv.font_montserrat_16, 0)
    if old is not None:
        old.delete_async()  # we're inside an event callback of one of its children

    header = _panel(_browser, 0, 0, DISPLAY_WIDTH, HEADER_H, BUTTON_COLOR)
    header.add_flag(lv.obj.FLAG.CLICKABLE)
    header.add_event_cb(lambda _e: close_browser(), lv.EVENT.CLICKED, None)
    back = lv.label(header)
    back.set_text(lv.SYMBOL.LEFT + " Back")
    back.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
    back.align(lv.ALIGN.LEFT_MID, 12, 0)
    where = lv.label(header)
    where.set_width(DISPLAY_WIDTH - 110)
    where.set_long_mode(lv.label.LONG_MODE.DOTS)
    where.set_style_text_align(lv.TEXT_ALIGN.RIGHT, 0)
    where.set_style_text_color(lv.color_hex(0xC0C0C0), 0)
    where.set_text(folder[len(SD_MOUNT):] or "/")
    where.align(lv.ALIGN.RIGHT_MID, -12, 0)

    file_list = lv.list(_browser)
    file_list.set_size(DISPLAY_WIDTH, DISPLAY_HEIGHT - HEADER_H)
    file_list.set_pos(0, HEADER_H)
    file_list.set_style_bg_color(lv.color_hex(BG), 0)
    file_list.set_style_border_width(0, 0)
    file_list.set_style_radius(0, 0)
    file_list.set_style_pad_all(0, 0)
    file_list.set_style_pad_row(0, 0)

    def add_row(icon, text, color, cb):
        row = file_list.add_button(icon, None)
        row.set_height(ROW_HEIGHT)
        row.set_style_bg_color(lv.color_hex(0x101010), 0)
        row.set_style_text_color(lv.color_hex(color), 0)
        row.set_style_border_color(lv.color_hex(0x303030), 0)
        row.add_event_cb(cb, lv.EVENT.CLICKED, None)
        # The list's own label would scroll long names endlessly, redrawing all the time (and
        # eating CPU the decoder needs). Instead the text sits in a clipping box of its own,
        # cut off with "...", and _scroll_rows() slides one long row at a time.
        box = lv.obj(row)
        box.remove_style_all()
        box.set_height(20)
        box.set_flex_grow(1)
        box.remove_flag(lv.obj.FLAG.CLICKABLE)  # taps go to the row
        box.remove_flag(lv.obj.FLAG.SCROLLABLE)
        line = _ScrollText(box, 20, lv.font_montserrat_16)
        line.set_text(text)
        _rows.append(line)
        return line

    if folder != SD_MOUNT:
        add_row(lv.SYMBOL.UP, "..", 0xC0C0C0, lambda _e: open_browser(_parent(folder)))
    for name in dirs:
        add_row(lv.SYMBOL.DIRECTORY, name, 0xFFD040,
                lambda _e, p=_join(folder, name): open_browser(p))
    paths = [_join(folder, n) for n in files]
    _title_queue = []
    for i, name in enumerate(files):
        current = _index >= 0 and _index < len(_playlist) and _playlist[_index] == paths[i]
        title = _titles.get(paths[i])
        line = add_row(lv.SYMBOL.AUDIO, _ascii(title) if title else name,
                        ACCENT if current else 0xFFFFFF,
                        lambda _e, ps=paths, i=i: _pick(ps, i))
        if title is None:
            _title_queue.append((line, paths[i]))
    if not dirs and not files:
        file_list.add_text("No folders or .mp3 files here")
    gc.collect()


def _fill_titles():
    """Swaps file names for track titles in the open browser, for up to TITLE_BUDGET_MS."""
    t0 = time.ticks_ms()
    while _title_queue and time.ticks_diff(time.ticks_ms(), t0) < TITLE_BUDGET_MS:
        line, path = _title_queue.pop(0)
        try:
            title = id3.read_tags(path).get("title", "")
        except OSError:
            title = ""
        _titles[path] = title
        if title:
            line.set_text(_ascii(title))


def _scroll_rows():
    """Slides one too-long, on-screen browser row back and forth, then moves on to the next."""
    global _row_scrolling
    n = len(_rows)
    if 0 <= _row_scrolling < n:
        line = _rows[_row_scrolling]
        if not line.scrolling:
            pass  # its text was just replaced (a title came in): pick again
        elif line.step():
            line.stop_scroll()  # one full pass done
        else:
            return
    for k in range(1, n + 1):
        i = (_row_scrolling + k) % n
        line = _rows[i]
        if line.too_wide() and line.box.is_visible() and line.start_scroll():
            _row_scrolling = i
            return
    _row_scrolling = -1


def close_browser():
    global _browser, _last_ui, _title_queue
    if _browser is None:
        return
    _title_queue = []  # its labels are about to be deleted
    _rows.clear()
    _browser.delete_async()
    _browser = None
    _last_ui = None  # redraw the main screen's text next tick


def _pick(paths, i):
    global _playlist
    close_browser()
    _playlist = paths
    play_index(i)


# --- UI refresh ----------------------------------------------------------------------------

_last_ui = None


def _fmt(seconds):
    return "%d:%02d" % (seconds // 60, seconds % 60)


def _refresh_ui(_timer):
    global _pending, _last_ui, _user_stopped
    _check_stall()

    state = player.state
    if state == Mp3Player.STOP:
        if _pending is not None:
            i, _pending = _pending, None
            _start(i)
            state = player.state
        elif not _user_stopped and _playlist:
            # The song ended by itself: go on to the next one in its folder.
            if _index + 1 < len(_playlist):
                _start(_index + 1)
                state = player.state
            else:
                _user_stopped = True
        if player.state == Mp3Player.STOP and _pending is None:
            amp_enable.value(1)

    if _browser is not None:
        _fill_titles()
        _scroll_rows()
        return  # covers the whole screen

    playing = state != Mp3Player.STOP and _index >= 0
    artist = album = folder = ""
    if _index >= 0 and _playlist:
        path = _playlist[_index]
        name = path[path.rfind("/") + 1:]
        folder = _parent(path)[len(SD_MOUNT):] or "/"
        folder = "%s  (%d of %d)" % (folder, _index + 1, len(_playlist))
        if _message:
            song, artist = _message, name
        else:
            # No title tag: show the file name instead.
            song = _tags.get("title") or (name[:-4] if name.lower().endswith(".mp3") else name)
            artist = _tags.get("artist", "")
            album = _tags.get("album", "")
    else:
        song = "Tap BROWSE to pick a song" if _sd_ok else "Insert an SD card and reset"
    if playing:
        elapsed = player.frames * 1152 // 44100
        total = _track_seconds
        when = _fmt(elapsed) + (" / " + _fmt(total) if total else "")
        fill = min(BAR_W, elapsed * BAR_W // total) if total else 0
    else:
        when, fill = "", 0
    paused = state == Mp3Player.PAUSE or not playing
    ui = (song, folder, when, fill, paused, volume, artist, album, _aux)
    if ui == _last_ui:
        song_line.step()
        album_line.step()
        return
    last, _last_ui = _last_ui, ui
    if last is None or last[0] != song:
        song_line.set_text(_ascii(song))
    else:
        song_line.step()
    if last is None or last[6] != artist:
        artist_label.set_text(_ascii(artist))
    if last is None or last[7] != album:
        album_line.set_text(_ascii(album))
    else:
        album_line.step()
    if last is None or last[1] != folder:
        folder_label.set_text(_ascii(folder))
    if last is None or last[2] != when:
        time_label.set_text(when)
        time_box.invalidate()
    if last is None or last[3] != fill:
        bar_fill.set_width(fill)
    if last is None or last[4] != paused:
        play_label.set_text(lv.SYMBOL.PLAY if paused else lv.SYMBOL.PAUSE)
        play_label.get_parent().invalidate()  # scaled label: see fnk0104n-lvgl-text
    if last is None or last[5] != volume or last[8] != _aux:
        _show_output()


_ui_timer = lv.timer_create(_refresh_ui, 100, None)
task_handler = TaskHandler()

print("MP3 player running. Tap BROWSE to pick a song from the SD card.")
