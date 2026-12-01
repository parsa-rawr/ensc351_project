/*
 * OpenAMP initialization adapted from the Zephyr openamp_rsc_table sample.
 * Copyright (c) 2020 STMicroelectronics
 * SPDX-License-Identifier: Apache-2.0
 */
#include <zephyr/kernel.h>
#include <zephyr/drivers/ipm.h>
#include <openamp/open_amp.h>
#include <metal/sys.h>
#include <resource_table.h>
#include <addr_translation.h>
#include "transport.h"

#define SHM DT_CHOSEN(zephyr_ipc_shm)
#define CC_LINUX_ENDPOINT 1024U
static const struct device *const ipm = DEVICE_DT_GET(DT_CHOSEN(zephyr_ipc));
static metal_phys_addr_t shared_phys = DT_REG_ADDR(SHM), resource_phys;
static struct metal_io_region shared_io, resource_io;
static struct rpmsg_virtio_device virtio;
static struct rpmsg_endpoint endpoint;
static K_SEM_DEFINE(notification, 0, 1);
static struct k_spinlock snapshot_lock;
static struct cc_snapshot latest;
static uint32_t arrival;
static bool have_snapshot;

bool cc_latest(struct cc_snapshot *out, uint32_t *received_ms)
{
    k_spinlock_key_t key = k_spin_lock(&snapshot_lock);
    bool valid = have_snapshot;
    if (valid) {
        *out = latest;
        *received_ms = arrival;
    }
    k_spin_unlock(&snapshot_lock, key);
    return valid;
}

static int receive(struct rpmsg_endpoint *ep, void *data, size_t size,
                   uint32_t src, void *priv)
{
    ARG_UNUSED(ep);
    ARG_UNUSED(src);
    ARG_UNUSED(priv);
    struct cc_snapshot next;
    if (!cc_decode(data, size, &next)) {
        return RPMSG_SUCCESS;
    }

    uint32_t now = k_uptime_get_32();
    k_spinlock_key_t key = k_spin_lock(&snapshot_lock);
    if (!have_snapshot || latest.session != next.session ||
        cc_newer(next.sequence, latest.sequence)) {
        latest = next;
        arrival = now;
        have_snapshot = true;
    }
    k_spin_unlock(&snapshot_lock, key);
    return RPMSG_SUCCESS;
}

static void notified(const struct device *dev, void *ctx, uint32_t id,
                     volatile void *data)
{
    ARG_UNUSED(dev);
    ARG_UNUSED(ctx);
    ARG_UNUSED(id);
    ARG_UNUSED(data);
    k_sem_give(&notification);
}

static int notify_host(void *priv, uint32_t id)
{
    ARG_UNUSED(priv);
    return ipm_send(ipm, 0, id, &id, CONFIG_IPM_MAX_DATA_SIZE > 0 ? sizeof(id) : 0);
}

static void transport(void *a, void *b, void *c)
{
    ARG_UNUSED(a);
    ARG_UNUSED(b);
    ARG_UNUSED(c);
    struct metal_init_params params = METAL_INIT_DEFAULTS;
    if (!device_is_ready(ipm) || metal_init(&params) != 0) {
        return;
    }

    void *table;
    int size;
    rsc_table_get(&table, &size);
    resource_phys = (uintptr_t)table;
    metal_io_init(&resource_io, table, &resource_phys, size, -1, 0, NULL);
    metal_io_init(&shared_io, (void *)(uintptr_t)shared_phys, &shared_phys,
                  DT_REG_SIZE(SHM), -1, 0, addr_translation_get_ops(shared_phys));
    ipm_register_callback(ipm, notified, NULL);
    if (ipm_set_enabled(ipm, 1) != 0) {
        goto done;
    }

    struct virtio_device *vdev = rproc_virtio_create_vdev(
        VIRTIO_DEV_DEVICE, VDEV_ID, rsc_table_to_vdev(table), &resource_io,
        NULL, notify_host, NULL);
    if (vdev == NULL) {
        goto disable;
    }
    rproc_virtio_wait_remote_ready(vdev);
    struct fw_rsc_vdev_vring *rings[] = {rsc_table_get_vring0(table), rsc_table_get_vring1(table)};
    for (unsigned i = 0; i < ARRAY_SIZE(rings); i++) {
        struct fw_rsc_vdev_vring *ring = rings[i];
        if (rproc_virtio_init_vring(vdev, i, ring->notifyid,
                                   (void *)(uintptr_t)ring->da, &resource_io,
                                   ring->num, ring->align) != 0) {
            goto remove;
        }
    }
    /* This R5 is the VIRTIO device. The Zephyr OpenAMP sample's Linux
     * transport requires us to publish the negotiated name-service feature;
     * without it rpmsg_create_ept succeeds locally but Linux never creates
     * the rpmsg_chrdev endpoint. */
    if (virtio_set_features(vdev, 1U << VIRTIO_RPMSG_F_NS) != 0) {
        goto remove;
    }
    if (rpmsg_init_vdev(&virtio, vdev, NULL, &shared_io, NULL) != 0) {
        goto remove;
    }
    if (rpmsg_create_ept(&endpoint, rpmsg_virtio_get_rpmsg_device(&virtio),
                         "", CC_LINUX_ENDPOINT, RPMSG_ADDR_ANY,
                         receive, NULL) == 0) {
        while (true) {
            k_sem_take(&notification, K_MSEC(50));
            rproc_virtio_notified(vdev, VRING1_ID);
        }
    }
    rpmsg_deinit_vdev(&virtio);
remove:
    rproc_virtio_remove_vdev(vdev);
disable:
    ipm_set_enabled(ipm, 0);
done:
    metal_finish();
}

K_THREAD_DEFINE(cc_transport, 2048, transport, NULL, NULL, NULL, 5, 0, 0);
