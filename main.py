# Runs after boot.py on every boot: start the touchscreen MP3 player.
# The player runs on LVGL timers, so the REPL stays usable after this returns.
# To boot to a plain REPL instead (e.g. to test other display scripts), delete
# or rename main.py on the board:  mpremote connect COM12 rm :main.py
import mp3_player_ui
