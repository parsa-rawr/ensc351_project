#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
export LC_ALL=C
declare +x WIFI_PASSWORD WIFI_CONFIRM 2>/dev/null || true

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
HOSTAPD_PATH=/etc/hostapd/SoftAp0.conf
NETWORK_PATH=/etc/systemd/network/20-SoftAp0.network
HOSTAPD_UNIT=hostapd@SoftAp0.service
NETWORKD_UNIT=systemd-networkd.service
BACKUP_ROOT=/var/backups/circuitcheck-network
WIFI_PASSWORD=
WIFI_CONFIRM=
BACKUP_DIR=
APPLY_STARTED=false
HOSTAPD_TEMP=
NETWORK_TEMP=

die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

unit_state() {
    local state
    state=$(systemctl is-active "$1" 2>/dev/null) || state=inactive
    printf '%s' "$state"
}

enabled_state() {
    local state
    state=$(systemctl is-enabled "$1" 2>/dev/null) || state=disabled
    printf '%s' "$state"
}

ssh_route_device() {
    local remote=$1 route i
    local -a route_words
    route=$(ip -o route get "$remote" 2>/dev/null) || return 1
    read -r -a route_words <<< "$route"
    for ((i=0; i<${#route_words[@]}; i++)); do
        if [[ ${route_words[$i]} == dev && $((i + 1)) -lt ${#route_words[@]} ]]; then
            printf '%s' "${route_words[$((i + 1))]}"
            return 0
        fi
    done
    return 1
}

finish_install() {
    local status=$?
    trap - EXIT ERR
    rm -f -- "$HOSTAPD_TEMP" "$NETWORK_TEMP"
    if [[ $status -ne 0 && "$APPLY_STARTED" == true && -n "$BACKUP_DIR" ]]; then
        printf 'Installation failed; restoring backed-up files and service state.\n' >&2
        if ! "$SCRIPT_DIR/rollback_board1_network.sh" "$BACKUP_DIR"; then
            printf 'Automatic rollback failed. Run: sudo %q %q\n' \
                "$SCRIPT_DIR/rollback_board1_network.sh" "$BACKUP_DIR" >&2
        fi
    fi
    unset WIFI_PASSWORD WIFI_CONFIRM
    exit "$status"
}
trap finish_install EXIT

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    die "run with sudo from the BeagleY-AI; this script only changes SoftAp0 configuration"
fi
[[ -r /dev/tty ]] || die "an interactive terminal is required to prompt for the Wi-Fi password"

for command_name in systemctl networkctl systemd ip install cp mv mktemp date \
                    grep chmod mkdir sleep cat; do
    command -v "$command_name" >/dev/null 2>&1 || die "missing dependency: $command_name"
done
systemctl cat "$HOSTAPD_UNIT" >/dev/null 2>&1 || die "hostapd@SoftAp0.service is unavailable"
systemctl cat "$NETWORKD_UNIT" >/dev/null 2>&1 || die "systemd-networkd.service is unavailable"
command -v hostapd >/dev/null 2>&1 || die "hostapd is not installed"
[[ -r "$SCRIPT_DIR/hostapd-SoftAp0.conf.in" ]] || die "hostapd template is missing"
[[ -r "$SCRIPT_DIR/20-SoftAp0.network" ]] || die "systemd-networkd template is missing"
ip link show dev SoftAp0 >/dev/null 2>&1 || die "network interface SoftAp0 does not exist"

SYSTEMD_VERSION=$(systemd --version | { read -r version _; printf '%s' "$version"; })
[[ "$SYSTEMD_VERSION" =~ ^[0-9]+$ ]] || die "could not determine systemd version"
(( SYSTEMD_VERSION >= 249 )) || die "systemd 249 or newer is needed for DHCP pool and static lease settings"

SSH_REMOTE=
SSH_ROUTE_BEFORE=
if [[ -n ${SSH_CONNECTION:-} ]]; then
    read -r SSH_REMOTE _ _ _ <<< "$SSH_CONNECTION"
    [[ -n "$SSH_REMOTE" ]] || die "could not read the SSH client address"
    SSH_ROUTE_BEFORE=$(ssh_route_device "$SSH_REMOTE") \
        || die "could not determine the route to the SSH client"
    [[ "$SSH_ROUTE_BEFORE" != SoftAp0 ]] \
        || die "SSH is using SoftAp0; refusing to change that interface"
    printf 'SSH client route is via %s; the route will be checked again after installation.\n' \
        "$SSH_ROUTE_BEFORE"
else
    printf 'No SSH_CONNECTION was provided; run from the USB SSH session with SSH_CONNECTION preserved to enable the route safety check.\n'
fi

while true; do
    IFS= read -r -s -p 'Enter Wi-Fi passphrase (8–63 printable ASCII characters): ' \
        WIFI_PASSWORD </dev/tty
    printf '\n' >/dev/tty
    IFS= read -r -s -p 'Re-enter Wi-Fi passphrase: ' WIFI_CONFIRM </dev/tty
    printf '\n' >/dev/tty
    if [[ "$WIFI_PASSWORD" != "$WIFI_CONFIRM" ]]; then
        printf 'Passphrases did not match; try again.\n' >/dev/tty
        unset WIFI_PASSWORD WIFI_CONFIRM
        continue
    fi
    if ((${#WIFI_PASSWORD} < 8 || ${#WIFI_PASSWORD} > 63)) \
        || ! [[ "$WIFI_PASSWORD" =~ ^[[:print:]]+$ ]]; then
        printf 'Passphrase must contain 8–63 printable ASCII characters.\n' >/dev/tty
        unset WIFI_PASSWORD WIFI_CONFIRM
        continue
    fi
    break
done
unset WIFI_CONFIRM

mkdir -p -m 0700 "$BACKUP_ROOT"
BACKUP_DIR="$BACKUP_ROOT/$(date -u +%Y%m%dT%H%M%SZ)-$$"
mkdir -m 0700 "$BACKUP_DIR"
for source in "$HOSTAPD_PATH" "$NETWORK_PATH"; do
    if [[ -e "$source" || -L "$source" ]]; then
        if [[ "$source" == "$HOSTAPD_PATH" ]]; then
            printf 'yes\n' >"$BACKUP_DIR/hostapd.existed"
            cp -a -- "$source" "$BACKUP_DIR/hostapd-SoftAp0.conf"
        else
            printf 'yes\n' >"$BACKUP_DIR/network.existed"
            cp -a -- "$source" "$BACKUP_DIR/20-SoftAp0.network"
        fi
    elif [[ "$source" == "$HOSTAPD_PATH" ]]; then
        printf 'no\n' >"$BACKUP_DIR/hostapd.existed"
    else
        printf 'no\n' >"$BACKUP_DIR/network.existed"
    fi
done
printf '%s\n' "$(unit_state "$HOSTAPD_UNIT")" >"$BACKUP_DIR/hostapd.active"
printf '%s\n' "$(enabled_state "$HOSTAPD_UNIT")" >"$BACKUP_DIR/hostapd.enabled"
printf '%s\n' "$(unit_state "$NETWORKD_UNIT")" >"$BACKUP_DIR/networkd.active"
printf '%s\n' "$(enabled_state "$NETWORKD_UNIT")" >"$BACKUP_DIR/networkd.enabled"

mkdir -p /etc/hostapd /etc/systemd/network
HOSTAPD_TEMP=$(mktemp /etc/hostapd/.SoftAp0.conf.XXXXXX)
NETWORK_TEMP=$(mktemp /etc/systemd/network/.20-SoftAp0.network.XXXXXX)
placeholder_count=$(grep -Fc 'wpa_passphrase=__PROMPTED_WIFI_PASSWORD__' \
    "$SCRIPT_DIR/hostapd-SoftAp0.conf.in")
[[ "$placeholder_count" == 1 ]] || die "hostapd template must contain exactly one password placeholder"
while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ "$line" == 'wpa_passphrase=__PROMPTED_WIFI_PASSWORD__' ]]; then
        printf 'wpa_passphrase=%s\n' "$WIFI_PASSWORD"
    else
        printf '%s\n' "$line"
    fi
done <"$SCRIPT_DIR/hostapd-SoftAp0.conf.in" >"$HOSTAPD_TEMP"
cat "$SCRIPT_DIR/20-SoftAp0.network" >"$NETWORK_TEMP"
chmod 0600 "$HOSTAPD_TEMP"
chmod 0644 "$NETWORK_TEMP"
unset WIFI_PASSWORD

APPLY_STARTED=true
mv -f -- "$HOSTAPD_TEMP" "$HOSTAPD_PATH"
mv -f -- "$NETWORK_TEMP" "$NETWORK_PATH"
systemctl enable "$NETWORKD_UNIT" >/dev/null
if [[ $(unit_state "$NETWORKD_UNIT") == active ]]; then
    networkctl reload
    networkctl reconfigure SoftAp0
else
    systemctl start "$NETWORKD_UNIT"
    networkctl reconfigure SoftAp0
fi
systemctl enable --now "$HOSTAPD_UNIT"
sleep 2
systemctl is-active --quiet "$HOSTAPD_UNIT" || die "$HOSTAPD_UNIT did not become active"
ip -o -4 address show dev SoftAp0 | grep -Fq '192.168.50.1/24' \
    || die "SoftAp0 does not have 192.168.50.1/24 after reconfiguration"
if [[ -n "$SSH_REMOTE" ]]; then
    SSH_ROUTE_AFTER=$(ssh_route_device "$SSH_REMOTE") \
        || die "the route to the SSH client disappeared; rolling back"
    [[ "$SSH_ROUTE_AFTER" == "$SSH_ROUTE_BEFORE" ]] \
        || die "the SSH client route changed from $SSH_ROUTE_BEFORE to $SSH_ROUTE_AFTER; rolling back"
fi

APPLY_STARTED=false
rm -f -- "$HOSTAPD_TEMP" "$NETWORK_TEMP"
trap - EXIT ERR
unset WIFI_PASSWORD WIFI_CONFIRM
printf 'Board 1 network configuration installed. Backup: %s\n' "$BACKUP_DIR"
printf 'No reboot was performed. Verify with: %q\n' "$SCRIPT_DIR/verify_board1.sh"
printf 'Rollback with: sudo %q %q\n' "$SCRIPT_DIR/rollback_board1_network.sh" "$BACKUP_DIR"
