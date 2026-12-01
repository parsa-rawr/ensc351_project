// Analyze timestamped ADC readings from stimulus produced by Board 3.
// PWM uses the Assignment 2 sampler's hysteresis and monotonic interval statistics.
#include "measurement.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static const char *const names[] = { "DIVIDER", "RC", "PWM" };
static const double endpoint_tolerance = 0.10;
static const double signal_floor = 0.08;
static const double start_timeout = 3.0;
static const double rc_stimulus_phase_s = 3.5;
static const double rc_phase_time_constants = 7.0;
static const double pwm_duty_tolerance_pct = 10.0;

const char *Measurement_name(Measurement_kind kind)
{
    return names[kind];
}

bool Measurement_kindFromName(const char *name, Measurement_kind *kind)
{
    for (unsigned i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
        if (!strcmp(name, names[i])) {
            *kind = (Measurement_kind)i;
            return true;
        }
    }
    return false;
}

void Measurement_begin(Measurement *m, Measurement_kind kind, double now)
{
    *m = (Measurement){
        .kind = kind, .start = now, .first_signal = NAN, .last_edge = NAN, .fall_started = NAN,
        .pwm_inactive_edge = NAN, .charge_10 = NAN, .charge_60 = NAN, .discharge_85 = NAN, .discharge_35 = NAN,
    };
}

double Measurement_interval(Measurement_kind kind)
{
    return kind == MEASURE_RC ? 0.005 : 0.001;
}

static void add(Measurement_stats *stats, double value)
{
    if (!stats->count || value < stats->minimum) stats->minimum = value;
    if (!stats->count || value > stats->maximum) stats->maximum = value;
    stats->sum += value;
    stats->count++;
}

static double crossing(const Measurement *m, double time, double volts, double level)
{
    return m->previous_time + (time - m->previous_time)
           * (level - m->previous_v) / (volts - m->previous_v);
}

static void recordCrossing(const Measurement *m, double time, double volts,
                           double level, bool rising, double *out)
{
    if (!isnan(*out) || !m->volts.count) return;
    bool bracket = rising ? m->previous_v < level && volts >= level
                          : m->previous_v > level && volts <= level;
    if (bracket) *out = crossing(m, time, volts, level);
}

static bool sampleDivider(Measurement *m, const Measurement_expectations *e,
                          double time, double volts)
{
    double floor = (m->settings.first || m->settings.drive_cents) ? fmin(signal_floor, e->divider_v * 0.5) : signal_floor;
    if (isnan(m->first_signal) && volts >= floor) m->first_signal = time;
    if (isnan(m->first_signal)) {
        m->previous_v = volts;
        return time - m->start >= start_timeout;
    }
    if (time - m->first_signal >= 0.10) add(&m->volts, volts);
    return m->volts.count >= 32;
}

static void recordRcPoint(Measurement *m, double time, double volts, Rc_phase phase)
{
    double elapsed = time - m->start;
    unsigned count = m->rc_trace_count;
    if (count == RC_TRACE_CAPACITY ||
        (count && elapsed - m->rc_trace[count - 1].elapsed < 0.001)) return;
    m->rc_trace[m->rc_trace_count++] = (Rc_trace_point){ elapsed, volts, phase };
}

static void sampleRcTrace(Measurement *m, double tau, double time,
                          double volts, bool complete)
{
    // Space display points closer together near each transition.
    static const double schedule[] = { 0, 0.15, 0.35, 0.65, 1, 1.5, 2.25, 3.5, 5 };
    if (isnan(m->first_signal)) {
        if (complete) recordRcPoint(m, time, volts, RC_PREPARE);
        return;
    }
    Rc_phase phase = isnan(m->fall_started) ? RC_CHARGE : RC_DISCHARGE;
    double start = phase == RC_CHARGE ? m->first_signal : m->fall_started;
    unsigned slot = m->rc_trace_slot;
    while (m->rc_trace_slot < sizeof(schedule) / sizeof(schedule[0]) &&
           time - start >= schedule[m->rc_trace_slot] * tau) m->rc_trace_slot++;
    if (complete || m->rc_trace_slot != slot) recordRcPoint(m, time, volts, phase);
}

