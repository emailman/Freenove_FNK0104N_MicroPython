// mp3: on-device MP3 decoding for this project's lvgl_micropython firmware.
//
// A thin MicroPython wrapper around the Helix fixed-point MP3 decoder
// (github.com/chmorgan/libhelix-mp3, RPSL/RCSL licensed, not vendored in this repo).
// See firmware_mods/README.md for how this gets into the firmware build.
//
// Python API:
//   mp3.find_sync(buf) -> offset of the first frame sync word in buf, or -1
//   d = mp3.Decoder()
//   d.decode(buf, out) -> (consumed, samples)
//       Decodes ONE frame from the start of buf (any readable buffer, e.g. a memoryview
//       slice) into out (a writable buffer of at least MAX_FRAME_BYTES bytes) as
//       interleaved signed 16-bit PCM. consumed = bytes of buf used; samples = int16
//       values written (all channels). consumed == 0 means buf holds less than one full
//       frame: read more data. A frame that fails to decode raises OSError(err); skip
//       a byte and call find_sync() again to resync.
//   d.info() -> (samplerate, channels, bitrate, layer) of the last decoded frame
//   mp3.MAX_FRAME_BYTES  (2304 samples * 2 bytes = 4608: largest decoded frame)
//   mp3.MAINBUF_SIZE     (1940: the largest compressed frame)

#include <string.h>
#include "py/runtime.h"
#include "py/obj.h"
#include "mp3dec.h"

typedef struct _mp3_decoder_obj_t {
    mp_obj_base_t base;
    HMP3Decoder dec;
} mp3_decoder_obj_t;

#define MAX_FRAME_SAMPLES (MAX_NCHAN * MAX_NGRAN * MAX_NSAMP)

static mp_obj_t mp3_decoder_make_new(const mp_obj_type_t *type, size_t n_args, size_t n_kw, const mp_obj_t *args) {
    mp_arg_check_num(n_args, n_kw, 0, 0, false);
    mp3_decoder_obj_t *self = mp_obj_malloc(mp3_decoder_obj_t, type);
    // The decoder's buffers come from the MicroPython heap (see mp3_buffers.c), which
    // lives in PSRAM on this board, so they don't touch the scarce internal DMA pool.
    // This object points at them, so the GC keeps them alive and frees them with it.
    self->dec = MP3InitDecoder();
    if (self->dec == NULL) {
        mp_raise_type(&mp_type_MemoryError);
    }
    return MP_OBJ_FROM_PTR(self);
}

static mp_obj_t mp3_decoder_decode(mp_obj_t self_in, mp_obj_t in_obj, mp_obj_t out_obj) {
    mp3_decoder_obj_t *self = MP_OBJ_TO_PTR(self_in);
    mp_buffer_info_t in, out;
    mp_get_buffer_raise(in_obj, &in, MP_BUFFER_READ);
    mp_get_buffer_raise(out_obj, &out, MP_BUFFER_WRITE);
    if (out.len < MAX_FRAME_SAMPLES * sizeof(short)) {
        mp_raise_ValueError(MP_ERROR_TEXT("out buffer too small"));
    }

    unsigned char *ptr = in.buf;
    int left = in.len;
    int err = MP3Decode(self->dec, &ptr, &left, (short *)out.buf, 0);
    int consumed = in.len - left;
    int samples = 0;

    if (err == ERR_MP3_INDATA_UNDERFLOW) {
        consumed = 0;  // need more input
    } else if (err == ERR_MP3_MAINDATA_UNDERFLOW) {
        // Normal for the first frame(s) after a seek: the bit reservoir is still filling.
        // The frame was consumed, it just produced no audio.
    } else if (err != ERR_MP3_NONE) {
        mp_raise_OSError(err);
    } else {
        MP3FrameInfo fi;
        MP3GetLastFrameInfo(self->dec, &fi);
        samples = fi.outputSamps;
    }

    mp_obj_t tuple[2] = { mp_obj_new_int(consumed), mp_obj_new_int(samples) };
    return mp_obj_new_tuple(2, tuple);
}
static MP_DEFINE_CONST_FUN_OBJ_3(mp3_decoder_decode_obj, mp3_decoder_decode);

static mp_obj_t mp3_decoder_info(mp_obj_t self_in) {
    mp3_decoder_obj_t *self = MP_OBJ_TO_PTR(self_in);
    MP3FrameInfo fi;
    MP3GetLastFrameInfo(self->dec, &fi);
    mp_obj_t tuple[4] = {
        mp_obj_new_int(fi.samprate),
        mp_obj_new_int(fi.nChans),
        mp_obj_new_int(fi.bitrate),
        mp_obj_new_int(fi.layer),
    };
    return mp_obj_new_tuple(4, tuple);
}
static MP_DEFINE_CONST_FUN_OBJ_1(mp3_decoder_info_obj, mp3_decoder_info);

static const mp_rom_map_elem_t mp3_decoder_locals_dict_table[] = {
    { MP_ROM_QSTR(MP_QSTR_decode), MP_ROM_PTR(&mp3_decoder_decode_obj) },
    { MP_ROM_QSTR(MP_QSTR_info), MP_ROM_PTR(&mp3_decoder_info_obj) },
};
static MP_DEFINE_CONST_DICT(mp3_decoder_locals_dict, mp3_decoder_locals_dict_table);

static MP_DEFINE_CONST_OBJ_TYPE(
    mp3_decoder_type,
    MP_QSTR_Decoder,
    MP_TYPE_FLAG_NONE,
    make_new, mp3_decoder_make_new,
    locals_dict, &mp3_decoder_locals_dict
    );

static mp_obj_t mp3_find_sync(mp_obj_t buf_obj) {
    mp_buffer_info_t buf;
    mp_get_buffer_raise(buf_obj, &buf, MP_BUFFER_READ);
    return mp_obj_new_int(MP3FindSyncWord((unsigned char *)buf.buf, buf.len));
}
static MP_DEFINE_CONST_FUN_OBJ_1(mp3_find_sync_obj, mp3_find_sync);

static const mp_rom_map_elem_t mp3_module_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_mp3) },
    { MP_ROM_QSTR(MP_QSTR_Decoder), MP_ROM_PTR(&mp3_decoder_type) },
    { MP_ROM_QSTR(MP_QSTR_find_sync), MP_ROM_PTR(&mp3_find_sync_obj) },
    { MP_ROM_QSTR(MP_QSTR_MAX_FRAME_BYTES), MP_ROM_INT(MAX_FRAME_SAMPLES * 2) },
    { MP_ROM_QSTR(MP_QSTR_MAINBUF_SIZE), MP_ROM_INT(MAINBUF_SIZE) },
};
static MP_DEFINE_CONST_DICT(mp3_module_globals, mp3_module_globals_table);

const mp_obj_module_t mp3_user_cmodule = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&mp3_module_globals,
};

MP_REGISTER_MODULE(MP_QSTR_mp3, mp3_user_cmodule);
