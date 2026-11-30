#include <stdint.h>
#include <stddef.h>
#include <string.h>

#include <zephyr/devicetree.h>
#include <zephyr/irq.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/sys_io.h>
#include <zephyr/sys/util.h>

#include "render.h"
#ifndef CONFIG_CC_STANDALONE
#include "transport.h"
#endif

#define PORT DT_NODELABEL(mcu_gpio0)
#define GPIO23_BIT 7
#define GPIO_MASK BIT(GPIO23_BIT)
#define DIRECTION (DT_REG_ADDR(PORT) + 0x10)
#define SET_DATA (DT_REG_ADDR(PORT) + 0x18)
#define CLR_DATA (DT_REG_ADDR(PORT) + 0x1c)
#define GPIO_DATAOUT (DT_REG_ADDR(PORT) + 0x14)
#define PAD_REG DT_REG_ADDR(DT_NODELABEL(cc_pixel_pad))
#define PAD_TX_DISABLE BIT(21)

#define PIXELS CONFIG_CC_PIXEL_COUNT
#define CHANNELS (sizeof(CONFIG_CC_PIXEL_ORDER) - 1)
#define FRAME_BYTES (PIXELS * CHANNELS)

/* SFU NeoPixel timing: the R5 runs at 800 MHz (1.25 ns per cycle). */
#define R5_CORE_HZ 800000000ULL
#define NS_TO_CYCLES(ns) \
	((uint32_t)((R5_CORE_HZ * (uint64_t)(ns) + 500000000ULL) / 1000000000ULL))
#define T0H_CYCLES NS_TO_CYCLES(CONFIG_CC_T0H_NS)
#define T1H_CYCLES NS_TO_CYCLES(CONFIG_CC_T1H_NS)
#define BIT_CYCLES NS_TO_CYCLES(CONFIG_CC_PERIOD_NS)
#define RESET_CYCLES \
	((uint32_t)((R5_CORE_HZ * CONFIG_CC_RESET_US + 500000ULL) / 1000000ULL))
#define COLOR_DWELL_CYCLES ((uint32_t)(R5_CORE_HZ * 2ULL))
#define FRAME_CYCLES ((uint32_t)(R5_CORE_HZ / 40ULL)) /* 25 ms */

BUILD_ASSERT(PIXELS == 8);
BUILD_ASSERT(CHANNELS == 3 || CHANNELS == 4);
BUILD_ASSERT(CONFIG_CC_T0H_NS == 350);
BUILD_ASSERT(CONFIG_CC_T1H_NS == 700);
BUILD_ASSERT(CONFIG_CC_PERIOD_NS == 1250);
BUILD_ASSERT(CONFIG_CC_RESET_US == 100);
BUILD_ASSERT(T0H_CYCLES < T1H_CYCLES);
BUILD_ASSERT(T1H_CYCLES < BIT_CYCLES);

#ifdef CONFIG_CC_STANDALONE
/* Linux remoteproc's ELF header; this standalone mode has no IPC resources. */
__attribute__((section(".resource_table"), used, aligned(4)))
static const uint32_t standalone_resources[] = {1, 0, 0, 0};
#endif

static const char order[] = CONFIG_CC_PIXEL_ORDER;

static inline uint32_t cpu_cycles(void)
{
	uint32_t count;
	__asm__ volatile("mrc p15, 0, %0, c9, c13, 0" : "=r"(count) :: "memory");
	return count;
}

static void enable_cycle_counter(void)
{
	uint32_t pmcr;
	const uint32_t cycle_counter = BIT(31);
	__asm__ volatile("mrc p15, 0, %0, c9, c12, 0" : "=r"(pmcr));
	pmcr = (pmcr | BIT(0) | BIT(2)) & ~BIT(3);
	__asm__ volatile("mcr p15, 0, %0, c9, c12, 0\n"
			 "mcr p15, 0, %1, c9, c12, 1\n"
			 "isb"
			 :: "r"(pmcr), "r"(cycle_counter) : "memory");
}

/* Keep the wait and serializer as distinct calls to preserve GPIO timing. */
static __attribute__((noinline)) void wait_cycles(uint32_t start, uint32_t cycles)
{
	while ((uint32_t)(cpu_cycles() - start) < cycles) {
		__asm__ volatile("nop");
	}
}