static bool sampleRc(Measurement *m, const Measurement_expectations *e,
                     double time, double volts)
{
    if (!m->volts.count) recordRcPoint(m, time, volts, RC_PREPARE);
    double scale = m->settings.drive_cents ? e->supply_v / 3.3 : 1;
    if (isnan(m->first_signal) && volts >= signal_floor * scale) {
        if (m->volts.count) recordRcPoint(m, m->previous_time, m->previous_v, RC_PREPARE);
        m->first_signal = time;
    }
    if (isnan(m->fall_started)) {
        m->peak = fmax(m->peak, volts);
        // Allow ADC noise while looking for the start of Board 3's falling phase.
        if (m->peak >= 0.20 * scale && volts < m->peak - 0.06 * scale) {
            recordRcPoint(m, m->previous_time, m->previous_v, RC_CHARGE);
            m->fall_started = time;
            m->rc_trace_slot = 0;
        }
    }
    recordCrossing(m, time, volts, e->supply_v * 0.10, true, &m->charge_10);
    recordCrossing(m, time, volts, e->supply_v * 0.60, true, &m->charge_60);
    if (!isnan(m->fall_started)) {
        recordCrossing(m, time, volts, m->peak * 0.85, false, &m->discharge_85);
        recordCrossing(m, time, volts, m->peak * 0.35, false, &m->discharge_35);
    }
    add(&m->volts, volts);

    bool complete;
    if (isnan(m->first_signal)) {
        complete = time - m->start >= start_timeout;
    } else if (!isnan(m->fall_started)) {
        // RESULT triggers the controller's ABORT. Give Board 3 its full low phase first.
        double capture = m->settings.first ? rc_stimulus_phase_s : rc_phase_time_constants * e->rc_tau_s;
        complete = time - m->fall_started >= capture;
    } else {
        double timeout = m->settings.first ? 2 * rc_stimulus_phase_s + 0.5 : 15 * e->rc_tau_s;
        complete = time - m->first_signal >= timeout;
    }
    sampleRcTrace(m, e->rc_tau_s, time, volts, complete);
    return complete;
}

static bool samplePwm(Measurement *m, const Measurement_expectations *e,
                      double time, double volts)
{
    const double polarity = e->pwm_active_low ? -1 : 1;
    const double level = polarity * (volts - e->pwm_threshold_v);
    const double hysteresis = 0.05;
    if (!m->volts.count) m->pwm_active = level > -hysteresis;

    if (m->pwm_active && level <= -hysteresis) {
        m->pwm_inactive_edge = crossing(m, time, volts, e->pwm_threshold_v - polarity * hysteresis);
        m->pwm_active = false;
    } else if (!m->pwm_active && level >= hysteresis) {
        double edge = crossing(m, time, volts, e->pwm_threshold_v + polarity * hysteresis);
        if (isnan(m->first_signal)) m->first_signal = edge;
        if (isfinite(m->last_edge)) {
            double period = edge - m->last_edge;
            add(&m->period_ms, period * 1000);
            if (m->pwm_inactive_edge > m->last_edge && m->pwm_inactive_edge < edge) {
                m->pwm_active_seconds += m->pwm_inactive_edge - m->last_edge;
                m->pwm_cycle_seconds += period;
            }
        }
        m->last_edge = edge;
        m->pwm_active = true;
    }
    add(&m->volts, volts);
    if (isnan(m->first_signal)) return time - m->start >= start_timeout;
    return time - m->first_signal >= fmax(1.0, 4.0 / e->pwm_hz);
}

bool Measurement_sample(Measurement *m, const Measurement_expectations *e,
                        double time, double volts)
{
    if (m->previous_time != 0) add(&m->sample_ms, (time - m->previous_time) * 1000);
    bool complete = false;
    switch (m->kind) {
    case MEASURE_DIVIDER: complete = sampleDivider(m, e, time, volts); break;
    case MEASURE_RC: complete = sampleRc(m, e, time, volts); break;
    case MEASURE_PWM: complete = samplePwm(m, e, time, volts); break;
    }
    m->previous_v = volts;
    m->previous_time = time;
    return complete;
}

