#ifndef CC_NEOPIXEL_PROTOCOL_H
#define CC_NEOPIXEL_PROTOCOL_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Each RPMsg datagram is one complete snapshot. Integers are little endian.
 * Bytes 0..3: CCNP; 4: version; 5: state; 6: brightness percent; 7: reserved;
 * 8..11: sender session; 12..15: sequence; 16..19: test token. No timestamps cross clock domains.
 */
enum cc_state {
    CC_OFF, CC_STARTUP, CC_READY, CC_PREPARING, CC_RUNNING, CC_PASS, CC_FAIL,
    CC_DISCONNECTED, CC_ABORTED, CC_ERROR, CC_STALE, CC_RED, CC_GREEN, CC_BLUE,
    CC_AMBER, CC_PURPLE, CC_WHITE, CC_ANIMATION,
    CC_RED_5, CC_GREEN_5, CC_BLUE_5, CC_STATE_COUNT
};
enum { CC_PACKET = 20, CC_MAX_BRIGHTNESS = 25, CC_STALE_MS = 1500 };

struct cc_snapshot {
    enum cc_state state;
    uint8_t brightness;
    uint32_t session, sequence, test;
};

static inline uint32_t cc_le32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 |
           (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static inline bool cc_decode(const uint8_t *p, size_t len, struct cc_snapshot *out)
{
    if (len != CC_PACKET || p[0] != 'C' || p[1] != 'C' || p[2] != 'N' ||
        p[3] != 'P' || p[4] != 1 || p[5] >= CC_STATE_COUNT ||
        p[6] > CC_MAX_BRIGHTNESS || p[7] != 0 || cc_le32(p + 8) == 0)
        return false;
    *out = (struct cc_snapshot){ (enum cc_state)p[5], p[6], cc_le32(p + 8),
                                 cc_le32(p + 12), cc_le32(p + 16) };
    return true;
}

static inline bool cc_newer(uint32_t seq, uint32_t previous)
{
    uint32_t distance = seq - previous;
    return distance != 0 && distance < UINT32_C(0x80000000);
}

static inline bool cc_stale(uint32_t now, uint32_t arrival)
{
    return (uint32_t)(now - arrival) >= CC_STALE_MS;
}
#endif
