#ifndef CC_NEOPIXEL_RENDER_H
#define CC_NEOPIXEL_RENDER_H
#include "protocol.h"

struct cc_rgbw { uint8_t r, g, b, w; };
unsigned cc_parse_order(const char *order, uint8_t map[4]);
void cc_encode_pixel(uint8_t *output, struct cc_rgbw pixel,
                     const uint8_t map[4], unsigned channels);
struct cc_rgbw cc_render(enum cc_state state, uint32_t ms, unsigned index,
                        unsigned count, unsigned brightness, bool rgbw);
#endif