static bool init_gpio23(void)
{
	uint32_t saved_pad = sys_read32(PAD_REG);
	if ((saved_pad & 0xf) != 7) {
		return false;
	}

	/* Exact GPIO0 bit-7 initialization used by the physically verified test. */
	sys_write32(GPIO_MASK, CLR_DATA);
	__asm__ volatile("dsb sy" ::: "memory");
	sys_write32(sys_read32(DIRECTION) & ~GPIO_MASK, DIRECTION);
	if (sys_read32(DIRECTION) & GPIO_MASK) {
		return false;
	}
	if (saved_pad & PAD_TX_DISABLE) {
		sys_write32(sys_read32(PAD_REG) & ~PAD_TX_DISABLE, PAD_REG);
		__asm__ volatile("dsb sy" ::: "memory");
		if (sys_read32(PAD_REG) & PAD_TX_DISABLE) {
			sys_write32(sys_read32(DIRECTION) | GPIO_MASK, DIRECTION);
			return false;
		}
	}
	return true;
}

static __attribute__((noinline)) void send_frame(const uint8_t frame[FRAME_BYTES])
{
	unsigned int key = irq_lock();
	for (size_t i = 0; i < FRAME_BYTES; i++) {
		for (uint8_t bit = 0x80; bit != 0; bit >>= 1) {
			uint32_t start = cpu_cycles();
			sys_write32(GPIO_MASK, SET_DATA);
			wait_cycles(start, (frame[i] & bit) ? T1H_CYCLES : T0H_CYCLES);
			sys_write32(GPIO_MASK, CLR_DATA);
			wait_cycles(start, BIT_CYCLES);
		}
	}
	__asm__ volatile("dsb sy" ::: "memory");
	irq_unlock(key);
	uint32_t start = cpu_cycles();
	wait_cycles(start, RESET_CYCLES);
}

#if defined(CONFIG_CC_STANDALONE) && !defined(CONFIG_CC_GPIO_STATUS)
static void encode_color(uint8_t frame[FRAME_BYTES], struct cc_rgbw color,
			 const uint8_t map[4])
{
	for (unsigned i = 0; i < PIXELS; i++) {
		cc_encode_pixel(&frame[i * CHANNELS], color, map, CHANNELS);
	}
}
#endif

#if defined(CONFIG_CC_GPIO_STATUS)
#define GPIO_STATUS_DATA BIT(15)
#define GPIO_STATUS_CLOCK BIT(16)
#define GPIO_STATUS_LINES (GPIO_STATUS_DATA | GPIO_STATUS_CLOCK)
#define GPIO_STATUS_STATE_BITS 5U
#define GPIO_STATUS_STATE_MASK (BIT(GPIO_STATUS_STATE_BITS) - 1U)
#define GPIO_STATUS_FRAME_BITS (2U * GPIO_STATUS_STATE_BITS + 1U)
#define GPIO_RENDER_MS 25U
#define GPIO_CYCLES_PER_MS ((uint32_t)(R5_CORE_HZ / 1000U))
#define GPIO_POLL_CYCLES (GPIO_CYCLES_PER_MS / 2U)

BUILD_ASSERT(CC_STATE_COUNT <= BIT(GPIO_STATUS_STATE_BITS));

struct gpio_status_receiver {
	uint32_t lines;
	uint32_t started;
	unsigned frame;
	unsigned bits;
	bool receiving;
};

static bool gpio_status_sample(struct gpio_status_receiver *receiver,
			       uint32_t now, enum cc_state *state)
{
	/* Linux owns the clock and data lines. Sample both output latches together. */
	uint32_t lines = sys_read32(GPIO_DATAOUT) & GPIO_STATUS_LINES;
	uint32_t changed = lines ^ receiver->lines;
	receiver->lines = lines;
	if (receiver->receiving && cc_stale(now, receiver->started)) {
		receiver->receiving = false;
	}

	if (changed == GPIO_STATUS_DATA && (lines & GPIO_STATUS_CLOCK)) {
		if (!(lines & GPIO_STATUS_DATA)) {
			/* A falling data edge with the clock high starts a new frame. */
			receiver->started = now;
			receiver->frame = 0;
			receiver->bits = 0;
			receiver->receiving = true;
			return false;
		}

		/* A rising data edge with the clock high ends the frame. */
		bool complete = receiver->receiving && receiver->bits == GPIO_STATUS_FRAME_BITS;
		receiver->receiving = false;
		if (!complete || (receiver->frame & 1U)) {
			return false;
		}
		unsigned value = receiver->frame >> (GPIO_STATUS_STATE_BITS + 1U);
		unsigned complement = (receiver->frame >> 1U) & GPIO_STATUS_STATE_MASK;
		if ((value ^ complement) != GPIO_STATUS_STATE_MASK || value >= CC_STATE_COUNT) {
			return false;
		}
		*state = (enum cc_state)value;
		return true;
	}

	if (receiver->receiving && changed == GPIO_STATUS_LINES) {
		/* The transmitter holds data stable across each clock transition. */
		receiver->receiving = false;
	} else if (receiver->receiving && changed == GPIO_STATUS_CLOCK &&
		   (lines & GPIO_STATUS_CLOCK)) {
		if (receiver->bits == GPIO_STATUS_FRAME_BITS) {
			receiver->receiving = false;
		} else {
			receiver->frame = (receiver->frame << 1U) | !!(lines & GPIO_STATUS_DATA);
			receiver->bits++;
		}
	}
	return false;
}
#endif

