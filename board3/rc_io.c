#include "hal/hardware.h"
#include <stddef.h>

/* Keep the HAL's configuration layout on the C side of the interface. */
Hardware *Board3_open(const char *drive, const char *spi, unsigned channel,
                     double reference_volts)
{
    Hardware *hardware = NULL;
    Hardware_config config = {
        .gpio_drive = drive,
        .spi_device = spi,
        .rc_channel = channel,
        .reference_volts = reference_volts,
    };
    if (!Hardware_open(&hardware, &config, spi != NULL, drive != NULL)) return NULL;
    return hardware;
}

bool Board3_drive(Hardware *hardware, bool high)
{
    return Hardware_setDrive(hardware, high);
}

bool Board3_read(Hardware *hardware, unsigned channel, uint16_t *raw)
{
    return Hardware_readAdc(hardware, channel, raw);
}

bool Board3_close(Hardware *hardware)
{
    return Hardware_close(hardware);
}
