"""
Reads the title, performer and album from an MP3 file's ID3 tags (MicroPython or CPython).

    import id3
    tags = id3.read_tags("/sd/song.mp3")
    # {"title": "...", "artist": "...", "album": "...", "length_ms": 121173}

Loudness tags, for levelling quiet albums (ID3v2.3/2.4 only):
    "wmp_peak", "wmp_average"  Windows Media Player's PRIV PeakValue / AverageLevel frames
                               (int, linear 16-bit sample scale; AverageLevel matches the
                               RMS measured on the decoded audio)
    "rg_gain_db", "rg_peak"    ReplayGain TXXX replaygain_track_gain (dB) / _track_peak (0-1)

Keys are present only when the file has them. ID3v2.2, 2.3 and 2.4 tags at the start of the
file are read first; an ID3v1 tag (the last 128 bytes) fills in whatever is still missing.

Frames it doesn't need are skipped with seek(), not read: album art is often the first frame
and can be hundreds of KB (demo2.mp3's is 377 KB), so this reads only a few hundred bytes
per file. Not handled (rare in practice, and the text would just come out wrong): the
unsynchronisation scheme and compressed frames.
"""

# Frame IDs: ID3v2.3/2.4 use 4 characters, ID3v2.2 uses 3.
_FRAMES = {
    b"TIT2": "title", b"TPE1": "artist", b"TALB": "album", b"TLEN": "length_ms",
    b"TT2": "title", b"TP1": "artist", b"TAL": "album", b"TLE": "length_ms",
}
_MAX_TEXT = 1024  # longer "text" frames are skipped


def _syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _latin1(b):
    return "".join(chr(c) for c in b)


def _utf16(b, big_endian):
    out = []
    i = 0
    n = len(b) - 1
    while i < n:
        u = (b[i] << 8) | b[i + 1] if big_endian else (b[i + 1] << 8) | b[i]
        i += 2
        if 0xD800 <= u < 0xDC00 and i < n:  # surrogate pair
            lo = (b[i] << 8) | b[i + 1] if big_endian else (b[i + 1] << 8) | b[i]
            i += 2
            u = 0x10000 + ((u - 0xD800) << 10) + (lo - 0xDC00)
        if u == 0:
            break  # end of the first string (ID3v2.4 lists several, separated by nulls)
        out.append(chr(u))
    return "".join(out)


def _text(data):
    """Decodes a text frame's body: an encoding byte, then the string."""
    if not data:
        return ""
    enc, body = data[0], bytes(data[1:])
    if enc == 1:  # UTF-16 with a byte-order mark
        if body[:2] == b"\xfe\xff":
            s = _utf16(body[2:], True)
        elif body[:2] == b"\xff\xfe":
            s = _utf16(body[2:], False)
        else:
            s = _utf16(body, False)
    elif enc == 2:  # UTF-16BE, no BOM
        s = _utf16(body, True)
    else:
        body = body.split(b"\x00")[0]
        if enc == 3:
            try:
                s = body.decode("utf-8")
            except UnicodeError:
                s = _latin1(body)
        else:  # 0: ISO-8859-1
            s = _latin1(body)
    return s.strip()


def _strings(data):
    """All the null-separated strings of a text frame body (TXXX: description, value)."""
    if not data:
        return []
    enc, body = data[0], bytes(data[1:])
    if enc in (1, 2):
        be = enc == 2
        out = []
        for i in range(0, len(body) - 1, 2):
            u = (body[i] << 8) | body[i + 1] if be else (body[i + 1] << 8) | body[i]
            if u == 0xFEFF:
                continue  # byte-order mark in the order we're reading
            if u == 0xFFFE:
                be = not be  # byte-order mark in the other order
                continue
            out.append(chr(u) if u < 0xD800 or u >= 0xE000 else "?")
        return "".join(out).split("\x00")
    parts = body.split(b"\x00")
    if enc == 3:
        try:
            return [p.decode("utf-8") for p in parts]
        except UnicodeError:
            pass
    return [_latin1(p) for p in parts]


