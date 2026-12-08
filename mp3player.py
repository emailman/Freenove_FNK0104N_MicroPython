# Plays an MP3 file over I2S, decoding it on the board with the firmware's `mp3` module
# (Helix, see firmware_mods/README.md). Same interface as wavplayer.py's WavPlayer, and
# non-blocking the same way: each I2S IRQ callback decodes FRAMES_PER_WRITE MP3 frames
# (1152 samples, 26.1 ms each at 44.1 kHz) and queues them, so playback continues after
# play() returns.
#
# Why more than one frame per callback: a 320 kbps stereo frame takes ~16.5 ms to decode,
# but while the main program is in time.sleep() the scheduled callback only runs on the next
# 10 ms FreeRTOS tick. With one frame per callback that came to exactly 30 ms per 26.1 ms
# frame (measured), so playback fell further behind every second.
#
# Needs firmware built with firmware_mods/mp3. On the older image, `import mp3` fails.
#
# Example (see music_player.py for the codec/amp setup around it):
#    mp = Mp3Player(id=0, sck_pin=18, ws_pin=21, sd_pin=15, ibuf=20000, root="/sd")
#    mp.play("demo2.mp3")
#
# es8311.py's clock table is for 44100 Hz only, so other sample rates are refused.
#
# downmix=True is for the onboard speaker: the ES8311 has one DAC channel and plays only the
# left I2S slot, so a stereo file would lose anything panned right. With downmix, each
# stereo sample pair is replaced by its average (L+R)/2 in both slots. Leave it off for a
# stereo DAC (the PCM5102A "aux" output).

import micropython
import mp3
from machine import I2S


@micropython.viper
def _downmix(buf: ptr16, start: int, count: int):
    """Replaces each L/R pair in buf[start:start+count] (int16 values) with (L+R)/2."""
    i = start
    end = start + count
    while i < end:
        a = buf[i]
        b = buf[i + 1]
        if a & 0x8000:
            a -= 0x10000
        if b & 0x8000:
            b -= 0x10000
        m = ((a + b) >> 1) & 0xFFFF
        buf[i] = m
        buf[i + 1] = m
        i += 2

_INBUF = 8192  # compressed input; must stay well above 2 * mp3.MAINBUF_SIZE
FRAMES_PER_WRITE = 2


