---
name: fnk0104n-https
description: FNK0104N HTTPS and web-API gotchas - MicroPython requests sends HTTP/1.0 (copy flight_tracker.py's http_get), TLS requests take seconds so run them on a _thread, which ADS-B APIs need keys and adsb.lol's rate limits, and doing the same in an MPOS app (Flights, edu.ericm.flights). Load before writing code that calls a web API.
---

# HTTPS on the board (`flight_tracker.py`, MPOS Flights app)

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
- **adsb.lol rate limits:** none published. Its README (checked 2026-12-11) says the limits
  are "dynamic", depending on server load, and that a key will be required later, earned by
  feeding ADS-B data. Polling every 10 s (with at least 1.5 s between any two requests) has
  never been refused. The Flights app shows "Rate limited" on a 429 and waits 60 s.
- **Time the next poll from when the result arrived**, not from when the fetch started:
  the LVGL timer sets `_last_fetch` (`self.last_fetch` in the MPOS app) when it picks up a
  result. Otherwise a slow fetch (8-11 s) means the next one starts almost at once. Both apps'
  status line counts down to that poll ("next update in Ns", 2026-12-12) from the same
  timestamp: `POLL_S * 1000 - ticks_diff(now, _last_fetch)` (or `self.poll_ms`), rounded up
  with `(left + 999) // 1000` and clamped at 0. Because it uses the scheduler's own timestamp,
  it reaches 0 just as "Updating..." appears. Keep the two on the same timestamp if either
  changes.

## In an MPOS app (`mpos_apps/edu.ericm.flights/flights.py`, 2026-12-11)

- **Same approach as `flight_tracker.py`:** a copy of `http_get()` on a `_thread`, not MPOS's
  `DownloadManager`. `DownloadManager` (used by the Weather apps) is built on micropython-lib
  `aiohttp`, and whether that sends HTTP/1.1 to adsb.lol wasn't tested. The copy was already
  proven against adsb.lol.
- **WiFi belongs to MPOS.** Don't use `local_time.connect_wifi()` / `wifi_secrets.py`; check
  `network.WLAN(network.STA_IF).isconnected()` in the thread and show "No WiFi" instead.
- **Keep the thread hand-off state at module level** (`_busy`, `_result`), not on the
  Activity. MPOS imports an app's module once and keeps it in `sys.modules` between launches
  (`AppManager._del_shadowed_modules` only drops same-named modules from *other* apps), so a
  thread still running after the app closes writes somewhere harmless, and a reopened app sees
  `_busy` and doesn't start a second TLS connection. Bump a generation counter in `onPause` so
  that late result is dropped, and clear stale results in `onCreate`.
- Poll from an `lv.timer` created in `onResume` and deleted in `onPause`, so nothing is
  fetched while the app is in the background.
- Measured with the app running: internal DMA RAM ~146 KB free, lowest ~86 KB during fetches.
