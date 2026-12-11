"""Mono-speaker playback for MPOS's file streams: stereo is averaged to (L+R)/2.

The FNK0104N's ES8311 has one DAC channel and plays only the left I2S slot, so MPOS's own
MP3Stream/WAVStream lose everything panned right (confirmed by ear on 2026-12-10 with a
left-tone/right-tone test file). MPOS has no downmix option, so this wraps a stream class:

  - _open_or_reuse_i2s() opens (or reuses) the output as MONO I2S whatever the file is.
  - For a stereo file, the stream's I2S object is replaced by _MonoWriter, whose write()
    averages each L/R pair into one sample (viper) and writes that. It reports the stereo byte
    count back, so the stream's own loop, progress and seek arithmetic are unchanged.
  - _teardown_i2s() puts the real I2S object back first, so MPOS's warm-output reuse (which
    compares against the I2S object it stored) still works.

Mono also halves the data per second, so the stream's I2S ibuf holds twice as long (~0.37 s
for MP3's 32 KiB at 44.1 kHz), which helps ride over MPOS's background HTTPS stalls.

Volume is done here too, not by MPOS. MPOS's software volume is a right shift, so it has only
6 dB steps (every setting from 50 to 99 is the same -6 dB), and it can only make a quiet file
quieter. Here the base stream runs at volume 100 (no shift) and _MonoWriter multiplies by a
fixed-point gain: 0.4 dB per volume step, times an optional per-track gain (the app levels
quiet albums with it), clipped to int16. A mono file gets a _MonoWriter too, for the gain.

Everything else is MPOS's own code: the board's codec/amp on_open/on_close hooks (the codec
stays at 0 dB), warm output, pause, seek and progress.
"""
import micropython


GAIN_ONE = 4096  # gains are fixed point, 12 fraction bits
_DB_PER_STEP = 0.4  # volume 100 = 0 dB, 50 = -20 dB, 5 = -38 dB, 0 = silent


def gain_q12(volume, track_gain=1.0):
    """Fixed-point gain for volume 0-100 times a per-track gain (linear)."""
    if volume <= 0:
        return 0
    db = (min(volume, 100) - 100) * _DB_PER_STEP
    return int(GAIN_ONE * track_gain * 10 ** (db / 20) + 0.5)


@micropython.viper
def _mix(src: ptr16, dst: ptr16, frames: int, stereo: int, gain: int):
    """dst[i] = (L+R)/2 (or the mono sample) times gain/4096, clipped to int16."""
    i = 0
    j = 0
    while i < frames:
        a = src[j]
        if a & 0x8000:
            a -= 0x10000
        if stereo:
            b = src[j + 1]
            if b & 0x8000:
                b -= 0x10000
            a = (a + b) >> 1
            j += 2
        else:
            j += 1
        a = (a * gain) >> 12
        if a > 32767:
            a = 32767
        elif a < -32768:
            a = -32768
        dst[i] = a
        i += 1


class _MonoWriter:
    """Stands in for the stream's machine.I2S: writes mono, with the app's gain applied."""

    def __init__(self, i2s, channels, gain, size=8192):
        self.i2s = i2s
        self.stereo = 1 if channels == 2 else 0
        self.gain = gain  # Q12; set_volume() changes it while playing
        self.buf = bytearray(size)

    def write(self, data):
        frame_bytes = 4 if self.stereo else 2
        n = len(data) - len(data) % frame_bytes
        done = 0
        mv = memoryview(data)
        out = memoryview(self.buf)
        step = len(self.buf) // 2 * frame_bytes
        while done < n:
            chunk = min(step, n - done)
            frames = chunk // frame_bytes
            _mix(mv[done:done + chunk], self.buf, frames, self.stereo, self.gain)
            # Blocking write: it returns once the whole mono chunk is queued.
            self.i2s.write(out[:frames * 2])
            done += chunk
        return len(data)

    def shift(self, buf, bits, shift):  # WAVStream's software volume
        return self.i2s.shift(buf=buf, bits=bits, shift=shift)

    def deinit(self):
        self.i2s.deinit()


def mono_stream_class(base):
    """A subclass of an MPOS file stream class (MP3Stream or WAVStream) that downmixes."""

    class MonoStream(base):
        # The base class always runs at volume 100 (no bit shift): the volume and the track
        # gain are applied by _MonoWriter instead.
        user_volume = 100
        track_gain = 1.0
        _writer = None

        def set_volume(self, vol):
            self.user_volume = vol
            writer = self._writer
            if writer is not None:
                writer.gain = gain_q12(vol, self.track_gain)

        def _open_or_reuse_i2s(self, playback_rate, channels, ibuf, keep_warm):
            super()._open_or_reuse_i2s(playback_rate, 1, ibuf, keep_warm)
            self._real_i2s = self._i2s
            if self._i2s is not None:
                self._writer = _MonoWriter(self._i2s, channels,
                                           gain_q12(self.user_volume, self.track_gain))
                self._i2s = self._writer

        def _teardown_i2s(self):
            real = getattr(self, "_real_i2s", None)
            if real is not None:
                self._i2s = real
                self._real_i2s = None
            self._writer = None
            super()._teardown_i2s()

    return MonoStream


def make_stream(file_path, on_complete=None, volume=None, track_gain=1.0):
    """A mono-downmixing stream for file_path (.mp3 or .wav) on the default output, built
    with the same arguments AudioManager's Player uses. Call play() on a thread.
    track_gain (linear) is applied on top of the volume, e.g. to level a quiet album."""
    from mpos import AudioManager
    output = AudioManager.get_default_output()
    if file_path.lower().endswith(".mp3"):
        from mpos.audio.stream_mp3 import MP3Stream as base
    else:
        from mpos.audio.stream_wav import WAVStream as base
    cls = mono_stream_class(base)
    stream = cls(
        file_path=file_path,
        stream_type=None,
        volume=100,  # no bit shift in the base class; _MonoWriter applies the volume
        i2s_pins=output.i2s_pins,
        on_complete=on_complete,
        requested_sample_rate=None,
        on_open=getattr(output, "on_open", None),
        on_close=getattr(output, "on_close", None),
        warm_ms=getattr(output, "warm_ms", 0),
        repeat_count=1,
    )
    stream.user_volume = AudioManager.get_volume() if volume is None else volume
    stream.track_gain = track_gain
    return stream
