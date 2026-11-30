#ifndef CIRCUITCHECK_PWM_H
#define CIRCUITCHECK_PWM_H

#include <stdbool.h>
#include <stdint.h>

typedef struct Pwm Pwm;
// path is an already exported sysfs PWM channel; lock_file is shared by all callers.
bool Pwm_init(Pwm **out, const char *path, const char *lock_file);
bool Pwm_setFrequency(Pwm *pwm, double hz);
bool Pwm_setDutyCycle(Pwm *pwm, double fraction);
bool Pwm_enable(Pwm *pwm);
bool Pwm_disable(Pwm *pwm);
// Hold normal-polarity LOW using enabled 0% duty; disabled PWM levels are unspecified.
bool Pwm_cleanup(Pwm *pwm);
uint64_t Pwm_period(const Pwm *pwm);
uint64_t Pwm_duty(const Pwm *pwm);

#endif
