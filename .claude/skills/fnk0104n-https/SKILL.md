---
name: fnk0104n-https
description: FNK0104N HTTPS and web-API gotchas - MicroPython requests sends HTTP/1.0 (copy flight_tracker.py's http_get), TLS requests take seconds so run them on a _thread, and which ADS-B APIs need keys. Load before writing code that calls a web API.
---

# HTTPS on the board (`flight_tracker.py`)

- **MicroPython's `requests` sends HTTP/1.0, and some servers refuse it.** adsb.lol answers
  every HTTP/1.0 request with `426 Upgrade Required` (confirmed with curl's `--http1.0` too).
  `flight_tracker.py` has its own small `http_get()` instead: a socket wrapped with
  `ssl.wrap_socket(..., server_hostname=host)`, an HTTP/1.1 request with `Connection: close`,
  and a body read by `content-length` (with chunked decoding as a fallback). Copy it for any
  other API that rejects `requests`.
- **One HTTPS request takes 2.5-11 s here**, mostly the TLS handshake and network waits. Doing
  it in an LVGL timer freezes touch and drawing for that long. `flight_tracker.py` runs it on a
  `_thread` instead (`_thread.stack_size(32 * 1024)` first, since TLS needs more than the
  default stack). The thread does only network and JSON work, and hands a result tuple to the
  LVGL timer, which does all the drawing, since LVGL isn't thread-safe. UI stalls fell to
  ~0.4 s (~1 s when parsing a ~200 KB response).
- **airplanes.live** (the same `/v2/point` API as adsb.lol) now refuses unregistered clients
  and asks for an email to its operators. adsb.lol needs no key.