class Mp3Player:
    PLAY = 0
    PAUSE = 1
    RESUME = 2
    FLUSH = 3
    STOP = 4

    def __init__(self, id, sck_pin, ws_pin, sd_pin, ibuf, root="/",
                 frames_per_write=FRAMES_PER_WRITE, downmix=False):
        self.id = id
        self.downmix = downmix
        self.sck_pin = sck_pin
        self.ws_pin = ws_pin
        self.sd_pin = sd_pin
        self.ibuf = ibuf
        self.root = root.rstrip("/") + "/"
        self.state = Mp3Player.STOP
        self.loop = False
        self.f = None
        self.audio_out = None
        self.sample_rate = None
        self.channels = None
        self.bitrate = None
        self.vbr_frames = 0  # frame count from a Xing/Info/VBRI header, 0 if none
        self.frames = 0
        self.errors = 0  # frames that failed to decode and were skipped
        self.nflush = 0
        self.silence = bytearray(1000)
        self.dec = mp3.Decoder()
        self.inbuf = bytearray(_INBUF)
        self.in_mv = memoryview(self.inbuf)
        self.pos = 0
        self.end = 0
        self.eof = False
        self.audio_start = 0
        self.frames_per_write = frames_per_write
        self.pcm = bytearray(mp3.MAX_FRAME_BYTES * frames_per_write)
        self.pcm_mv = memoryview(self.pcm)

    # --- input ---------------------------------------------------------------

    def _fill(self):
        """Keeps at least one maximum-size frame buffered ahead of self.pos."""
        left = self.end - self.pos
        if left >= mp3.MAINBUF_SIZE or self.eof:
            return
        mv = self.in_mv
        # The buffer was full before (otherwise eof would be set), so pos > _INBUF -
        # MAINBUF_SIZE > left, and the move below never overlaps.
        mv[0:left] = mv[self.pos:self.end]
        self.pos = 0
        self.end = left
        want = len(mv) - left
        n = self.f.readinto(mv[left:]) or 0
        self.end += n
        if n < want:  # a FAT file only reads short at its end
            self.eof = True

    def _rewind(self):
        self.f.seek(self.audio_start)
        self.pos = self.end = 0
        self.eof = False
        self._fill()

    def _skip_id3(self):
        """Returns the offset of the audio after any ID3v2 tag at the start of the file."""
        hdr = self.f.read(10)
        if len(hdr) == 10 and hdr[:3] == b"ID3":
            size = (hdr[6] << 21) | (hdr[7] << 14) | (hdr[8] << 7) | hdr[9]
            return 10 + size + (10 if hdr[5] & 0x10 else 0)  # + footer
        return 0

    def _vbr_frames(self):
        """Returns the frame count from a Xing/Info or VBRI header in the first frame at
        self.audio_start, or 0 if there is none. A VBR file's first frame is often this
        header frame at a low bitrate (56 kbps on some), so file size / first-frame bitrate
        can overestimate the length several times over; the frame count is exact."""
        self.f.seek(self.audio_start)
        b = self.f.read(200)
        if len(b) < 160 or b[0] != 0xFF or (b[1] & 0xE0) != 0xE0:
            return 0
        mpeg1 = (b[1] >> 3) & 3 == 3
        mono = (b[3] >> 6) == 3
        side = (17 if mono else 32) if mpeg1 else (9 if mono else 17)
        x = 4 + side
        if b[x:x + 4] in (b"Xing", b"Info"):
            flags = int.from_bytes(b[x + 4:x + 8], "big")
            if flags & 1:
                return int.from_bytes(b[x + 8:x + 12], "big")
        elif b[36:40] == b"VBRI":
            return int.from_bytes(b[50:54], "big")
        return 0

    def _decode_many(self):
        """Decodes up to frames_per_write frames into self.pcm; returns the byte count."""
        n = 0
        for _ in range(self.frames_per_write):
            got = self._decode(n)
            if got == 0 and self.loop:
                self._rewind()
                got = self._decode(n)
            if got == 0:
                break
            n += got
        if self.downmix and self.channels == 2:
            _downmix(self.pcm, 0, n >> 1)
        return n

    def _decode(self, out=0):
        """Decodes the next frame into self.pcm at byte offset out. Returns the byte count,
        or 0 at the end of the file."""
        while True:
            self._fill()
            if self.end - self.pos <= 0:
                return 0
            try:
                used, samples = self.dec.decode(self.in_mv[self.pos:self.end],
                                               self.pcm_mv[out:])
            except OSError:
                # Corrupt frame: step past this sync word and look for the next one.
                self.errors += 1
                self.pos += 1
                self._fill()
                s = mp3.find_sync(self.in_mv[self.pos:self.end])
                if s < 0:
                    self.pos = self.end  # nothing usable here; drop it and read more
                else:
                    self.pos += s
                continue
            if used == 0:
                if self.eof:
                    return 0  # a truncated last frame
                # Should not happen while _fill() keeps MAINBUF_SIZE buffered, but don't spin.
                self.pos = self.end
                continue
            self.pos += used
            if samples:
                self.frames += 1
                return samples * 2

    # --- I2S -------------------------------------------------------------------

    def i2s_callback(self, arg):
        if self.state == Mp3Player.PLAY:
            n = self._decode_many()
            if n == 0:
                self.state = Mp3Player.FLUSH
                self.audio_out.write(self.silence)
            else:
                self.audio_out.write(self.pcm_mv[:n])
        elif self.state == Mp3Player.RESUME:
            self.state = Mp3Player.PLAY
            self.audio_out.write(self.silence)
        elif self.state == Mp3Player.PAUSE:
            self.audio_out.write(self.silence)
        elif self.state == Mp3Player.FLUSH:
            # Let the samples already queued in ibuf play out before stopping.
            if self.nflush > 0:
                self.nflush -= 1
                self.audio_out.write(self.silence)
            else:
                self.f.close()
                self.audio_out.deinit()
                self.state = Mp3Player.STOP

    # --- public API (matches WavPlayer) ------------------------------------------

    def play(self, mp3_file, loop=False):
        if self.state in (Mp3Player.PLAY, Mp3Player.PAUSE, Mp3Player.RESUME):
            raise ValueError("already playing")
        self.f = open(self.root + mp3_file, "rb")
        self.loop = loop
        self.frames = self.errors = 0
        self.audio_start = self._skip_id3()
        self.vbr_frames = self._vbr_frames()
        self._rewind()
        n = self._decode()  # the first frame gives the stream's format
        if n == 0:
            self.f.close()
            raise ValueError("%s: no MP3 audio found" % mp3_file)
        self.sample_rate, self.channels, self.bitrate, layer = self.dec.info()
        if self.sample_rate != 44100:
            self.f.close()
            raise ValueError("%s: %d Hz; es8311.py only supports 44100 Hz"
                             % (mp3_file, self.sample_rate))
        if self.downmix and self.channels == 2:
            _downmix(self.pcm, 0, n >> 1)

        self.audio_out = I2S(
            self.id,
            sck=self.sck_pin,
            ws=self.ws_pin,
            sd=self.sd_pin,
            mode=I2S.TX,
            bits=16,
            format=I2S.MONO if self.channels == 1 else I2S.STEREO,
            rate=self.sample_rate,
            ibuf=self.ibuf,
        )
        self.audio_out.irq(self.i2s_callback)
        self.nflush = self.ibuf // len(self.silence) + 1
        self.state = Mp3Player.PLAY
        self.audio_out.write(self.pcm_mv[:n])

    def resume(self):
        if self.state != Mp3Player.PAUSE:
            raise ValueError("can only resume when paused")
        self.state = Mp3Player.RESUME

    def pause(self):
        if self.state not in (Mp3Player.PLAY, Mp3Player.PAUSE):
            raise ValueError("can only pause while playing")
        self.state = Mp3Player.PAUSE

    def stop(self):
        if self.state != Mp3Player.STOP:
            self.state = Mp3Player.FLUSH

    def isplaying(self):
        return self.state != Mp3Player.STOP
