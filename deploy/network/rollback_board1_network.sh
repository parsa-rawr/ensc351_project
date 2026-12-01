#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 1 ]]; then
    printf 'Usage: sudo %s BACKUP_DIRECTORY\n' "$0" >&2
    exit 2
fi
if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    printf 'Run this rollback script as root.\n' >&2
    exit 2
fi

BACKUP_DIR=$1
HOSTAPD_PATH=/etc/hostapd/SoftAp0.conf
NETWORK_PATH=/etc/systemd/network/20-SoftAp0.network
HOSTAPD_UNIT=hostapd@SoftAp0.service
NETWORKD_UNIT=systemd-networkd.service

if [[ ! -d "$BACKUP_DIR" ]]; then
    printf 'Backup directory does not exist: %s\n' "$BACKUP_DIR" >&2
    exit 2
fi
for required in hostapd.existed network.existed hostapd.active hostapd.enabled \
                networkd.active networkd.enabled; do
    if [[ ! -f "$BACKUP_DIR/$required" ]]; then
        printf 'Backup is incomplete (missing %s). No rollback was applied.\n' "$required" >&2
        exit 2
    fi
done
if [[ $(<"$BACKUP_DIR/hostapd.existed") == yes \
      && ! -e "$BACKUP_DIR/hostapd-SoftAp0.conf" \
      && ! -L "$BACKUP_DIR/hostapd-SoftAp0.conf" ]] \
    || [[ $(<"$BACKUP_DIR/network.existed") == yes \
          && ! -e "$BACKUP_DIR/20-SoftAp0.network" \
          && ! -L "$BACKUP_DIR/20-SoftAp0.network" ]]; then
    printf 'Backup file is missing. No rollback was applied.\n' >&2
    exit 2
fi

restore_file() {
    local marker=$1 source=$2 destination=$3
    if [[ $(<"$BACKUP_DIR/$marker") == yes ]]; then
        mkdir -p -- "$(dirname -- "$destination")"
        cp -a -- "$source" "$destination"
    else
        rm -f -- "$destination"
    fi
}

restore_enabled_state() {
    local unit=$1 previous=$2
    case "$previous" in
        enabled|enabled-runtime|linked|linked-runtime|alias)
            systemctl enable "$unit" >/dev/null
            ;;
        *)
            systemctl disable "$unit" >/dev/null 2>&1 || true
            ;;
    esac
}

restore_active_state() {
    local unit=$1 previous=$2
    if [[ "$previous" == active ]]; then
        systemctl start "$unit"
    else
        systemctl stop "$unit" >/dev/null 2>&1 || true
    fi
}

systemctl stop "$HOSTAPD_UNIT" >/dev/null 2>&1 || true
restore_file hostapd.existed "$BACKUP_DIR/hostapd-SoftAp0.conf" "$HOSTAPD_PATH"
restore_file network.existed "$BACKUP_DIR/20-SoftAp0.network" "$NETWORK_PATH"
systemctl daemon-reload

if [[ $(<"$BACKUP_DIR/networkd.active") == active ]]; then
    systemctl start "$NETWORKD_UNIT"
    networkctl reload
    networkctl reconfigure SoftAp0 || true
else
    systemctl stop "$NETWORKD_UNIT" >/dev/null 2>&1 || true
fi
restore_enabled_state "$NETWORKD_UNIT" "$(<"$BACKUP_DIR/networkd.enabled")"
restore_active_state "$HOSTAPD_UNIT" "$(<"$BACKUP_DIR/hostapd.active")"
restore_enabled_state "$HOSTAPD_UNIT" "$(<"$BACKUP_DIR/hostapd.enabled")"

printf 'Restored Board 1 network configuration from %s\n' "$BACKUP_DIR"
printf 'If SoftAp0 still has stale state, inspect it with: networkctl status SoftAp0\n'
