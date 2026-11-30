#include "render.h"
#include <string.h>

unsigned cc_parse_order(const char *order, uint8_t map[4])
{
    static const char channels[] = "RGBW";
    size_t length = strlen(order);
    if (length != 3 && length != 4) return 0;

    unsigned seen = 0;
    for (size_t i = 0; i < length; i++) {
        const char *channel = strchr(channels, order[i]);
        if (!channel) return 0;
        unsigned index = (unsigned)(channel - channels);
        if (index >= length || (seen & (1u << index))) return 0;
        seen |= 1u << index;
        map[i] = index;
    }
    return (unsigned)length;
}

void cc_encode_pixel(uint8_t *output, struct cc_rgbw pixel,
                     const uint8_t map[4], unsigned channels)
{
    const uint8_t values[] = {pixel.r, pixel.g, pixel.b, pixel.w};
    for (unsigned i = 0; i < channels; i++) output[i] = values[map[i]];
}

static unsigned triangle(uint32_t ms, unsigned duration)
{
    unsigned offset = ms % duration;
    unsigned half = duration / 2;
    return (offset <= half ? offset : duration - offset) * 100 / half;
}

struct cc_rgbw cc_render(enum cc_state state, uint32_t ms, unsigned index,
                        unsigned count, unsigned brightness, bool rgbw)
{
    const struct cc_rgbw green = {0, 255, 0, 0}, red = {255, 0, 0, 0};
    const struct cc_rgbw blue = {0, 48, 255, 0}, amber = {255, 115, 0, 0};
    const struct cc_rgbw purple = {175, 0, 255, 0}, orange = {255, 54, 0, 0};
    const struct cc_rgbw white = rgbw ? (struct cc_rgbw){0, 0, 0, 255}
                                     : (struct cc_rgbw){255, 255, 255, 0};
    struct cc_rgbw color = {0};
    unsigned level = 100;
    if (state >= CC_RED_5 && state <= CC_BLUE_5) {
        state = (enum cc_state)(CC_RED + (state - CC_RED_5));
        if (brightness > 5) brightness = 5;
    }
    switch (state) {
    case CC_STARTUP: color = purple; level = 10 + triangle(ms, 2800) * 9 / 10; break;
    case CC_READY: color = green; level = 30; break;
    case CC_PREPARING: color = blue; level = 15 + triangle(ms, 1600) * 85 / 100; break;
    case CC_RUNNING:
        color = blue;
        level = count > 1 ? ((ms / 120) % count == index ? 100 : 18)
                          : 20 + triangle(ms, 1000) * 80 / 100;
        break;
    case CC_PASS: color = green; break;
    case CC_FAIL: color = red; break;
    case CC_DISCONNECTED: color = amber; level = triangle(ms, 2600); break;
    case CC_ABORTED:
        color = orange;
        level = ms < 220 || (ms >= 500 && ms < 720) ? 100 : 18;
        break;
    case CC_ERROR: color = ms / 800 % 2 ? amber : red; break;
    case CC_STALE: color = amber; level = 12 + triangle(ms, 3000) / 3; break;
    case CC_RED: color = red; break;
    case CC_GREEN: color = green; break;
    case CC_BLUE: color = (struct cc_rgbw){0, 0, 255, 0}; break;
    case CC_AMBER: color = amber; break;
    case CC_PURPLE: color = purple; break;
    case CC_WHITE: color = white; break;
    case CC_ANIMATION: {
        const struct cc_rgbw palette[] = {red, green, blue, amber, purple, white};
        color = palette[(ms / 350 + index) % 6];
        break;
    }
    default: break;
    }
    unsigned scale = (brightness > CC_MAX_BRIGHTNESS ? CC_MAX_BRIGHTNESS : brightness) * level;
    return (struct cc_rgbw){color.r * scale / 10000, color.g * scale / 10000,
                            color.b * scale / 10000, color.w * scale / 10000};
}
