#define _POSIX_C_SOURCE 200809L
#include "hal/pwm.h"

#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static volatile sig_atomic_t stopped;
static void stop(int signal_number) { stopped = signal_number; }

static bool number(const char *text, double low, double high, double *out)
{
    char *end;
    errno = 0;
    double value = strtod(text, &end);
    if (errno || end == text || *end || !isfinite(value) || value < low || value > high) return false;
    *out = value;
    return true;
}

int main(int argc, char **argv)
{
    const char *path = NULL, *lock = "/run/lock/circuitcheck-pwm-hat32.lock";
    double frequency = 10000, duty = 0, seconds = 5;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--help")) {
            puts("Usage: pwm_output --channel PATH [--frequency HZ] [--duty-percent PCT]\n"
                 "                  [--seconds 0..60] [--lock-file PATH]\n"
                 "Physical hardware PWM only. Defaults: 10000 Hz, 0% duty, 5 seconds.");
            return 0;
        }
        if (i + 1 == argc) { fputs("Missing option value\n", stderr); return 2; }
        const char *key = argv[i], *value = argv[++i];
        bool ok;
        if (!strcmp(key, "--channel")) { path = value; ok = *value != '\0'; }
        else if (!strcmp(key, "--lock-file")) { lock = value; ok = *value != '\0'; }
        else if (!strcmp(key, "--frequency")) ok = number(value, 1, 1000000, &frequency);
        else if (!strcmp(key, "--duty-percent")) ok = number(value, 0, 100, &duty);
        else if (!strcmp(key, "--seconds")) ok = number(value, 0, 60, &seconds);
        else ok = false;
        if (!ok) { fprintf(stderr, "Invalid option or value: %s\n", key); return 2; }
    }
    if (!path) { fputs("Provide --channel with the verified exported PWM path\n", stderr); return 2; }
    struct sigaction action = { .sa_handler = stop };
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGINT, &action, NULL) || sigaction(SIGTERM, &action, NULL)) { perror("signal"); return 2; }
    Pwm *pwm = NULL;
    if (!Pwm_init(&pwm, path, lock)) { perror("PWM init (check export, permissions, ownership and polarity)"); return 2; }
    bool ok = Pwm_setFrequency(pwm, frequency) && !stopped &&
              Pwm_setDutyCycle(pwm, duty / 100) && Pwm_enable(pwm);
    if (!ok && !stopped) perror("PWM configure");
    if (ok) {
        printf("HARDWARE PWM requested period=%llu ns duty=%llu ns; electrical output unmeasured\n",
               (unsigned long long)Pwm_period(pwm), (unsigned long long)Pwm_duty(pwm));
        fflush(stdout);
        struct timespec delay = { .tv_sec = (time_t)seconds,
                                  .tv_nsec = (long)((seconds - floor(seconds)) * 1e9) };
        while (!stopped && nanosleep(&delay, &delay) < 0) {
            if (errno != EINTR) { perror("PWM wait"); ok = false; break; }
        }
    }
    if (!Pwm_cleanup(pwm)) { perror("PWM safe shutdown failed"); return 2; }
    if (stopped) return 130;
    return ok ? 0 : 2;
}