static const char *jsonNumber(double number, char buffer[32])
{
    if (!isfinite(number)) return "null";
    snprintf(buffer, 32, "%.6f", number);
    return buffer;
}

static const char *dividerFields(const Measurement *m, const Measurement_expectations *e,
                                 char *fields, size_t size)
{
    double mean = m->volts.count ? m->volts.sum / m->volts.count : m->previous_v;
    double minimum = m->volts.count ? m->volts.minimum : mean;
    double maximum = m->volts.count ? m->volts.maximum : mean;
    snprintf(fields, size,
             "\"measured_v\":%.6f,\"expected_v\":%.6f,\"min_v\":%.6f,\"max_v\":%.6f",
             mean, e->divider_v, minimum, maximum);
    if (isnan(m->first_signal)) return "NO_SIGNAL";
    unsigned percent = m->settings.tolerance_pct;
    double tolerance = percent ? e->divider_v * percent / 100.0 : endpoint_tolerance;
    if (minimum < e->divider_v - tolerance || maximum > e->divider_v + tolerance) return "WRONG_VALUE";
    return "NONE";
}

static const char *rcFields(const Measurement *m, const Measurement_expectations *e,
                            char *fields, size_t size)
{
    // Solve the exponential over two thresholds. No shared clock or START timestamp.
    double charge = (m->charge_60 - m->charge_10) / log(0.90 / 0.40);
    double discharge = (m->discharge_35 - m->discharge_85) / log(0.85 / 0.35);
    char charge_buffer[32], discharge_buffer[32];
    snprintf(fields, size,
             "\"charge_tau_s\":%s,\"discharge_tau_s\":%s,\"expected_tau_s\":%.6f,"
             "\"peak_v\":%.6f,\"final_v\":%.6f",
             jsonNumber(charge, charge_buffer), jsonNumber(discharge, discharge_buffer),
             e->rc_tau_s, m->peak, m->previous_v);
    if (isnan(m->first_signal)) return "NO_SIGNAL";
    unsigned percent = m->settings.tolerance_pct;
    double tolerance = e->rc_tau_s * (percent ? percent / 100.0 : 0.25);
    // A slower circuit reaches only part of the drive voltage during the fixed high phase.
    double residual = m->settings.first ? exp(-rc_stimulus_phase_s / (e->rc_tau_s + tolerance)) : 0;
    double endpoint = m->settings.drive_cents ? fmin(endpoint_tolerance, e->supply_v * 0.1) : endpoint_tolerance;
    double minimum_peak = e->supply_v * (1 - residual) - endpoint;
    double maximum_final = e->supply_v * residual + endpoint;
    if (!isfinite(charge) || !isfinite(discharge) ||
        fabs(charge - e->rc_tau_s) > tolerance || fabs(discharge - e->rc_tau_s) > tolerance ||
        m->peak < minimum_peak || m->peak > e->supply_v + endpoint ||
        m->previous_v > maximum_final) return "WRONG_VALUE";
    return "NONE";
}

static const char *pwmFields(const Measurement *m, const Measurement_expectations *e,
                             char *fields, size_t size)
{
    double frequency = m->period_ms.count ? 1000 * m->period_ms.count / m->period_ms.sum : NAN;
    double duty = m->pwm_cycle_seconds > 0 ? 100 * m->pwm_active_seconds / m->pwm_cycle_seconds : NAN;
    const char *fault = "NONE";
    const char *message = "";
    unsigned percent = m->settings.tolerance_pct;
    double frequency_tolerance = percent ? percent / 100.0 : 0.10;
    double duty_tolerance = percent ? e->pwm_duty_pct * percent / 100.0 : pwm_duty_tolerance_pct;
    if (!isfinite(frequency)) {
        fault = "NO_SIGNAL";
    } else if (m->period_ms.count < 2 ||
               m->period_ms.minimum < 1000 / ((1 + frequency_tolerance) * e->pwm_hz) ||
               m->period_ms.maximum > 1000 / ((1 - frequency_tolerance) * e->pwm_hz)) {
        fault = "WRONG_FREQ";
    } else if (!isfinite(duty) || fabs(duty - e->pwm_duty_pct) > duty_tolerance) {
        fault = "WRONG_VALUE";
        message = ",\"message\":\"PWM duty cycle outside tolerance\"";
    }
    char frequency_buffer[32], duty_buffer[32];
    snprintf(fields, size,
             "\"frequency_hz\":%s,\"expected_hz\":%.6f,\"cycles\":%u,"
             "\"duty_cycle_pct\":%s,\"expected_duty_cycle_pct\":%.6f,"
             "\"min_v\":%.6f,\"max_v\":%.6f%s",
             jsonNumber(frequency, frequency_buffer), e->pwm_hz, m->period_ms.count,
             jsonNumber(duty, duty_buffer), e->pwm_duty_pct, m->volts.minimum, m->volts.maximum,
             message);
    return fault;
}

