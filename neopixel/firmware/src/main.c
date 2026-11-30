#include <string.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/irq.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/sys_io.h>
#include "render.h"
#ifndef CONFIG_CC_STANDALONE
#include "transport.h"
#endif

#define PORT DT_NODELABEL(mcu_gpio0)
#define PIXEL_PIN 7
/* TI DaVinci GPIO bank 0 begins at 0x10; SET_DATA and CLR_DATA are +8 and +12. */
#define DIRECTION (DT_REG_ADDR(PORT) + 0x10)
#define SET_DATA (DT_REG_ADDR(PORT) + 0x18)
#define CLR_DATA (DT_REG_ADDR(PORT) + 0x1c)
#define PIXEL_MASK BIT(PIXEL_PIN)
#ifdef CONFIG_CC_STANDALONE
#define PAD_REG DT_REG_ADDR(DT_NODELABEL(cc_pixel_pad))
#define PAD_TX_DISABLE BIT(21)
#else
#define PAD_REG (DT_REG_ADDR(DT_NODELABEL(cc_mcu_pinctrl)) + 0x1c)
#define FRAME_MS 25
#endif

BUILD_ASSERT(CONFIG_CC_T0H_NS < CONFIG_CC_T1H_NS);
BUILD_ASSERT(CONFIG_CC_T1H_NS < CONFIG_CC_PERIOD_NS);

static unsigned t0h, t1h, period;
static const char order[] = CONFIG_CC_PIXEL_ORDER;
#ifdef CONFIG_CC_STANDALONE
/* Linux's ELF loader reads this table. Zero entries requests no IPC or buffers. */
__attribute__((section(".resource_table"), used, aligned(4)))
static const uint32_t standalone_resources[] = {1, 0, 0, 0};
#endif

static inline uint32_t cpu_cycles(void)
{
    uint32_t count;
    __asm__ volatile("mrc p15, 0, %0, c9, c13, 0" : "=r"(count) :: "memory");
    return count;
}

static bool calibrate(void)
{
    uint32_t pmcr, mask = BIT(31);
    __asm__ volatile("mrc p15, 0, %0, c9, c12, 0" : "=r"(pmcr));
    /* Enable PMU without the divide-by-64 prescaler. Preserve other controls. */
    pmcr = (pmcr | BIT(0)) & ~BIT(3);
    __asm__ volatile("mcr p15, 0, %0, c9, c12, 0\n"
                     "mcr p15, 0, %1, c9, c12, 1\nisb"
                     :: "r"(pmcr), "r"(mask) : "memory");
    uint32_t timer = k_cycle_get_32();
    uint32_t cpu = cpu_cycles();
    /* The PMU counts core cycles and can stop in WFI. Keep the core awake
     * for this one-time comparison against the free-running timer. */
    k_busy_wait(10000);
    uint32_t dc = cpu_cycles() - cpu;
    uint32_t dt = k_cycle_get_32() - timer;
    if (!dt || !dc) {
        return false;
    }
    uint64_t hz = (uint64_t)dc * CONFIG_SYS_CLOCK_HW_CYCLES_PER_SEC / dt;
    if (hz < 100000000 || hz > 1200000000) {
        return false;
    }
    t0h = hz * CONFIG_CC_T0H_NS / 1000000000;
    t1h = hz * CONFIG_CC_T1H_NS / 1000000000;
    period = hz * CONFIG_CC_PERIOD_NS / 1000000000;
    return true;
}

static inline void wait_cycles(uint32_t start, unsigned cycles)
{
    while ((uint32_t)(cpu_cycles() - start) < cycles) {
        __asm__ volatile("nop");
    }
}

static void send_frame(const uint8_t *bytes, size_t length)
{
    /* Interrupts are masked during the waveform only. The frame scheduler
     * supplies the low reset interval without spinning. */
    unsigned int key = irq_lock();
    for (size_t i = 0; i < length; i++) {
        for (unsigned mask = 0x80; mask; mask >>= 1) {
            unsigned high = bytes[i] & mask ? t1h : t0h;
            uint32_t start = cpu_cycles();
            sys_write32(PIXEL_MASK, SET_DATA);
            wait_cycles(start, high);
            sys_write32(PIXEL_MASK, CLR_DATA);
            wait_cycles(start, period);
        }
    }
    __asm__ volatile("dsb sy" ::: "memory");
    irq_unlock(key);
    /* Guarantee a latch gap even if the next frame is scheduled immediately. */
    k_usleep(CONFIG_CC_RESET_US);
}

