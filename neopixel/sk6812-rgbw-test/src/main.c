#include <stdint.h>
#include <stddef.h>

#include <zephyr/devicetree.h>
#include <zephyr/irq.h>
#include <zephyr/sys/sys_io.h>
#include <zephyr/sys/util.h>

#define PORT DT_NODELABEL(mcu_gpio0)
#define GPIO23_BIT 7
#define GPIO_MASK BIT(GPIO23_BIT)
#define DIRECTION (DT_REG_ADDR(PORT) + 0x10)
#define SET_DATA (DT_REG_ADDR(PORT) + 0x18)
#define CLR_DATA (DT_REG_ADDR(PORT) + 0x1c)
#define PAD_REG DT_REG_ADDR(DT_NODELABEL(cc_pixel_pad))
#define PAD_TX_DISABLE BIT(21)

#define PIXELS CONFIG_CC_PIXEL_COUNT
#define CHANNELS 4
#define FRAME_BYTES (PIXELS * CHANNELS)

/* SFU's R5 NeoPixel notes use an 800 MHz R5 cycle count (1.25 ns/cycle).
 * These counts encode 350 ns/700 ns high times and a 1.25 us bit period. */
#define R5_CORE_HZ 800000000ULL
#define NS_TO_CYCLES(ns) \
	((uint32_t)((R5_CORE_HZ * (uint64_t)(ns) + 500000000ULL) / 1000000000ULL))
#define T0H_CYCLES NS_TO_CYCLES(CONFIG_CC_T0H_NS)
#define T1H_CYCLES NS_TO_CYCLES(CONFIG_CC_T1H_NS)
#define BIT_CYCLES NS_TO_CYCLES(CONFIG_CC_PERIOD_NS)
#define RESET_CYCLES NS_TO_CYCLES(100000)
#define COLOR_DWELL_CYCLES ((uint32_t)(R5_CORE_HZ * 2ULL))

BUILD_ASSERT(PIXELS == 8);
BUILD_ASSERT(CHANNELS == 4);
BUILD_ASSERT(T0H_CYCLES < T1H_CYCLES);
BUILD_ASSERT(T1H_CYCLES < BIT_CYCLES);
BUILD_ASSERT(sizeof(CONFIG_CC_PIXEL_ORDER) == sizeof("RGBW"));

/* Linux remoteproc ELF header with no IPC resources. */
__attribute__((section(".resource_table"), used, aligned(4)))
static const uint32_t standalone_resources[] = {1, 0, 0, 0};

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

	/* Same proven initialization as the standalone GPIO23 blink firmware. */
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

static void show_color(uint8_t red, uint8_t green, uint8_t blue)
{
	uint8_t frame[FRAME_BYTES];
	for (unsigned i = 0; i < PIXELS; i++) {
		frame[i * CHANNELS] = red;
		frame[i * CHANNELS + 1] = green;
		frame[i * CHANNELS + 2] = blue;
		frame[i * CHANNELS + 3] = 0;
	}
	send_frame(frame);
}

int main(void)
{
	if (!init_gpio23()) {
		return 0;
	}
	enable_cycle_counter();

	while (true) {
		show_color(26, 0, 0);  /* red, approximately 10% */
		uint32_t start = cpu_cycles();
		wait_cycles(start, COLOR_DWELL_CYCLES);
		show_color(0, 26, 0);  /* green */
		start = cpu_cycles();
		wait_cycles(start, COLOR_DWELL_CYCLES);
		show_color(0, 0, 26);  /* blue */
		start = cpu_cycles();
		wait_cycles(start, COLOR_DWELL_CYCLES);
	}
	return 0;
}
