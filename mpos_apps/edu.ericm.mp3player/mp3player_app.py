"""MP3 Player for MicroPythonOS on the FNK0104N: browse the SD card, play its MP3s.

A port of the repo's mp3_player_ui.py (old lvgl_micropython firmware) to an MPOS app, in
landscape. BROWSE opens a browser of /sdcard: tap a folder to open it, ".." to go up, or a
song to play it. The other .mp3 files in that folder become the playlist, so PREV / NEXT step
through it, and the next song starts by itself when one ends. Titles, performer and album come
from the ID3 tags (id3.py, the repo's own); the file name is shown when there's no title.

Decoding is MPOS's own: its firmware has the minimp3 `mp3dec` module, and the playback loop is
MPOS's MP3Stream, which decodes on its own thread and releases the GIL while decoding. Measured
on hardware (2026-12-10): a 320 kbps stereo file plays in real time, with no gaps.

The sound goes to the PCM5102A AUX DAC in stereo, or to the onboard speaker. Tapping the volume
box (it shows DAC or SPK) switches between them, carrying on from the same place in the song; the
choice is saved. The onboard speaker is mono: the ES8311 plays only the left I2S slot, so MPOS's player
loses whatever is panned right (confirmed by ear with a left-tone/right-tone test file). So
the app doesn't use AudioManager.player(); it builds MP3Stream through downmix.py, which opens
the output as mono I2S and averages each L/R pair. downmix.py also does the volume, in 0.4 dB
steps (MPOS's own has only 6 dB steps), times a per-track gain that levels quiet albums from
their loudness tags (_track_gain). Everything else (the board's codec and amp hooks, the warm
output, pause, progress) is still MPOS's code.

Threads. One worker thread plays a whole playlist run: it reads the song's tags, plays the
stream (blocking), then moves on to the next song, so auto-advance doesn't depend on the UI
timer. The worker never touches LVGL. The 100 ms UI timer (running only while the app is in
the foreground) reads the worker's state and starts a requested song. Picking another song
records the request and tells the worker to stop (it notices within one decode chunk); poll(),
called by the UI timer, starts the new worker once the old one has ended, so the I2S channel is
never opened twice. Button handlers must never wait for the worker: MicroPython runs LVGL's
scheduled callbacks on whichever Python thread is running, sometimes the worker itself, which
would then wait for its own end (until 2026-12-25, NEXT often showed "Player is busy").

Leaving the app (back swipe) stops the music in onDestroy.

Known limitation (MPOS, documented in README): background HTTPS requests (the top bar's
weather every 15 min, and the OS update / App Store checks after boot) hold the GIL ~1.3 s,
longer than the I2S buffer lasts, so a song can skip once when one happens.
"""
import _thread
import gc
import os
import time

import lvgl as lv
from mpos import Activity, AudioManager

import downmix
import id3

DEBUG = False

SD_MOUNT = "/sdcard"
VOLUME_STEP = 5
UI_MS = 100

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


def _sd_present():
    try:
        os.stat(SD_MOUNT)
        return True
    except OSError:
        return False


# The fonts only have ASCII glyphs (plus LVGL's symbols): anything else would come out blank.
# Swap common accented letters and typographic punctuation for plain ASCII.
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


