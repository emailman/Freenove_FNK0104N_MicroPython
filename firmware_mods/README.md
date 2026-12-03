# Firmware modules

C modules this project adds to its `lvgl_micropython` firmware build. They are kept here
because the WSL build clone isn't part of this repo.

## `mp3/`: on-device MP3 decoding

A MicroPython wrapper (`modmp3.c`) around the Helix fixed-point MP3 decoder. `mp3player.py`
uses it. The API is described at the top of `modmp3.c`.

Helix itself is not committed here (RealNetworks RPSL/RCSL license). It comes from
<https://github.com/chmorgan/libhelix-mp3>, commit `f4430799` (the version Espressif's
`esp-libhelix-mp3` component uses).

### Adding it to the build

In WSL:

```
cd ~/projects
git clone https://github.com/chmorgan/libhelix-mp3
git -C libhelix-mp3 checkout f4430799e70a4fff44513e71bd4459411802b819

L=~/projects/lvgl_micropython
mkdir -p $L/ext_mod/mp3
cp "/mnt/c/Users/ericm/PycharmProjects/Freenove FNK0104N Programs/firmware_mods/mp3/"* $L/ext_mod/mp3/
rsync -a --exclude .git libhelix-mp3/ $L/ext_mod/mp3/libhelix-mp3/
printf '\ninclude(${CMAKE_CURRENT_LIST_DIR}/mp3/micropython.cmake)\n' >> $L/ext_mod/micropython.cmake
```

Then build with the usual command from the main README. The last step edits a tracked file
in the clone (`ext_mod/micropython.cmake`), so redo it after a `git pull` that resets it.

The decoder's ~30 KB of state is allocated on the MicroPython heap (PSRAM), not with plain
`malloc()`, so it can't take internal RAM the display's DMA setup needs. See `mp3_buffers.c`.
