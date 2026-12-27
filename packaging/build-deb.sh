#!/usr/bin/env bash
# Builds tuxdeck_<version>_all.deb in the project folder.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=0.21.0
umask 022
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
chmod 755 "$ROOT"
mkdir -p "$ROOT/DEBIAN" "$ROOT/opt/tuxdeck/app" "$ROOT/opt/tuxdeck/static" "$ROOT/lib/systemd/system" "$ROOT/etc/pam.d" "$ROOT/usr/bin"
cp app/*.py "$ROOT/opt/tuxdeck/app/"
cp -r static/* "$ROOT/opt/tuxdeck/static/"
cp requirements.txt requirements-geo.txt packaging/install-deps.sh "$ROOT/opt/tuxdeck/"
cp tuxdeck.service tuxdeck-session.socket tuxdeck-session@.service tuxdeck-alerts.service tuxdeck-alerts.timer tuxdeck-history.service \
   tuxdeck-admin.socket tuxdeck-admin@.service tuxdeck-admin-restore.service \
   "tuxdeck-integrity@.service" tuxdeck-integrity.timer "$ROOT/lib/systemd/system/"
cp tuxdeck-alerts "$ROOT/usr/bin/tuxdeck-alerts"
cp tuxdeck-https "$ROOT/usr/bin/tuxdeck-https"
cp tuxdeck-metrics "$ROOT/usr/bin/tuxdeck-metrics"
cp tuxdeck-2fa "$ROOT/usr/bin/tuxdeck-2fa"
cp tuxdeck-integrity "$ROOT/usr/bin/tuxdeck-integrity"
cp pam/debian "$ROOT/etc/pam.d/tuxdeck"
chmod -R u=rwX,go=rX "$ROOT/opt" "$ROOT/lib" "$ROOT/etc" "$ROOT/usr"
chmod 755 "$ROOT/usr/bin/tuxdeck-alerts" "$ROOT/usr/bin/tuxdeck-https" "$ROOT/usr/bin/tuxdeck-metrics" "$ROOT/usr/bin/tuxdeck-2fa" "$ROOT/usr/bin/tuxdeck-integrity"
echo /etc/pam.d/tuxdeck > "$ROOT/DEBIAN/conffiles"

cat > "$ROOT/DEBIAN/control" <<CONTROL
Package: tuxdeck
Version: $VERSION
Architecture: all
Maintainer: Alpha1ne <Alpha1ne@users.noreply.github.com>
Depends: python3 (>= 3.9), python3-venv, openssl, libpam-runtime, iproute2, procps, adduser, util-linux
Section: admin
Priority: optional
Description: Small Cockpit-style web dashboard for Linux servers
 Log in with a Linux account to view CPU, RAM, disk, services, security checks,
 a web terminal and warnings. Optional Telegram or email alerts.
 Installation downloads Python libraries from PyPI.
CONTROL

cat > "$ROOT/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
[ "$1" = "configure" ] || exit 0
umask 022
id tuxdeck >/dev/null 2>&1 || adduser --system --group --no-create-home tuxdeck
id tuxdeck-alerts >/dev/null 2>&1 || adduser --system --group --no-create-home tuxdeck-alerts
id tuxdeck-history >/dev/null 2>&1 || adduser --system --group --no-create-home tuxdeck-history
# Only members of this group may log in to the dashboard (checked by PAM).
getent group tuxdeck-users >/dev/null || addgroup --system tuxdeck-users
# Stop the old version while its Python environment is rebuilt (nothing to stop on a first install).
[ -d /run/systemd/system ] && systemctl stop tuxdeck 2>/dev/null || true
sh /opt/tuxdeck/install-deps.sh /opt/tuxdeck
mkdir -p /etc/tuxdeck
if [ ! -f /etc/tuxdeck/key.pem ]; then
    SAN="DNS:$(hostname)"
    for ip in $(hostname -I 2>/dev/null); do SAN="$SAN,IP:$ip"; done
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$(hostname)" \
        -addext "subjectAltName=$SAN" -keyout /etc/tuxdeck/key.pem -out /etc/tuxdeck/cert.pem 2>/dev/null \
    || openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$(hostname)" \
        -keyout /etc/tuxdeck/key.pem -out /etc/tuxdeck/cert.pem 2>/dev/null
fi
chown root:tuxdeck /etc/tuxdeck/key.pem
chmod 640 /etc/tuxdeck/key.pem
chmod 644 /etc/tuxdeck/cert.pem
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
    systemctl enable tuxdeck-session.socket
    systemctl restart tuxdeck-session.socket
    systemctl enable tuxdeck-admin.socket tuxdeck-admin-restore.service
    systemctl restart tuxdeck-admin.socket
    systemctl enable tuxdeck-history
    systemctl enable --now tuxdeck-integrity.timer
    systemctl start --no-block tuxdeck-integrity@scan.service || true
    systemctl restart tuxdeck-history
    systemctl enable tuxdeck
    systemctl restart tuxdeck
fi
echo "TuxDeck installed. Open https://<server-ip>:9443"
echo "Certificate: $(openssl x509 -in /etc/tuxdeck/cert.pem -noout -fingerprint -sha256)"
if [ -z "$(getent group tuxdeck-users | cut -d: -f4)" ]; then
    echo "IMPORTANT: nobody can log in yet. Allow an account with: sudo usermod -aG tuxdeck-users <username>"
fi
POST

cat > "$ROOT/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
set -e
if [ "$1" = "remove" ] && [ -d /run/systemd/system ]; then
    systemctl disable --now tuxdeck tuxdeck-session.socket tuxdeck-alerts.timer tuxdeck-integrity.timer tuxdeck-history tuxdeck-admin.socket tuxdeck-admin-restore.service || true
    nft delete table inet tuxdeck 2>/dev/null || true
fi
PRERM

cat > "$ROOT/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    rm -rf /opt/tuxdeck
    [ -d /run/systemd/system ] && systemctl daemon-reload || true
fi
if [ "$1" = "purge" ]; then
    rm -rf /etc/tuxdeck /var/lib/tuxdeck-alerts /var/lib/tuxdeck-history /var/lib/tuxdeck-admin /var/lib/tuxdeck-integrity
    deluser --system tuxdeck >/dev/null 2>&1 || true
    deluser --system tuxdeck-alerts >/dev/null 2>&1 || true
    deluser --system tuxdeck-history >/dev/null 2>&1 || true
    delgroup --system tuxdeck-users >/dev/null 2>&1 || true
fi
POSTRM
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/prerm" "$ROOT/DEBIAN/postrm"
dpkg-deb --root-owner-group --build "$ROOT" "tuxdeck_${VERSION}_all.deb"
