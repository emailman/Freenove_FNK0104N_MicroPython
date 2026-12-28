"""The ball's tone for Gravity Funnel: a sine wave on the onboard speaker.

    tone = Tone()
    tone.open()          # when the app comes on the screen
    tone.play(0.0)       # 0 = lowest pitch, 1 = highest; call it again to change the pitch
    tone.silence()       # quiet right away
    tone.close()         # when the app leaves the screen

MPOS's AudioManager plays files, so this drives I2S itself, like the dB Meter app does. A
thread makes the sound a CHUNK at a time and keeps only LEAD_MS of it waiting in the I2S
buffer: enough to ride over a screen redraw, but short enough that the pitch keeps up with the
ball. An I2S call that has to wait holds MicroPython's lock and freezes the screen, so the
thread sleeps until there's room instead.

silence() switches the speaker amp off, because the sound already in the buffer can't be
taken back. The rest of the buffer plays into a silent amp.

The codec, the amp and the pins come from the board file MPOS already loaded. On another
board, or if the sound can't start, every call does nothing and the app runs without sound.
"""

import math
import sys
import time
from array import array

import micropython

BOARD_MODULE = "mpos.board.freenove_fnk0104n"

LOW_HZ = 220   # at the edge of the funnel
HIGH_HZ = 880  # at the hole, two octaves up
# The speaker is much louder at high pitches, so the wave gets smaller as the pitch goes up
LOW_AMPLITUDE = 15000
HIGH_AMPLITUDE = 500

RATE = 44100    # the codec is set up for this rate
CHUNK = 512     # samples made at a time (11.6 ms)
CHUNK_US = CHUNK * 1_000_000 // RATE
LEAD_MS = 170   # how much sound to keep waiting (the longest stall seen was 136 ms)
IBUF = 20000    # room for 227 ms, so a write never has to wait

SINE = array("h", (int(32767 * math.sin(2 * math.pi * i / 1024)) for i in range(1024)))


@micropython.viper
def _synth(buf, n: int, osc, table):
    """Write n sine samples. osc is phase, phase step, step change per sample,
    amplitude * 256, and amplitude change per sample."""
    out = ptr16(buf)
    o = ptr32(osc)
    t = ptr16(table)
    phase = o[0]
    step = o[1]
    dstep = o[2]
    amp = o[3]
    damp = o[4]
    i = 0
    while i < n:
        v = t[(phase >> 22) & 0x3FF]
        if v > 32767:  # ptr16 reads are unsigned
            v -= 65536
        out[i] = (v * (amp >> 8)) >> 15
        phase += step
        step += dstep
        amp += damp
        i += 1
    o[0] = phase
    o[1] = step
    o[3] = amp


class Tone:

    def __init__(self):
        self.board = None       # the board module, while the sound is open
        self.running = False    # tells the thread to keep going
        self.alive = False      # the thread hasn't finished yet
        self.playing = False
        self.pitch = 0.0
        self.volume = 0.0
        self.gaps = 0           # times the sound ran out (for testing)

    def open(self):
        """Start I2S (silent) and the thread."""
        if self.running:
            return
        board = sys.modules.get(BOARD_MODULE)
        if board is None or getattr(board, "_codec", None) is None:
            return
        i2s = None
        try:
            import _thread
            from machine import I2S, Pin
            from mpos import AudioManager, TaskManager
            from mpos.audio.stream_wav import WAVStream
            self._wait_for_thread()
            # MPOS may still have I2S open from the last sound it played
            AudioManager.stop()
            WAVStream.release_warm()
            i2s = I2S(0, sck=Pin(board.I2S_BCK, Pin.OUT), ws=Pin(board.I2S_WS, Pin.OUT),
                      sd=Pin(board.I2S_DOUT, Pin.OUT), mode=I2S.TX, bits=16,
                      format=I2S.MONO, rate=RATE, ibuf=IBUF)
            # The codec runs on the I2S clock, so get that going first
            i2s.write(bytearray(1024))
            time.sleep_ms(10)
            board._codec.power_on()
            board._codec.set_volume(board.CODEC_VOLUME)
            # The volume from MPOS's settings, 0 to 1
            self.volume = AudioManager.get_volume() / 100
            self.board = board
            self.playing = False
            self.running = self.alive = True
            _thread.stack_size(TaskManager.good_stack_size())
            _thread.start_new_thread(self._run, (i2s,))
        except Exception as e:
            print("Gravity Funnel: no sound:", e)
            self.running = self.alive = False
            self.board = None
            if i2s is not None:
                i2s.deinit()

    def play(self, pitch):
        """Start the tone, or change its pitch: 0 is the lowest and 1 is the highest."""
        self.pitch = min(max(pitch, 0.0), 1.0)
        if self.running and not self.playing:
            self.playing = True
            self.board._amp.value(0)  # 0 is on

    def silence(self):
        """Stop the tone now."""
        self.playing = False
        if self.board is not None:
            self.board._amp.value(1)

    def close(self):
        """Stop the tone and give I2S back, so other apps can use it."""
        self.silence()
        self.running = False
        self._wait_for_thread()
        if self.board is not None:
            self.board._codec.set_volume(0)
            self.board = None

    def _wait_for_thread(self):
        start = time.ticks_ms()
        while self.alive and time.ticks_diff(time.ticks_ms(), start) < 500:
            time.sleep_ms(5)

    def _run(self, i2s):
        """The thread: keep LEAD_MS of sound waiting while the tone is playing."""
        buf = bytearray(CHUNK * 2)
        osc = array("i", (0, 0, 0, 0, 0))
        was_playing = False
        end = 0  # when the sound in the buffer runs out
        try:
            while self.running:
                if not self.playing:
                    was_playing = False
                    time.sleep_ms(10)
                    continue
                now = time.ticks_us()
                if not was_playing:
                    # Start from silence, at the right pitch
                    was_playing = True
                    osc[0] = osc[3] = 0
                    osc[1] = self._phase_step()
                    end = now
                elif time.ticks_diff(end, now) < 0:
                    self.gaps += 1
                    end = now
                while time.ticks_diff(end, now) < LEAD_MS * 1000:
                    # Slide to the new pitch and loudness, since a jump would click
                    osc[2] = (self._phase_step() - osc[1]) // CHUNK
                    amplitude = (LOW_AMPLITUDE * self.volume
                                 * (HIGH_AMPLITUDE / LOW_AMPLITUDE) ** self.pitch)
                    osc[4] = (int(amplitude * 256) - osc[3]) // CHUNK
                    _synth(buf, CHUNK, osc, SINE)
                    i2s.write(buf)
                    end = time.ticks_add(end, CHUNK_US)
                time.sleep_ms(5)
        except Exception as e:
            print("Gravity Funnel: sound stopped:", e)
        finally:
            self.running = False
            i2s.deinit()
            self.alive = False

    def _phase_step(self):
        """How far the wave moves per sample. 2 ** 32 is one whole wave."""
        # Equal steps in pitch sound even when each one multiplies the frequency
        hz = LOW_HZ * (HIGH_HZ / LOW_HZ) ** self.pitch
        return int(hz * 4294967296 / RATE)
