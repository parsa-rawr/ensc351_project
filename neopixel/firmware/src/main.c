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
#define CHANNELS 4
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
BUILD_ASSERT(CHANNELS == 4);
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

static inline void wait_cycles(uint32_t start, uint32_t cycles)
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

static void send_frame(const uint8_t frame[FRAME_BYTES])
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

static void encode_color(uint8_t frame[FRAME_BYTES], struct cc_rgbw color,
			 const uint8_t map[4])
{
	for (unsigned i = 0; i < PIXELS; i++) {
		cc_encode_pixel(&frame[i * CHANNELS], color, map, CHANNELS);
	}
}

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
	/* Linux owns GPIO0 lines 1,10,11,12,15 (status) and 16 (heartbeat).
	 * Read only DATAOUT; never change these lines' direction or pad mux here. */
	static const uint32_t gpio_masks[6] = {
		BIT(1), BIT(10), BIT(11), BIT(12), BIT(15), BIT(16)
	};
	enum cc_state state = CC_STARTUP;
	enum cc_state previous = CC_STATE_COUNT;
	uint8_t last_frame[sizeof(frame)];
	uint32_t animation_start = k_uptime_get_32();
	uint32_t heartbeat_time = animation_start;
	uint32_t stable_raw = 0;
	bool have_raw = false, have_heartbeat = false, sent = false;
	unsigned heartbeat = 0;

	while (true) {
		uint32_t now = k_uptime_get_32();
		uint32_t raw_a = sys_read32(GPIO_DATAOUT), raw_b;
		k_busy_wait(1000);
		raw_b = sys_read32(GPIO_DATAOUT);
		uint32_t bits_a = 0, bits_b = 0;
		for (unsigned i = 0; i < ARRAY_SIZE(gpio_masks); i++) {
			if (raw_a & gpio_masks[i]) bits_a |= BIT(i);
			if (raw_b & gpio_masks[i]) bits_b |= BIT(i);
		}
		if (bits_a == bits_b) {
			stable_raw = bits_b;
			have_raw = true;
			unsigned next_heartbeat = (stable_raw >> 5) & 1U;
			if (!have_heartbeat || next_heartbeat != heartbeat) {
				heartbeat = next_heartbeat;
				heartbeat_time = now;
				have_heartbeat = true;
				enum cc_state next = (enum cc_state)(stable_raw & 0x1fU);
				state = next < CC_STATE_COUNT ? next : CC_ERROR;
			}
		}
		if (!have_heartbeat || (uint32_t)(now - heartbeat_time) >= CC_STALE_MS) {
			state = (uint32_t)(now - animation_start) < 3000U
				? CC_STARTUP : CC_ERROR;
		}
		if (state != previous) {
			previous = state;
			animation_start = now;
		}
		for (unsigned i = 0; i < PIXELS; i++) {
			struct cc_rgbw pixel = cc_render(state, now - animation_start, i,
				PIXELS, 20, true);
			cc_encode_pixel(&frame[i * CHANNELS], pixel, map, CHANNELS);
		}
		if (!sent || memcmp(last_frame, frame, sizeof(frame)) != 0) {
			send_frame(frame);
			memcpy(last_frame, frame, sizeof(frame));
			sent = true;
		}
		k_msleep(5);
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
				PIXELS, snapshot.brightness, true);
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
