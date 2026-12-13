#!/usr/bin/env bash
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with: sudo ./uninstall.sh"; exit 1; }
systemctl disable --now tuxdeck 2>/dev/null || true
systemctl disable --now tuxdeck-session.socket 2>/dev/null || true
systemctl disable --now tuxdeck-alerts.timer 2>/dev/null || true
rm -f /etc/systemd/system/tuxdeck.service /etc/systemd/system/tuxdeck-session.socket \
    /etc/systemd/system/tuxdeck-session@.service /etc/pam.d/tuxdeck \
    /etc/systemd/system/tuxdeck-alerts.service /etc/systemd/system/tuxdeck-alerts.timer /usr/local/bin/tuxdeck-alerts
rm -rf /opt/tuxdeck /etc/tuxdeck /var/lib/tuxdeck-alerts
userdel tuxdeck 2>/dev/null || true
userdel tuxdeck-alerts 2>/dev/null || true
groupdel tuxdeck-users 2>/dev/null || true
systemctl daemon-reload
echo "TuxDeck removed. System packages and firewall rules were left as they are."