int main(void)
{
    uint8_t map[4];
    unsigned channels = cc_parse_order(order, map);
#ifdef CONFIG_CC_STANDALONE
    /* Keep Linux's pin function. Only enable B5's output buffer for the test. */
    if (!channels || !calibrate() || !(sys_read32(DIRECTION) & PIXEL_MASK)) {
        return 0;
    }
    uint32_t saved_pad = sys_read32(PAD_REG);
    if ((saved_pad & 0xf) != 7) {
        return 0;
    }
    sys_write32(PIXEL_MASK, CLR_DATA);
    __asm__ volatile("dsb sy" ::: "memory");
    sys_write32(sys_read32(DIRECTION) & ~PIXEL_MASK, DIRECTION);
    if (sys_read32(DIRECTION) & PIXEL_MASK) {
        return 0;
    }
    if (saved_pad & PAD_TX_DISABLE) {
        sys_write32(sys_read32(PAD_REG) & ~PAD_TX_DISABLE, PAD_REG);
        __asm__ volatile("dsb sy" ::: "memory");
        if (sys_read32(PAD_REG) & PAD_TX_DISABLE) {
            sys_write32(sys_read32(DIRECTION) | PIXEL_MASK, DIRECTION);
            return 0;
        }
    }
#else
    const struct device *port = DEVICE_DT_GET(PORT);
    if (!channels || !device_is_ready(port) ||
        (sys_read32(PAD_REG) & 0xf) != 7 ||
        gpio_pin_configure(port, PIXEL_PIN, GPIO_OUTPUT_INACTIVE) != 0 ||
        !calibrate()) {
        return 0;
    }
#endif

    uint8_t frame[CONFIG_CC_PIXEL_COUNT * 4];
    const size_t length = CONFIG_CC_PIXEL_COUNT * channels;
#ifdef CONFIG_CC_STANDALONE
    /* Use 26/255 intensity on one LED channel at a time. */
    static const struct cc_rgbw colors[] = {
        {26, 0, 0, 0}, {0, 26, 0, 0}, {0, 0, 26, 0},
    };
    memset(frame, 0, length);
    send_frame(frame, length);
    k_msleep(2000);
    do {
        for (size_t color = 0; color < ARRAY_SIZE(colors); color++) {
            for (unsigned i = 0; i < CONFIG_CC_PIXEL_COUNT; i++) {
                cc_encode_pixel(&frame[i * channels], colors[color], map, channels);
            }
            send_frame(frame, length);
            k_msleep(5000);
        }
    } while (IS_ENABLED(CONFIG_CC_STANDALONE_REPEAT));
    memset(frame, 0, length);
    send_frame(frame, length);
    if (saved_pad & PAD_TX_DISABLE) {
        sys_write32(sys_read32(PAD_REG) | PAD_TX_DISABLE, PAD_REG);
    }
    sys_write32(sys_read32(DIRECTION) | PIXEL_MASK, DIRECTION);
    return 0;
#else
    enum cc_state previous = CC_STATE_COUNT;
    uint32_t boot = k_uptime_get_32(), animation_start = boot, previous_test = 0;
    uint8_t last_frame[sizeof(frame)];
    bool sent = false;
    while (true) {
        uint32_t now = k_uptime_get_32(), received;
        struct cc_snapshot snapshot = {CC_STALE, 20, 0, 0, 0};
        if (!cc_latest(&snapshot, &received)) {
            snapshot.state = now - boot < 3000U ? CC_STARTUP : CC_STALE;
        } else if (cc_stale(now, received)) {
            snapshot.state = CC_STALE;
        }
        if (snapshot.state != previous || snapshot.test != previous_test) {
            previous = snapshot.state;
            previous_test = snapshot.test;
            animation_start = now;
        }

        for (unsigned i = 0; i < CONFIG_CC_PIXEL_COUNT; i++) {
            struct cc_rgbw pixel = cc_render(snapshot.state, now - animation_start, i,
                CONFIG_CC_PIXEL_COUNT, snapshot.brightness, channels == 4);
            cc_encode_pixel(&frame[i * channels], pixel, map, channels);
        }
        if (!sent || memcmp(last_frame, frame, length) != 0) {
            send_frame(frame, length);
            memcpy(last_frame, frame, length);
            sent = true;
        }
        k_msleep(FRAME_MS);
    }
#endif
}