int main(void)
{
	uint8_t map[4];
	if (cc_parse_order(order, map) != CHANNELS || !init_gpio23()) {
		return 0;
	}
	enable_cycle_counter();

	uint8_t frame[FRAME_BYTES] = {0};
#if defined(CONFIG_CC_STANDALONE) && !defined(CONFIG_CC_GPIO_STATUS)
	while (true) {
		encode_color(frame, (struct cc_rgbw){26, 0, 0, 0}, map);
		send_frame(frame);
		uint32_t start = cpu_cycles();
		wait_cycles(start, COLOR_DWELL_CYCLES);
		encode_color(frame, (struct cc_rgbw){0, 26, 0, 0}, map);
		send_frame(frame);
		start = cpu_cycles();
		wait_cycles(start, COLOR_DWELL_CYCLES);
		encode_color(frame, (struct cc_rgbw){0, 0, 26, 0}, map);
		send_frame(frame);
		start = cpu_cycles();
		wait_cycles(start, COLOR_DWELL_CYCLES);
	}
#elif defined(CONFIG_CC_GPIO_STATUS)
	struct gpio_status_receiver receiver = {
		.lines = sys_read32(GPIO_DATAOUT) & GPIO_STATUS_LINES,
	};
	enum cc_state state = CC_STARTUP;
	enum cc_state previous = CC_STATE_COUNT;
	uint8_t last_frame[sizeof(frame)];
	uint32_t tick = cpu_cycles();
	uint32_t now = 0;
	uint32_t animation_start = 0;
	uint32_t last_status = 0;
	uint32_t last_render = 0;
	bool sent = false;

	while (true) {
		/* Use the same counter as the waveform. The status receiver keeps
		 * polling without depending on a Zephyr timer interrupt or idle wake. */
		uint32_t poll = cpu_cycles();
		uint32_t elapsed = (uint32_t)(poll - tick) / GPIO_CYCLES_PER_MS;
		tick += elapsed * GPIO_CYCLES_PER_MS;
		now += elapsed;
		if (gpio_status_sample(&receiver, now, &state)) {
			last_status = now;
		} else if (state != CC_OFF && cc_stale(now, last_status)) {
			state = CC_ERROR;
		}
		if (state != previous || (uint32_t)(now - last_render) >= GPIO_RENDER_MS) {
			last_render = now;
			if (state != previous) {
				previous = state;
				animation_start = now;
			}
			for (unsigned i = 0; i < PIXELS; i++) {
				struct cc_rgbw pixel = cc_render(state, now - animation_start, i,
					PIXELS, 20, CHANNELS == 4);
				cc_encode_pixel(&frame[i * CHANNELS], pixel, map, CHANNELS);
			}
			if (!sent || memcmp(last_frame, frame, sizeof(frame)) != 0) {
				send_frame(frame);
				memcpy(last_frame, frame, sizeof(frame));
				sent = true;
			}
		}
		wait_cycles(poll, GPIO_POLL_CYCLES);
	}
#else
	enum cc_state previous = CC_STATE_COUNT;
	uint32_t boot = k_uptime_get_32(), animation_start = boot, previous_test = 0;
	uint8_t last_frame[sizeof(frame)];
	bool sent = false;
	while (true) {
		uint32_t now = k_uptime_get_32(), received;
		struct cc_snapshot snapshot = {CC_ERROR, 20, 0, 0, 0};
		if (!cc_latest(&snapshot, &received)) {
			snapshot.state = now - boot < 3000U ? CC_STARTUP : CC_ERROR;
		} else if (cc_stale(now, received)) {
			snapshot.state = CC_ERROR;
		}
		if (snapshot.state != previous || snapshot.test != previous_test) {
			previous = snapshot.state;
			previous_test = snapshot.test;
			animation_start = now;
		}

		for (unsigned i = 0; i < PIXELS; i++) {
			struct cc_rgbw pixel = cc_render(snapshot.state, now - animation_start, i,
					     PIXELS, snapshot.brightness, CHANNELS == 4);
			cc_encode_pixel(&frame[i * CHANNELS], pixel, map, CHANNELS);
		}
		if (!sent || memcmp(last_frame, frame, sizeof(frame)) != 0) {
			send_frame(frame);
			memcpy(last_frame, frame, sizeof(frame));
			sent = true;
		}
		/* Let the higher-priority RPMsg thread preempt this short busy frame wait. */
		uint32_t start = cpu_cycles();
		wait_cycles(start, FRAME_CYCLES);
	}
#endif
	return 0;
}
