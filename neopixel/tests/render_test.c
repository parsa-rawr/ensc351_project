#include <assert.h>
#include <string.h>
#include "render.h"

int main(void)
{
    uint8_t map[4], wire[8] = {0};
    struct cc_rgbw pixel = {1, 2, 3, 4};
    struct cc_rgbw next = {5, 6, 7, 8};
    assert(cc_parse_order("GRB", map) == 3);
    cc_encode_pixel(wire, pixel, map, 3);
    cc_encode_pixel(wire + 3, next, map, 3);
    assert(!memcmp(wire, (uint8_t[]){2, 1, 3, 6, 5, 7, 0, 0}, sizeof(wire)));
    assert(cc_parse_order("RGBW", map) == 4);
    cc_encode_pixel(wire, pixel, map, 4);
    cc_encode_pixel(wire + 4, next, map, 4);
    assert(!memcmp(wire, (uint8_t[]){1, 2, 3, 4, 5, 6, 7, 8}, sizeof(wire)));
    assert(cc_parse_order("GRBW", map) == 4 && map[0] == 1 && map[3] == 3);
    assert(!cc_parse_order("RGW", map) && !cc_parse_order("RGBR", map));
    assert(!cc_parse_order("RGBWX", map) && !cc_parse_order("RG", map));

    struct cc_rgbw c;
    for (unsigned state = 0; state < CC_STATE_COUNT; state++) {
        bool lit = false;
        for (unsigned ms = 0; ms < 3000; ms += 25) {
            c = cc_render(state, ms, 0, 8, 100, true);
            assert(c.r <= 63 && c.g <= 63 && c.b <= 63 && c.w <= 63);
            lit |= c.r || c.g || c.b || c.w;
            c = cc_render(state, ms, 0, 8, 0, true);
            assert(!c.r && !c.g && !c.b && !c.w);
        }
        assert(lit == (state != CC_OFF));
    }
    c = cc_render(CC_STARTUP, 500, 0, 8, 20, false);
    assert(c.r && c.b && !c.g);
    c = cc_render(CC_READY, 0, 0, 8, 20, false);
    assert(c.g && !c.r && !c.b);
    c = cc_render(CC_PREPARING, 500, 0, 8, 20, false);
    assert(c.b && !c.r);
    assert(cc_render(CC_RUNNING, 120, 1, 8, 20, false).b >
           cc_render(CC_RUNNING, 120, 0, 8, 20, false).b);
    for (unsigned ms = 0; ms <= 2000; ms += 25) {
        assert(cc_render(CC_PASS, ms, 0, 8, 20, false).g == 51);
        assert(cc_render(CC_FAIL, ms, 0, 8, 20, false).r == 51);
    }
    assert(cc_render(CC_ERROR, 0, 0, 8, 20, false).g == 0);
    assert(cc_render(CC_ERROR, 800, 0, 8, 20, false).g > 0);
    assert(cc_render(CC_STALE, 1000, 0, 8, 20, false).r > 0);
    assert(cc_render(CC_DISCONNECTED, 1000, 0, 8, 20, false).g > 0);
    assert(cc_render(CC_ABORTED, 500, 0, 8, 20, false).r >
           cc_render(CC_ABORTED, 800, 0, 8, 20, false).r);
    assert(cc_render(CC_WHITE, 0, 0, 8, 20, true).w == 51);
    assert(cc_render(CC_WHITE, 0, 0, 8, 20, false).r == 51);
    const struct cc_rgbw primaries[] = {{12, 0, 0, 0}, {0, 12, 0, 0}, {0, 0, 12, 0}};
    for (unsigned i = 0; i < 3; i++) {
        c = cc_render((enum cc_state)(CC_RED_5 + i), 0, 0, 8, 20, true);
        assert(!memcmp(&c, &primaries[i], sizeof(c)));
    }

    uint8_t packet[CC_PACKET] = {'C', 'C', 'N', 'P', 1, CC_PASS, 20, 0, 1, 0, 0, 0,
                                 255, 0, 0, 0, 42, 0, 0, 0};
    struct cc_snapshot snapshot;
    assert(cc_decode(packet, sizeof(packet), &snapshot));
    assert(snapshot.state == CC_PASS && snapshot.sequence == 255 && snapshot.test == 42);
    assert(!cc_decode(packet, sizeof(packet) - 1, &snapshot));
    packet[5] = 255;
    assert(!cc_decode(packet, sizeof(packet), &snapshot));
    packet[5] = CC_PASS;
    packet[6] = 26;
    assert(!cc_decode(packet, sizeof(packet), &snapshot));
    packet[6] = 20;
    packet[4] = 2;
    assert(!cc_decode(packet, sizeof(packet), &snapshot));
    assert(cc_newer(0, UINT32_MAX));
    assert(!cc_newer(5, 5) && !cc_newer(3, 5));
    assert(!cc_stale(2499, 1000) && cc_stale(2500, 1000));
    assert(!cc_stale(0, UINT32_MAX) && cc_stale(1499, UINT32_MAX));
}
