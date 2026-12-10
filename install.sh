#!/usr/bin/env bash
# Installs TuxDeck on Ubuntu/Debian or RHEL-family servers.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with: sudo ./install.sh"; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/opt/tuxdeck
CERTS=/etc/tuxdeck

if command -v apt-get >/dev/null; then
    apt-get update
    apt-get install -y python3 python3-venv openssl openssh-server
    SSH_UNIT=ssh
elif command -v dnf >/dev/null; then
    dnf install -y python3 openssl openssh-server
    SSH_UNIT=sshd
else
    echo "Unsupported distro (needs apt or dnf)."; exit 1
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "Python 3.9 or newer is needed."; exit 1; }
systemctl enable --now "$SSH_UNIT"

id tuxdeck >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin tuxdeck
umask 022
mkdir -p "$DEST" "$CERTS"
cp -r "$SRC/app" "$SRC/static" "$SRC/requirements.txt" "$DEST/"
chmod -R a+rX "$DEST"
python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q -r "$DEST/requirements.txt"

if [ ! -f "$CERTS/key.pem" ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$(hostname)" \
        -keyout "$CERTS/key.pem" -out "$CERTS/cert.pem" 2>/dev/null
fi
chown root:tuxdeck "$CERTS/key.pem"
chmod 640 "$CERTS/key.pem"
chmod 644 "$CERTS/cert.pem"

cp "$SRC/tuxdeck.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable tuxdeck
systemctl restart tuxdeck
sleep 3
systemctl is-active --quiet tuxdeck || { echo "Service failed: journalctl -u tuxdeck"; exit 1; }

echo
echo "Installed. Open: https://$(hostname -I | awk '{print $1}'):9443"
echo "The browser warns about the self-signed certificate; that is expected."
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
    echo "Firewall is on. To allow your LAN: sudo ufw allow from <your-subnet> to any port 9443 proto tcp"
elif command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
    echo "Firewall is on. To allow access: sudo firewall-cmd --permanent --add-port=9443/tcp && sudo firewall-cmd --reload"
fi
if ! sshd -T 2>/dev/null | grep -qx "passwordauthentication yes"; then
    echo "NOTE: SSH password login looks disabled; the dashboard login needs it for 127.0.0.1. See README."
fi
