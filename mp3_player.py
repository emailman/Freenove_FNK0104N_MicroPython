"""
Plays demo1.mp3 from the FNK0104N's microSD card over the onboard ES8311 codec + speaker,
decoding the MP3 on the board.

Needs firmware/lvgl_micropy_mp3_2026-12-02.bin (it has the `mp3` module; see
firmware_mods/README.md), and these files on the board: mp3player.py, es8311.py. Copy
demo1.mp3 to the SD card's root on the PC. Only 44.1 kHz MP3s play (es8311.py's clock table
is for that rate only); demo1.mp3 is 44.1 kHz mono, 256 kbps.

Playback is non-blocking: it keeps going from I2S callbacks after this script returns. From
the REPL: _player.pause() / .resume() / .stop(), _codec.set_volume(0-100), or
play("other.mp3") once the current file has finished or been stopped.

Same wiring and startup order as music_player.py (see its docstring for the details): the
SD card is mounted in 4-bit SDMMC mode, I2S is started BEFORE the codec is powered on (the
codec takes its clock from BCLK), and the speaker amp enable on GPIO 1 is active-LOW.
"""

import os
import time

import machine

from es8311 import ES8311
from mp3player import Mp3Player

SD_CLK = 5
SD_CMD = 4
SD_DATA = (6, 7, 2, 3)  # D0, D1, D2, D3
SD_MOUNT = "/sd"

I2S_ID = 0
I2S_BCK = 18
I2S_WS = 21
I2S_SD = 15
I2S_IBUF = 20000

CODEC_I2C_SCL = 39
CODEC_I2C_SDA = 38
AMP_ENABLE_PIN = 1

DEFAULT_MP3 = "demo1.mp3"
DEFAULT_VOLUME = 70  # 0-100

_player = None
_codec = None


def _mount_sd():
    if SD_MOUNT.strip("/") in os.listdir("/"):
        return  # already mounted
    sd = machine.SDCard(slot=1, width=4, clk=SD_CLK, cmd=SD_CMD, data_pins=SD_DATA)
    os.mount(sd, SD_MOUNT)


def play(path=DEFAULT_MP3, volume=DEFAULT_VOLUME, loop=False):
    """Starts playing an MP3 from the SD card. Returns the (Mp3Player, ES8311) pair."""
    global _player, _codec
    _mount_sd()
    machine.Pin(AMP_ENABLE_PIN, machine.Pin.OUT).value(0)  # amp on (active-LOW)

    if _player is None:
        _player = Mp3Player(id=I2S_ID, sck_pin=I2S_BCK, ws_pin=I2S_WS, sd_pin=I2S_SD,
                            ibuf=I2S_IBUF, root=SD_MOUNT, downmix=True)
    _player.play(path, loop=loop)  # starts I2S, and so BCLK
    time.sleep_ms(50)  # let BCLK settle before the codec locks onto it

    if _codec is None:
        _codec = ES8311(machine.I2C(0, scl=CODEC_I2C_SCL, sda=CODEC_I2C_SDA, freq=100_000))
        _codec.power_on()
    _codec.set_volume(volume)
    return _player, _codec


play()
print("Playing %s: %d Hz, %d ch, %d kbps" % (DEFAULT_MP3, _player.sample_rate,
                                            _player.channels, _player.bitrate // 1000))
