#ifndef MEASUREMENT_H
#define MEASUREMENT_H

#include "hal/hardware.h"
#include "test_settings.h"
#include <stddef.h>

typedef enum { MEASURE_DIVIDER, MEASURE_RC, MEASURE_PWM } Measurement_kind;

typedef struct {
    double sum, minimum, maximum;
    unsigned count;
} Measurement_stats;

enum { RC_TRACE_CAPACITY = 22 };
typedef enum { RC_PREPARE, RC_CHARGE, RC_DISCHARGE } Rc_phase;
typedef struct {
    double elapsed, volts;
    Rc_phase phase;
} Rc_trace_point;

typedef struct {
    Measurement_kind kind;
    Test_settings settings;
    double start, previous_time, previous_v;
    double first_signal, peak, charge_10, charge_60, discharge_85, discharge_35;
    double fall_started, last_edge;
    double pwm_inactive_edge, pwm_active_seconds, pwm_cycle_seconds;
    bool pwm_active;
    Rc_trace_point rc_trace[RC_TRACE_CAPACITY];
    unsigned rc_trace_count, rc_trace_slot;
    Measurement_stats volts, sample_ms, period_ms;
} Measurement;

typedef struct {
    double divider_v, rc_tau_s, supply_v, pwm_hz, pwm_threshold_v, pwm_duty_pct;
    bool pwm_active_low;
} Measurement_expectations;

const char *Measurement_name(Measurement_kind kind);
bool Measurement_kindFromName(const char *name, Measurement_kind *kind);
void Measurement_begin(Measurement *m, Measurement_kind kind, double now);
double Measurement_interval(Measurement_kind kind);
bool Measurement_sample(Measurement *m, const Measurement_expectations *e,
                        double time, double volts);
bool Measurement_json(const Measurement *m, const Measurement_expectations *e,
                      bool simulated, char *json, size_t size);

#endif
