#include <stdint.h>

#include <zephyr/devicetree.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/sys_io.h>
#include <zephyr/sys/util.h>

#define PORT DT_NODELABEL(mcu_gpio0)
#define GPIO23_BIT 7
#define GPIO_MASK BIT(GPIO23_BIT)

/* TI DaVinci GPIO bank 0 registers, matching the verified standalone test. */
#define DIRECTION (DT_REG_ADDR(PORT) + 0x10)
#define SET_DATA (DT_REG_ADDR(PORT) + 0x18)
#define CLR_DATA (DT_REG_ADDR(PORT) + 0x1c)
#define PAD_REG DT_REG_ADDR(DT_NODELABEL(cc_pixel_pad))
#define PAD_TX_DISABLE BIT(21)

/* Linux remoteproc requires a resource-table header, with no IPC resources. */
__attribute__((section(".resource_table"), used, aligned(4)))
static const uint32_t standalone_resources[] = {1, 0, 0, 0};

int main(void)
{
	/* The existing Linux pinmux must expose HAT pin 16 as MCU GPIO0 bit 7. */
	uint32_t saved_pad = sys_read32(PAD_REG);
	if ((saved_pad & 0xf) != 7) {
		return 0;
	}

	/* A previous R5 image may leave the line as output; force it low first. */
	sys_write32(GPIO_MASK, CLR_DATA);
	__asm__ volatile("dsb sy" ::: "memory");
	sys_write32(sys_read32(DIRECTION) & ~GPIO_MASK, DIRECTION);
	if (sys_read32(DIRECTION) & GPIO_MASK) {
		return 0;
	}

	/* Preserve the verified pad setup, enabling only its output transmitter. */
	if (saved_pad & PAD_TX_DISABLE) {
		sys_write32(sys_read32(PAD_REG) & ~PAD_TX_DISABLE, PAD_REG);
		__asm__ volatile("dsb sy" ::: "memory");
		if (sys_read32(PAD_REG) & PAD_TX_DISABLE) {
			sys_write32(sys_read32(DIRECTION) | GPIO_MASK, DIRECTION);
			return 0;
		}
	}

	while (true) {
		sys_write32(GPIO_MASK, SET_DATA);
		__asm__ volatile("dsb sy" ::: "memory");
		k_busy_wait(1000000);

		sys_write32(GPIO_MASK, CLR_DATA);
		__asm__ volatile("dsb sy" ::: "memory");
		k_busy_wait(1000000);
	}

	return 0;
}
