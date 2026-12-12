#!/usr/bin/env bash
# Builds tuxdeck_<version>_all.deb in the project folder.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=0.9.0
umask 022
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
chmod 755 "$ROOT"
mkdir -p "$ROOT/DEBIAN" "$ROOT/opt/tuxdeck/app" "$ROOT/opt/tuxdeck/static" "$ROOT/lib/systemd/system" "$ROOT/etc/pam.d" "$ROOT/usr/bin"
cp app/*.py "$ROOT/opt/tuxdeck/app/"
cp -r static/* "$ROOT/opt/tuxdeck/static/"
cp requirements.txt "$ROOT/opt/tuxdeck/"
cp tuxdeck.service tuxdeck-session.socket tuxdeck-session@.service tuxdeck-alerts.service tuxdeck-alerts.timer "$ROOT/lib/systemd/system/"
cp tuxdeck-alerts "$ROOT/usr/bin/tuxdeck-alerts"
cp pam/debian "$ROOT/etc/pam.d/tuxdeck"
chmod -R u=rwX,go=rX "$ROOT/opt" "$ROOT/lib" "$ROOT/etc" "$ROOT/usr"
chmod 755 "$ROOT/usr/bin/tuxdeck-alerts"
echo /etc/pam.d/tuxdeck > "$ROOT/DEBIAN/conffiles"

cat > "$ROOT/DEBIAN/control" <<CONTROL
Package: tuxdeck
Version: $VERSION
Architecture: all
Maintainer: Alpha1ne <Alpha1ne@users.noreply.github.com>
Depends: python3 (>= 3.9), python3-venv, openssl, libpam-runtime, iproute2, procps, adduser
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
python3 -m venv /opt/tuxdeck/venv
/opt/tuxdeck/venv/bin/pip install -q -r /opt/tuxdeck/requirements.txt
mkdir -p /etc/tuxdeck
if [ ! -f /etc/tuxdeck/key.pem ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$(hostname)" \
        -keyout /etc/tuxdeck/key.pem -out /etc/tuxdeck/cert.pem 2>/dev/null
fi
chown root:tuxdeck /etc/tuxdeck/key.pem
chmod 640 /etc/tuxdeck/key.pem
chmod 644 /etc/tuxdeck/cert.pem
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
    systemctl enable tuxdeck-session.socket
    systemctl restart tuxdeck-session.socket
    systemctl enable tuxdeck
    systemctl restart tuxdeck
fi
echo "TuxDeck installed. Open https://<server-ip>:9443"
POST

cat > "$ROOT/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
set -e
if [ "$1" = "remove" ] && [ -d /run/systemd/system ]; then
    systemctl disable --now tuxdeck tuxdeck-session.socket tuxdeck-alerts.timer || true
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
    rm -rf /etc/tuxdeck /var/lib/tuxdeck-alerts
    deluser --system tuxdeck >/dev/null 2>&1 || true
    deluser --system tuxdeck-alerts >/dev/null 2>&1 || true
fi
POSTRM
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/prerm" "$ROOT/DEBIAN/postrm"
dpkg-deb --root-owner-group --build "$ROOT" "tuxdeck_${VERSION}_all.deb"