def _number(s):
    """The leading number of e.g. "-3.21 dB", or None."""
    s = s.strip()
    end = 0
    while end < len(s) and s[end] in "+-.0123456789":
        end += 1
    try:
        return float(s[:end])
    except ValueError:
        return None


def _loudness(fid, data, tags):
    """Picks the loudness tags out of a PRIV or TXXX frame body."""
    if fid == b"PRIV":
        for owner, key in ((b"PeakValue\x00", "wmp_peak"), (b"AverageLevel\x00", "wmp_average")):
            if data[:len(owner)] == owner and len(data) >= len(owner) + 4:
                v = data[len(owner):len(owner) + 4]
                tags[key] = v[0] | (v[1] << 8) | (v[2] << 16) | (v[3] << 24)
        return
    parts = _strings(data)
    if len(parts) < 2:
        return
    desc = parts[0].strip().lower()
    for name, key in (("replaygain_track_gain", "rg_gain_db"),
                      ("replaygain_track_peak", "rg_peak")):
        if desc == name:
            v = _number(parts[1])
            if v is not None:
                tags[key] = v


def _read_v2(f, tags):
    hdr = f.read(10)
    if len(hdr) < 10 or hdr[:3] != b"ID3":
        return
    version, flags = hdr[3], hdr[5]
    end = 10 + _syncsafe(hdr[6:10])
    pos = 10
    if version == 2:
        id_len, hdr_len = 3, 6
    elif version in (3, 4):
        id_len, hdr_len = 4, 10
        if flags & 0x40:  # extended header: skip it
            ext = f.read(4)
            ext_size = _syncsafe(ext) if version == 4 else int.from_bytes(ext, "big") + 4
            pos += ext_size
            f.seek(pos)
    else:
        return
    while pos + hdr_len <= end:
        fh = f.read(hdr_len)
        if len(fh) < hdr_len or fh[0] == 0:
            break  # padding
        fid = fh[:id_len]
        if version == 2:
            size = (fh[3] << 16) | (fh[4] << 8) | fh[5]
            fmt = 0
        else:
            size = _syncsafe(fh[4:8]) if version == 4 else int.from_bytes(fh[4:8], "big")
            fmt = fh[9]
        pos += hdr_len + size
        if pos > end:
            break
        if fid in (b"PRIV", b"TXXX") and size <= _MAX_TEXT and not fmt & 0x0C:
            data = f.read(size)
            if version == 4 and fmt & 0x01:
                data = data[4:]
            _loudness(fid, data, tags)
            continue
        key = _FRAMES.get(fid)
        if key is None or key in tags or size > _MAX_TEXT or (fmt & 0x0C):
            f.seek(pos)  # not wanted, or compressed/encrypted
            continue
        data = f.read(size)
        if version == 4 and fmt & 0x01:  # data length indicator
            data = data[4:]
        s = _text(data)
        if not s:
            continue
        if key == "length_ms":
            try:
                tags[key] = int(s)
            except ValueError:
                pass
        else:
            tags[key] = s


def _read_v1(f, tags):
    try:
        f.seek(-128, 2)
    except OSError:
        return
    t = f.read(128)
    if len(t) < 128 or t[:3] != b"TAG":
        return
    for key, a, b in (("title", 3, 33), ("artist", 33, 63), ("album", 63, 93)):
        if key not in tags:
            s = _latin1(t[a:b].split(b"\x00")[0]).strip()
            if s:
                tags[key] = s


def read_tags(path):
    """Returns a dict with any of title, artist, album (str), length_ms (int) and the
    loudness keys in the module docstring."""
    tags = {}
    with open(path, "rb") as f:
        try:
            _read_v2(f, tags)
        except (OSError, ValueError, IndexError):
            pass
        if not ("title" in tags and "artist" in tags and "album" in tags):
            _read_v1(f, tags)
    return tags
