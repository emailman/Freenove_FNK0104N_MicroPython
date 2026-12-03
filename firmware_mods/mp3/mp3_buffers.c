// Compiles Helix's real/buffers.c with its malloc/free pointed at the MicroPython heap.
//
// Plain malloc() on ESP-IDF prefers internal RAM for small blocks, and the decoder's state
// (~30 KB in seven blocks) would come out of the same small internal pool that the display's
// esp_lcd DMA allocation needs (see CLAUDE.md, ESP_ERR_NO_MEM). The MicroPython heap is in
// PSRAM on this board, and the GC frees these blocks once the mp3.Decoder is collected.
// micropython.cmake compiles this file instead of real/buffers.c.

#include <stdlib.h>   // before the macros, so malloc/free's own declarations aren't renamed
#include "py/gc.h"
#include "py/misc.h"

#define malloc(n) m_malloc(n)
#define free(p) m_free(p)

#include "real/buffers.c"
