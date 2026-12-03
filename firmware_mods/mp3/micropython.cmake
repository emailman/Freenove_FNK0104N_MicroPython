# mp3 user C module: libhelix-mp3 + a MicroPython wrapper (modmp3.c).
# HELIX_DIR is the libhelix-mp3 checkout, copied next to this file (see firmware_mods/README.md).

add_library(usermod_mp3 INTERFACE)

set(HELIX_DIR ${CMAKE_CURRENT_LIST_DIR}/libhelix-mp3)

target_sources(usermod_mp3 INTERFACE
    ${CMAKE_CURRENT_LIST_DIR}/modmp3.c
    ${CMAKE_CURRENT_LIST_DIR}/mp3_buffers.c   # wraps real/buffers.c
    ${HELIX_DIR}/mp3dec.c
    ${HELIX_DIR}/mp3tabs.c
    ${HELIX_DIR}/real/bitstream.c
    ${HELIX_DIR}/real/dct32.c
    ${HELIX_DIR}/real/dequant.c
    ${HELIX_DIR}/real/dqchan.c
    ${HELIX_DIR}/real/huffman.c
    ${HELIX_DIR}/real/hufftabs.c
    ${HELIX_DIR}/real/imdct.c
    ${HELIX_DIR}/real/polyphase.c
    ${HELIX_DIR}/real/scalfact.c
    ${HELIX_DIR}/real/stproc.c
    ${HELIX_DIR}/real/subband.c
    ${HELIX_DIR}/real/trigtabs.c
)

target_include_directories(usermod_mp3 INTERFACE
    ${HELIX_DIR}
    ${HELIX_DIR}/pub
    ${HELIX_DIR}/real
)

# Helix is old C with a few harmless warnings; MicroPython builds with -Werror.
target_compile_options(usermod_mp3 INTERFACE
    -Wno-unused-but-set-variable
    -Wno-unused-variable
)

target_link_libraries(usermod INTERFACE usermod_mp3)
