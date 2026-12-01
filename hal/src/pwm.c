#define _POSIX_C_SOURCE 200809L
#include "hal/pwm.h"

#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

struct Pwm {
    int directory, lock;
    uint64_t period, duty;
    bool enabled;
};

static bool writeValue(Pwm *p, const char *name, uint64_t value)
{
    char buffer[32];
    int length = snprintf(buffer, sizeof(buffer), "%llu\n", (unsigned long long)value);
    int fd = openat(p->directory, name, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return false;
    ssize_t written;
    do { written = write(fd, buffer, (size_t)length); } while (written < 0 && errno == EINTR);
    int error = written < 0 ? errno : EIO;
    bool ok = written == length;
    if (close(fd) < 0 && ok) return false;
    if (!ok) errno = error;
    return ok;
}

static bool readValue(Pwm *p, const char *name, char buffer[64])
{
    int fd = openat(p->directory, name, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return false;
    ssize_t length = read(fd, buffer, 63);
    int error = errno;
    close(fd);
    if (length <= 0) { errno = length < 0 ? error : EIO; return false; }
    buffer[length] = '\0';
    buffer[strcspn(buffer, "\r\n")] = '\0';
    return true;
}

static bool holdLow(Pwm *p)
{
    if (!writeValue(p, "duty_cycle", 0)) return false;
    p->duty = 0;
    if (!writeValue(p, "enable", 1)) return false;
    p->enabled = true;
    return true;
}

bool Pwm_init(Pwm **out, const char *path, const char *lock_file)
{
    if (!out || !path || !*path || !lock_file || !*lock_file) { errno = EINVAL; return false; }
    *out = NULL;
    Pwm *p = calloc(1, sizeof(*p));
    if (!p) return false;
    p->directory = -1;
    p->lock = open(lock_file, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (p->lock < 0) goto fail;
    if (flock(p->lock, LOCK_EX | LOCK_NB) < 0) goto fail;
    p->directory = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (p->directory < 0) goto fail;
    char value[64];
    if (!readValue(p, "enable", value)) goto fail;
    bool enabled = !strcmp(value, "1");
    if (!enabled && strcmp(value, "0")) { errno = EIO; goto fail; }
    if (enabled) {
        if (!readValue(p, "duty_cycle", value)) goto fail;
        if (strcmp(value, "0")) { errno = EBUSY; goto fail; }
    }
    if (!readValue(p, "polarity", value)) goto fail;
    if (strcmp(value, "normal")) { errno = EINVAL; goto fail; }
    if (!readValue(p, "period", value)) goto fail;
    // A freshly exported channel rejects duty changes until it has a period.
    if (strcmp(value, "0") && !writeValue(p, "duty_cycle", 0)) goto fail;
    // A previously released channel may still be enabled at 0% to hold LOW.
    if (enabled && !writeValue(p, "enable", 0)) goto fail;
    if (!writeValue(p, "period", 100000)) goto fail;
    p->period = 100000;
    if (!holdLow(p)) goto fail;
    *out = p;
    return true;
fail: {
    int error = errno;
    if (p->directory >= 0) close(p->directory);
    if (p->lock >= 0) close(p->lock);
    free(p);
    errno = error;
    return false;
}
}

bool Pwm_setFrequency(Pwm *p, double hz)
{
    if (!p || !isfinite(hz) || hz < 1 || hz > 1000000) { errno = EINVAL; return false; }
    uint64_t period = (uint64_t)llround(1e9 / hz);
    uint64_t duty = (uint64_t)llround((double)p->duty / p->period * period);
    bool enabled = p->enabled;
    if (!writeValue(p, "duty_cycle", 0)) return false;
    p->duty = 0;
    if (!writeValue(p, "enable", 0)) return false;
    p->enabled = false;
    if (!writeValue(p, "period", period)) return false;
    p->period = period;
    if (!writeValue(p, "duty_cycle", duty)) return false;
    p->duty = duty;
    if (enabled && !writeValue(p, "enable", 1)) return false;
    p->enabled = enabled;
    return true;
}

bool Pwm_setDutyCycle(Pwm *p, double fraction)
{
    if (!p || !isfinite(fraction) || fraction < 0 || fraction > 1) { errno = EINVAL; return false; }
    uint64_t duty = (uint64_t)llround(p->period * fraction);
    if (!writeValue(p, "duty_cycle", duty)) return false;
    p->duty = duty;
    return true;
}

bool Pwm_enable(Pwm *p)
{
    if (!p) { errno = EINVAL; return false; }
    if (!writeValue(p, "enable", 1)) return false;
    p->enabled = true;
    return true;
}

bool Pwm_disable(Pwm *p)
{
    if (!p) { errno = EINVAL; return false; }
    if (!writeValue(p, "duty_cycle", 0)) return false;
    p->duty = 0;
    if (!writeValue(p, "enable", 0)) return false;
    p->enabled = false;
    return true;
}

bool Pwm_cleanup(Pwm *p)
{
    if (!p) return true;
    bool ok = holdLow(p);
    int error = errno;
    if (close(p->directory) < 0 && ok) { ok = false; error = errno; }
    close(p->lock);
    free(p);
    errno = error;
    return ok;
}

uint64_t Pwm_period(const Pwm *p) { return p->period; }
uint64_t Pwm_duty(const Pwm *p) { return p->duty; }