def _fmt(seconds):
    return "%d:%02d" % (seconds // 60, seconds % 60)


# Levelling: a quiet track is boosted toward LEVEL_TARGET (an RMS on the 16-bit scale, about
# -16 dBFS), never past its tagged peak and never by more than MAX_BOOST. Loud tracks are
# left alone (never cut), so volume 100 stays as loud as before. Measured 2026-12-10: "Dirdy
# Birdies Jug Band, The / Endangered Species" averages 1915 with peaks of 14241, while the
# other albums on the card average 4000-7500, so it played ~10 dB quieter.
LEVEL_TARGET = 5000
MAX_BOOST = 4.0  # +12 dB
RG_PREAMP_DB = 3.0  # ReplayGain's reference is quieter than LEVEL_TARGET (not tested: no
#                    file on the card has ReplayGain tags)


def _track_gain(tags):
    """Linear gain (>= 1) that levels a quiet track, from its loudness tags; 1.0 if none."""
    if tags.get("wmp_average"):
        gain = LEVEL_TARGET / tags["wmp_average"]
        peak = tags.get("wmp_peak")
        limit = 32767 / peak if peak else MAX_BOOST
    elif "rg_gain_db" in tags:
        gain = 10 ** ((tags["rg_gain_db"] + RG_PREAMP_DB) / 20)
        peak = tags.get("rg_peak")
        limit = 1 / peak if peak else MAX_BOOST
    else:
        return 1.0
    return max(1.0, min(gain, limit, MAX_BOOST))


# --- Playback ------------------------------------------------------------------------------


class _Playback:
    """The playlist and the worker thread that plays it. Shared by UI and worker: the worker
    writes index/tags/stream/message/alive, the UI only reads them (and sets cancel).
    Only poll() starts a worker, when none is alive."""

    def __init__(self):
        self.playlist = []  # full paths of the .mp3 files in the song's folder
        self.index = -1
        self.tags = {}
        self.stream = None
        self.message = ""  # error text shown instead of the song info
        self.alive = False
        self.cancel = False
        self.request = None  # playlist index to play once the worker has ended
        self.start_at = (0, False)  # (ms, paused) for the first song of the next run
        self.worker_id = None  # its thread
        self.volume = AudioManager.get_volume()
        self.songs = 0  # songs started -- diagnostics

    def _worker(self, start, at_ms, paused):
        self.worker_id = _thread.get_ident()
        i = start
        try:
            while not self.cancel and 0 <= i < len(self.playlist):
                path = self.playlist[i]
                try:
                    tags = id3.read_tags(path)
                except OSError:
                    tags = {}
                if self.cancel:
                    break  # another song was picked: index and tags are now its own
                self.tags = tags
                result = []
                gain = _track_gain(tags)
                if DEBUG:
                    print("track gain %.2f" % gain, path)
                stream = downmix.make_stream(path, on_complete=result.append,
                                             volume=self.volume, track_gain=gain)
                if at_ms:
                    stream.seek(at_ms)  # play() jumps there before its first read
                if paused:
                    stream.pause()
                at_ms, paused = 0, False
                self.stream = stream
                self.message = ""
                self.songs += 1
                if self.cancel:
                    break
                stream.play()  # blocks until the song ends, fails or is stopped
                if self.cancel:
                    break
                if not result or str(result[0]).startswith("Error"):
                    # No on_complete at all means the I2S output didn't open.
                    msg = str(result[0])[len("Error: "):] if result else ""
                    self.message = msg or "Can't play this file"
                    break
                i += 1
                if i < len(self.playlist):
                    self.index = i
        except Exception as e:
            self.message = str(e) or "Playback failed"
        finally:
            self.stream = None
            self.alive = False

    def stop(self):
        """Tells the worker to stop, without waiting for it (see the module docstring)."""
        self.request = None
        self.cancel = True
        stream = self.stream
        if stream is not None:
            stream.resume()  # a paused stream would wait forever
            stream.stop()

    def close(self, timeout_ms=500):
        """Stops, and waits for the I2S output to be free unless we're on the worker's thread."""
        self.stop()
        if _thread.get_ident() == self.worker_id:
            return
        t0 = time.ticks_ms()
        while self.alive and time.ticks_diff(time.ticks_ms(), t0) < timeout_ms:
            time.sleep_ms(10)

    def play(self, index, at_ms=0, paused=False):
        """Plays playlist[index] as soon as the current song has stopped."""
        if not 0 <= index < len(self.playlist):
            return
        self.stop()
        self.start_at = (at_ms, paused)
        self.index = index
        self.tags = {}
        self.message = ""
        self.request = index  # the UI timer's poll() starts it

    def poll(self):
        """Starts the requested song if no worker is running. Only the UI timer may call this:
        two callers at once, on different threads, could each start a worker."""
        index = self.request
        if index is None or self.alive:
            return
        self.request = None
        try:
            AudioManager.stop()  # anything another app left playing
        except Exception:
            pass
        from mpos import TaskManager
        self.index = index
        self.tags = {}
        self.message = ""
        self.cancel = False
        self.alive = True
        _thread.stack_size(TaskManager.good_stack_size())
        _thread.start_new_thread(self._worker, (index,) + self.start_at)

    def toggle_pause(self):
        stream = self.stream
        if stream is not None and self.alive and not self.cancel:
            if stream.is_paused():
                stream.resume()
            else:
                stream.pause()
        elif self.playlist and self.request is None:
            self.play(max(self.index, 0))  # stopped: start the current song again

    def step(self, delta):
        if self.playlist:
            self.play((max(self.index, 0) + delta) % len(self.playlist))

    def switch_output(self):
        """DAC <-> onboard speaker. A song in progress carries on from the same place."""
        downmix.set_aux(not downmix.is_aux())
        stream = self.stream
        if self.request is None and self.alive and not self.cancel and stream is not None:
            self.play(self.index, stream.get_progress_ms() or 0, stream.is_paused())
        # Otherwise nothing is playing, or the song about to start uses the new output.

    def change_volume(self, delta):
        self.volume = max(0, min(100, self.volume + delta))
        AudioManager.set_volume(self.volume)
        stream = self.stream
        if stream is not None:
            stream.set_volume(self.volume)

    def state(self):
        """(playing, paused, elapsed s, total s)"""
        stream = self.stream
        if stream is None or not self.alive or self.cancel:
            return False, False, 0, 0
        elapsed = (stream.get_progress_ms() or 0) // 1000
        total = (stream.get_duration_ms() or 0) // 1000
        if not total and "length_ms" in self.tags:
            total = self.tags["length_ms"] // 1000
        return True, stream.is_paused(), elapsed, total


_pb = None  # the one _Playback, created by the first onCreate

# --- UI helpers ----------------------------------------------------------------------------

SCREEN_W = 480
SCREEN_H = 320
TOP = 34  # below MPOS's top bar
BG = 0x000000
BUTTON_COLOR = 0x303030
ACCENT = 0x0080FF
DIM_TEXT = 0x808080


def _panel(parent, x, y, w, h, color):
    panel = lv.obj(parent)
    panel.remove_style_all()
    panel.set_size(w, h)
    panel.set_pos(x, y)
    panel.set_style_bg_color(lv.color_hex(color), 0)
    panel.set_style_bg_opa(lv.OPA.COVER, 0)
    panel.remove_flag(lv.obj.FLAG.SCROLLABLE)
    panel.remove_flag(lv.obj.FLAG.CLICKABLE)
    return panel


class _ScrollText:
    """A one-line label that can slide sideways to show text too wide for its box.

    LVGL's own SCROLL_CIRCULAR mode redraws the strip on every refresh, too much alongside MP3
    decoding (see mp3_player_ui.py). Instead step() moves it a few pixels per UI tick,
    pausing at each end. Text that fits never redraws. The main screen's lines scroll all
    the time; a browser row scrolls only while _scroll_rows() has picked it.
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
        self.start = self.margin
        self.end = min(self.start, self.start + room - self.text_w)
        self.x, self.dir, self.wait = self.start, -1, self.PAUSE_TICKS
        self.scrolling = self.end < self.start
        return self.scrolling

    def stop_scroll(self):
        """Shows the start of the text, cut off with "..." if it doesn't fit."""
        self.scrolling = False
        label = self.label
        label.set_width(lv.pct(100))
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


# --- The app -------------------------------------------------------------------------------

HEADER_H = 44  # browser header
ROW_HEIGHT = 44  # browser rows
TITLE_BUDGET_MS = 20  # time per UI tick spent reading tags for the browser
BAR_X = 20
BAR_W = SCREEN_W - 2 * BAR_X
BAR_H = 10
BTN_W = SCREEN_W // 4
ROW1 = 176
ROW2 = 248
BTN_H = 72


class Mp3PlayerApp(Activity):

    def onCreate(self):
        global _pb
        if _pb is None:
            _pb = _Playback()
        self.timer = None
        self.browser = None
        self.browse_dir = SD_MOUNT
        self.titles = {}  # path -> title from its ID3 tags, or "" when it has none
        self.title_queue = []  # (row's _ScrollText, path) still to look up
        self.rows = []  # the open browser's rows
        self.row_scrolling = -1
        self.last_ui = None

        screen = lv.obj()
        screen.set_style_bg_color(lv.color_hex(BG), 0)
        screen.set_style_pad_all(0, 0)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)
        self.screen = screen

        self.song_line = self._scroll_line(TOP + 2, 28, lv.font_montserrat_24, 0xFFFFFF)
        self.artist_label = self._info_line(TOP + 32, 22, lv.font_montserrat_18, 0xC0C0C0)
        self.album_line = self._scroll_line(TOP + 56, 20, lv.font_montserrat_16, 0xA0A0A0)
        self.folder_label = self._info_line(TOP + 78, 18, lv.font_montserrat_14, DIM_TEXT)

        self.bar_track = _panel(screen, BAR_X, TOP + 104, BAR_W, BAR_H, 0x303030)
        self.bar_fill = _panel(self.bar_track, 0, 0, 0, BAR_H, ACCENT)
        self.time_box = _panel(screen, 0, TOP + 116, SCREEN_W, 24, BG)
        self.time_label = lv.label(self.time_box)
        self.time_label.set_style_text_font(lv.font_montserrat_16, 0)
        self.time_label.set_style_text_color(lv.color_hex(0xC0C0C0), 0)
        self.time_label.set_text("")
        self.time_label.center()

        self._button(0, ROW1, BTN_W, BTN_H, lv.SYMBOL.PREV, lambda: _pb.step(-1))
        _, self.play_label = self._button(BTN_W, ROW1, BTN_W, BTN_H, lv.SYMBOL.PLAY,
                                          _pb.toggle_pause)
        self._button(2 * BTN_W, ROW1, BTN_W, BTN_H, lv.SYMBOL.STOP, _pb.stop)
        self._button(3 * BTN_W, ROW1, BTN_W, BTN_H, lv.SYMBOL.NEXT, lambda: _pb.step(1))

        self._button(0, ROW2, BTN_W, BTN_H, lv.SYMBOL.MINUS,
                     lambda: _pb.change_volume(-VOLUME_STEP))
        # The volume box is also the DAC / speaker switch.
        self.volume_box, self.volume_label = self._button(BTN_W, ROW2, BTN_W, BTN_H, "",
                                                          self._switch_output)
        self.volume_label.set_style_text_font(lv.font_montserrat_20, 0)
        self.volume_label.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        self.volume_label.align(lv.ALIGN.CENTER, 0, -10)
        self.output_label = lv.label(self.volume_box)  # where the sound goes
        self.output_label.set_style_text_font(lv.font_montserrat_16, 0)
        self.output_label.set_style_text_color(lv.color_hex(ACCENT), 0)
        self._show_output()
        self._button(2 * BTN_W, ROW2, BTN_W, BTN_H, lv.SYMBOL.PLUS,
                     lambda: _pb.change_volume(VOLUME_STEP))
        self._button(3 * BTN_W, ROW2, BTN_W, BTN_H, lv.SYMBOL.DIRECTORY,
                     lambda: self.open_browser(), 0x004080)

        self.setContentView(screen)

    def _switch_output(self):
        _pb.switch_output()
        self._show_output()

    def _show_output(self):
        self.output_label.set_text(lv.SYMBOL.AUDIO + " DAC" if downmix.is_aux()
                                   else lv.SYMBOL.VOLUME_MAX + " SPK")
        self.output_label.align(lv.ALIGN.CENTER, 0, 14)

    def _info_line(self, y, h, font, color):
        # One line of song info in its own fixed strip, so a change only redraws that strip.
        box = _panel(self.screen, 0, y, SCREEN_W, h, BG)
        label = lv.label(box)
        label.set_size(SCREEN_W - 24, h)
        label.set_long_mode(lv.label.LONG_MODE.DOTS)
        label.set_style_text_font(font, 0)
        label.set_style_text_color(lv.color_hex(color), 0)
        label.set_style_text_align(lv.TEXT_ALIGN.CENTER, 0)
        label.set_text("")
        label.center()
        return label

    def _scroll_line(self, y, h, font, color):
        box = _panel(self.screen, 0, y, SCREEN_W, h, BG)  # clips the label
        line = _ScrollText(box, h, font, margin=12, centered=True, always=True)
        line.label.set_style_text_color(lv.color_hex(color), 0)
        return line

    def _button(self, x, y, w, h, text, action, color=BUTTON_COLOR):
        # 2 px gaps between buttons, drawn as the screen's black background.
        b = _panel(self.screen, x + 2, y + 2, w - 4, h - 4, color)
        b.set_style_radius(8, 0)
        b.add_flag(lv.obj.FLAG.CLICKABLE)
        b.set_style_bg_color(lv.color_hex(ACCENT), lv.STATE.PRESSED)
        b.add_event_cb(lambda _e: action(), lv.EVENT.CLICKED, None)
        label = lv.label(b)
        label.set_text(text)
        label.set_style_text_font(lv.font_montserrat_28, 0)
        label.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        label.center()
        return b, label

    # --- lifecycle --------------------------------------------------------------

    def onResume(self, screen):
        super().onResume(screen)
        self.last_ui = None  # redraw everything on the next tick
        if self.timer is None:
            self.timer = lv.timer_create(self._refresh, UI_MS, None)

    def onPause(self, screen):
        super().onPause(screen)
        if self.timer is not None:
            self.timer.delete()
            self.timer = None

    def onDestroy(self, screen):
        _pb.close()
        super().onDestroy(screen)

    @staticmethod
    def debug_stats():
        """(alive, index, songs started, playing, paused, elapsed s, total s, message) -- for
        checking from mpremote via mpos.ui.view.screen_stack[-1][0]."""
        return (_pb.alive, _pb.index, _pb.songs) + _pb.state() + (_pb.message,)

    @staticmethod
    def playback():
        """The _Playback object, for driving playback from mpremote in tests (it doesn't
        touch LVGL, so that's safe while the app runs)."""
        return _pb

    # --- file browser (an overlay below the top bar, built on demand) -----------------

    def open_browser(self, folder=None):
        if not _sd_present():
            _pb.message = "No SD card"
            self.last_ui = None
            return
        folder = folder or self.browse_dir
        try:
            dirs, files = _list_dir(folder)
        except OSError:
            if folder != SD_MOUNT:
                self.open_browser(SD_MOUNT)
            return
        self.browse_dir = folder
        self.rows = []
        self.row_scrolling = -1
        old = self.browser
        browser = self.browser = _panel(self.screen, 0, TOP, SCREEN_W, SCREEN_H - TOP, BG)
        browser.add_flag(lv.obj.FLAG.CLICKABLE)  # keep taps off the buttons underneath
        browser.set_style_text_font(lv.font_montserrat_18, 0)
        if old is not None:
            old.delete_async()  # we're inside an event callback of one of its children

        header = _panel(browser, 0, 0, SCREEN_W, HEADER_H, BUTTON_COLOR)
        header.add_flag(lv.obj.FLAG.CLICKABLE)
        header.add_event_cb(lambda _e: self.close_browser(), lv.EVENT.CLICKED, None)
        back = lv.label(header)
        back.set_text(lv.SYMBOL.LEFT + " Back")
        back.set_style_text_color(lv.color_hex(0xFFFFFF), 0)
        back.align(lv.ALIGN.LEFT_MID, 12, 0)
        where = lv.label(header)
        where.set_width(SCREEN_W - 130)
        where.set_long_mode(lv.label.LONG_MODE.DOTS)
        where.set_style_text_align(lv.TEXT_ALIGN.RIGHT, 0)
        where.set_style_text_color(lv.color_hex(0xC0C0C0), 0)
        where.set_text(_ascii(folder[len(SD_MOUNT):] or "/"))
        where.align(lv.ALIGN.RIGHT_MID, -12, 0)

        file_list = lv.list(browser)
        file_list.set_size(SCREEN_W, SCREEN_H - TOP - HEADER_H)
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
            # The list's own label would scroll long names endlessly; the text sits in a
            # clipping box of its own, and _scroll_rows() slides one long row at a time.
            box = lv.obj(row)
            box.remove_style_all()
            box.set_height(22)
            box.set_flex_grow(1)
            box.remove_flag(lv.obj.FLAG.CLICKABLE)  # taps go to the row
            box.remove_flag(lv.obj.FLAG.SCROLLABLE)
            line = _ScrollText(box, 22, lv.font_montserrat_18)
            line.set_text(text)
            self.rows.append(line)
            return line

        if folder != SD_MOUNT:
            add_row(lv.SYMBOL.UP, "..", 0xC0C0C0,
                    lambda _e: self.open_browser(_parent(folder)))
        for name in dirs:
            add_row(lv.SYMBOL.DIRECTORY, _ascii(name), 0xFFD040,
                    lambda _e, p=_join(folder, name): self.open_browser(p))
        paths = [_join(folder, n) for n in files]
        current = _pb.playlist[_pb.index] if 0 <= _pb.index < len(_pb.playlist) else None
        self.title_queue = []
        for i, name in enumerate(files):
            title = self.titles.get(paths[i])
            line = add_row(lv.SYMBOL.AUDIO, _ascii(title) if title else _ascii(name),
                           ACCENT if paths[i] == current else 0xFFFFFF,
                           lambda _e, ps=paths, i=i: self._pick(ps, i))
            if title is None:
                self.title_queue.append((line, paths[i]))
        if not dirs and not files:
            file_list.add_text("No folders or .mp3 files here")
        gc.collect()

    def _fill_titles(self):
        """Swaps file names for track titles in the open browser, for up to TITLE_BUDGET_MS."""
        t0 = time.ticks_ms()
        while self.title_queue and time.ticks_diff(time.ticks_ms(), t0) < TITLE_BUDGET_MS:
            line, path = self.title_queue.pop(0)
            try:
                title = id3.read_tags(path).get("title", "")
            except OSError:
                title = ""
            self.titles[path] = title
            if title:
                line.set_text(_ascii(title))

    def _scroll_rows(self):
        """Slides one too-long, on-screen browser row back and forth, then the next."""
        rows = self.rows
        n = len(rows)
        if 0 <= self.row_scrolling < n:
            line = rows[self.row_scrolling]
            if not line.scrolling:
                pass  # its text was just replaced (a title came in): pick again
            elif line.step():
                line.stop_scroll()  # one full pass done
            else:
                return
        for k in range(1, n + 1):
            i = (self.row_scrolling + k) % n
            line = rows[i]
            if line.too_wide() and line.box.is_visible() and line.start_scroll():
                self.row_scrolling = i
                return
        self.row_scrolling = -1

    def close_browser(self):
        if self.browser is None:
            return
        self.title_queue = []  # its labels are about to be deleted
        self.rows = []
        self.browser.delete_async()
        self.browser = None
        self.last_ui = None  # redraw the main screen's text next tick

    def _pick(self, paths, i):
        self.close_browser()
        _pb.playlist = paths
        _pb.play(i)

    # --- UI refresh -------------------------------------------------------------

    def _refresh(self, _timer):
        _pb.poll()
        if self.browser is not None:
            self._fill_titles()
            self._scroll_rows()
            return  # covers the main screen

        playing, paused, elapsed, total = _pb.state()
        artist = album = folder = ""
        if 0 <= _pb.index < len(_pb.playlist):
            path = _pb.playlist[_pb.index]
            name = path[path.rfind("/") + 1:]
            folder = _parent(path)[len(SD_MOUNT):] or "/"
            folder = "%s  (%d of %d)" % (folder, _pb.index + 1, len(_pb.playlist))
            tags = _pb.tags
            if _pb.message:
                song, artist = _pb.message, name
            else:
                # No title tag: show the file name instead.
                song = tags.get("title") or (name[:-4] if name.lower().endswith(".mp3") else name)
                artist = tags.get("artist", "")
                album = tags.get("album", "")
        elif _pb.message:
            song = _pb.message
        else:
            song = "Tap the folder button to pick a song" if _sd_present() \
                else "Insert an SD card and reset"
        if playing:
            when = _fmt(elapsed) + (" / " + _fmt(total) if total else "")
            fill = min(BAR_W, elapsed * BAR_W // total) if total else 0
        else:
            when, fill = "", 0
        show_play = paused or not playing
        ui = (song, folder, when, fill, show_play, _pb.volume, artist, album)
        last = self.last_ui
        if ui == last:
            self.song_line.step()
            self.album_line.step()
            return
        self.last_ui = ui
        if last is None or last[0] != song:
            self.song_line.set_text(_ascii(song))  # (no LVGL symbols in song: _ascii drops them)
        else:
            self.song_line.step()
        if last is None or last[6] != artist:
            self.artist_label.set_text(_ascii(artist))
        if last is None or last[7] != album:
            self.album_line.set_text(_ascii(album))
        else:
            self.album_line.step()
        if last is None or last[1] != folder:
            self.folder_label.set_text(_ascii(folder))
        if last is None or last[2] != when:
            self.time_label.set_text(when)
        if last is None or last[3] != fill:
            self.bar_fill.set_width(fill)
        if last is None or last[4] != show_play:
            self.play_label.set_text(lv.SYMBOL.PLAY if show_play else lv.SYMBOL.PAUSE)
        if last is None or last[5] != _pb.volume:
            self.volume_label.set_text("Vol %d" % _pb.volume)
            self.volume_label.align(lv.ALIGN.CENTER, 0, -10)