static bool appendRcTrace(const Measurement *m, char *json, size_t size, size_t *used)
{
    static const char *const phases[] = { "prepare", "charge", "discharge" };
    int length = snprintf(json + *used, size - *used, ",\"samples\":[");
    if (length < 0 || (size_t)length >= size - *used) return false;
    *used += (size_t)length;
    for (unsigned i = 0; i < m->rc_trace_count; i++) {
        const Rc_trace_point *point = &m->rc_trace[i];
        length = snprintf(json + *used, size - *used,
                          "%s{\"t_s\":%.3f,\"v\":%.3f,\"phase\":\"%s\"}",
                          i ? "," : "", point->elapsed, point->volts, phases[point->phase]);
        if (length < 0 || (size_t)length >= size - *used) return false;
        *used += (size_t)length;
    }
    if (size - *used < 2) return false;
    json[(*used)++] = ']';
    return true;
}

bool Measurement_json(const Measurement *m, const Measurement_expectations *e,
                      bool simulated, char *json, size_t size)
{
    char fields[320];
    const char *fault;
    switch (m->kind) {
    case MEASURE_DIVIDER: fault = dividerFields(m, e, fields, sizeof(fields)); break;
    case MEASURE_RC: fault = rcFields(m, e, fields, sizeof(fields)); break;
    case MEASURE_PWM: fault = pwmFields(m, e, fields, sizeof(fields)); break;
    default: return false;
    }
    const Measurement_stats *interval = &m->sample_ms;
    double mean = interval->count ? interval->sum / interval->count : 0;
    int length = snprintf(json, size,
        "{\"test_type\":\"%s\",\"status\":\"%s\",\"fault\":\"%s\",\"simulated\":%s,%s,"
        "\"sample_interval_ms\":{\"min\":%.6f,\"mean\":%.6f,\"max\":%.6f,"
        "\"jitter_pp\":%.6f,\"count\":%u}",
        Measurement_name(m->kind), !strcmp(fault, "NONE") ? "PASS" : "FAIL", fault,
        simulated ? "true" : "false", fields, interval->minimum, mean, interval->maximum,
        interval->maximum - interval->minimum, interval->count);
    if (length < 0 || (size_t)length >= size) return false;
    size_t used = (size_t)length;
    if (m->settings.tolerance_pct) {
        length = snprintf(json + used, size - used, ",\"tolerance_pct\":%u", m->settings.tolerance_pct);
        if (length < 0 || (size_t)length >= size - used) return false;
        used += (size_t)length;
    }
    if (m->settings.first) {
        length = snprintf(json + used, size - used, ",\"components\":[%u,%u]",
                          m->settings.first, m->settings.second);
        if (length < 0 || (size_t)length >= size - used) return false;
        used += (size_t)length;
    }
    if (m->settings.drive_cents) {
        length = snprintf(json + used, size - used, ",\"drive_cents\":%u", m->settings.drive_cents);
        if (length < 0 || (size_t)length >= size - used) return false;
        used += (size_t)length;
    }
    if (m->kind == MEASURE_RC && !appendRcTrace(m, json, size, &used)) return false;
    if (size - used < 2) return false;
    json[used++] = '}';
    json[used] = '\0';
    return true;
}
