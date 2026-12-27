#!/usr/bin/env bash
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with: sudo ./uninstall.sh"; exit 1; }
systemctl disable --now tuxdeck 2>/dev/null || true
systemctl disable --now tuxdeck-session.socket 2>/dev/null || true
systemctl disable --now tuxdeck-alerts.timer tuxdeck-integrity.timer 2>/dev/null || true
systemctl disable --now tuxdeck-history tuxdeck-admin.socket tuxdeck-admin-restore.service 2>/dev/null || true
# Take away the TuxDeck firewall blocks (its own nftables table; ufw rules are left for you to review).
nft delete table inet tuxdeck 2>/dev/null || true
rm -f /etc/systemd/system/tuxdeck.service /etc/systemd/system/tuxdeck-session.socket \
    /etc/systemd/system/tuxdeck-session@.service /etc/pam.d/tuxdeck \
    /etc/systemd/system/tuxdeck-alerts.service /etc/systemd/system/tuxdeck-alerts.timer /usr/local/bin/tuxdeck-alerts /usr/local/bin/tuxdeck-https /usr/local/bin/tuxdeck-metrics /usr/local/bin/tuxdeck-2fa /usr/local/bin/tuxdeck-integrity \
    /etc/systemd/system/tuxdeck-integrity@.service /etc/systemd/system/tuxdeck-integrity.timer \
    /etc/systemd/system/tuxdeck-history.service /etc/systemd/system/tuxdeck-admin.socket \
    /etc/systemd/system/tuxdeck-admin@.service /etc/systemd/system/tuxdeck-admin-restore.service
rm -rf /opt/tuxdeck /etc/tuxdeck /var/lib/tuxdeck-alerts /var/lib/tuxdeck-history /var/lib/tuxdeck-admin /var/lib/tuxdeck-integrity
userdel tuxdeck 2>/dev/null || true
userdel tuxdeck-alerts 2>/dev/null || true
userdel tuxdeck-history 2>/dev/null || true
groupdel tuxdeck-users 2>/dev/null || true
systemctl daemon-reload
echo "TuxDeck removed. System packages and firewall rules were left as they are. Any ufw rules marked tuxdeck-ban stay: list them with  sudo ufw status numbered"
