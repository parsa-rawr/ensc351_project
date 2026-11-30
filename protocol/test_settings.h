#ifndef CIRCUITCHECK_TEST_SETTINGS_H
#define CIRCUITCHECK_TEST_SETTINGS_H

#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    unsigned tolerance_pct;
    unsigned first, second;
    unsigned drive_cents;
} Test_settings;

// Resistance travels in ohms. The second RC value travels in nanofarads.
static inline bool componentValue(const char *text, unsigned *out)
{
    if (!*text || strlen(text) > 9 || strspn(text, "0123456789") != strlen(text)) return false;
    unsigned long value = strtoul(text, NULL, 10);
    if (value < 1 || value > 100000000) return false;
    *out = (unsigned)value;
    return true;
}

static inline bool parseTestSettings(const char *type, char *suffix, Test_settings *out)
{
    *out = (Test_settings){0};
    if (!suffix) return true;
    char *first = strchr(suffix, ',');
    if (first) *first++ = '\0';
    if (!strcmp(suffix, "5")) out->tolerance_pct = 5;
    else if (!strcmp(suffix, "10")) out->tolerance_pct = 10;
    else if (!strcmp(suffix, "15")) out->tolerance_pct = 15;
    else if (!strcmp(suffix, "20")) out->tolerance_pct = 20;
    else if (!first || strcmp(suffix, "0")) return false;

    if (!first) return true;
    char *second = strchr(first, ',');
    if (!second) return false;
    *second++ = '\0';
    if (!componentValue(first, &out->first) || !componentValue(second, &out->second)) return false;
    if (!strcmp(type, "DIVIDER")) return true;
    // With the bench's fixed phase lengths and sampling rate, measure 0.1–2 s.
    uint64_t product = (uint64_t)out->first * out->second;
    return !strcmp(type, "RC") && product >= UINT64_C(100000000) && product <= UINT64_C(2000000000);
}

static inline bool sameComponents(Test_settings a, Test_settings b)
{
    return a.first == b.first && a.second == b.second && a.drive_cents == b.drive_cents;
}

// An optional final V field carries the drive setpoint in centivolts.
static inline bool parseDrive(char **suffix, unsigned *drive)
{
    *drive = 0;
    if (!*suffix) return true;
    char *separator = strrchr(*suffix, ',');
    char *value = separator ? separator + 1 : *suffix;
    if (*value != 'V') return true;
    if (!componentValue(value + 1, drive) || *drive < 10 || *drive > 330) return false;
    if (separator) *separator = '\0';
    else *suffix = NULL;
    return true;
}

#endif
