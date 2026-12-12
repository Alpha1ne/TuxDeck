#!/usr/bin/env bash
# Installs TuxDeck on Ubuntu/Debian or RHEL-family servers.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with: sudo ./install.sh"; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/opt/tuxdeck
CERTS=/etc/tuxdeck

if command -v apt-get >/dev/null; then
    apt-get update
    apt-get install -y python3 python3-venv openssl iproute2 procps
    PAM_FILE=debian
elif command -v dnf >/dev/null; then
    dnf install -y python3 openssl iproute procps-ng
    PAM_FILE=rhel
else
    echo "Unsupported distro (needs apt or dnf)."; exit 1
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "Python 3.9 or newer is needed."; exit 1; }

id tuxdeck >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin tuxdeck
id tuxdeck-alerts >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin tuxdeck-alerts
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

install -m 644 "$SRC/pam/$PAM_FILE" /etc/pam.d/tuxdeck
cp "$SRC/tuxdeck.service" "$SRC/tuxdeck-session.socket" "$SRC/tuxdeck-session@.service" \
   "$SRC/tuxdeck-alerts.service" "$SRC/tuxdeck-alerts.timer" /etc/systemd/system/
install -m 755 "$SRC/tuxdeck-alerts" /usr/local/bin/tuxdeck-alerts
systemctl daemon-reload
systemctl enable tuxdeck-session.socket
systemctl restart tuxdeck-session.socket
systemctl enable tuxdeck
systemctl restart tuxdeck
sleep 3
systemctl is-active --quiet tuxdeck || { echo "Service failed: journalctl -u tuxdeck"; exit 1; }

echo
echo "Installed. Open: https://$(hostname -I | awk '{print $1}'):9443"
echo "The browser warns about the self-signed certificate; that is expected."
echo "To get alerts on Telegram or email, run: sudo tuxdeck-alerts setup"
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
    echo "Firewall is on. To allow your LAN: sudo ufw allow from <your-subnet> to any port 9443 proto tcp"
elif command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
    echo "Firewall is on. To allow access: sudo firewall-cmd --permanent --add-port=9443/tcp && sudo firewall-cmd --reload"
fi

# Offer to set up a login user. Skipped when there is no terminal to ask on.
setup_user() {
    local name answer
    echo
    read -rp "Dashboard username to create [deck, or 'skip']: " name </dev/tty
    name="${name:-deck}"
    [ "$name" = "skip" ] && return 0
    if id "$name" >/dev/null 2>&1; then
        if [ "$(id -u "$name")" -lt 1000 ]; then
            echo "'$name' is a system account. Nothing changed."; return 0
        fi
        read -rp "User '$name' already exists. Set a new password? [y/N]: " answer </dev/tty
        [[ "$answer" == [yY] ]] || return 0
    else
        if ! [[ "$name" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
            echo "Use lowercase letters, digits, - or _. Nothing changed."; return 0
        fi
        useradd --create-home --shell /bin/bash "$name"
    fi
    getent group systemd-journal >/dev/null && usermod -aG systemd-journal "$name"
    # passwd hides what is typed, so the password never appears on screen or in history.
    passwd "$name" </dev/tty || echo "Password not set. Run: sudo passwd $name"
    echo "Log in to the dashboard as: $name"
}
if { true </dev/tty; } 2>/dev/null; then
    setup_user
else
    echo "No terminal: create a login user with 'sudo adduser <name>'."
fi
