#ifndef CC_RPMSG_TRANSPORT_H
#define CC_RPMSG_TRANSPORT_H
#include <stdint.h>
#include "protocol.h"

bool cc_latest(struct cc_snapshot *out, uint32_t *received_ms);
#endif
