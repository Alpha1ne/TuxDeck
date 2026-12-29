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
id tuxdeck-history >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin tuxdeck-history
# Only members of this group may log in to the dashboard (checked by PAM).
getent group tuxdeck-users >/dev/null || groupadd --system tuxdeck-users
umask 022
mkdir -p "$DEST" "$CERTS"
# Stop the old version while its files are replaced (on a first install there is nothing to stop).
systemctl stop tuxdeck 2>/dev/null || true
# Replace the old program files completely, so nothing removed lingers. The Python environment is kept.
rm -rf "$DEST/app" "$DEST/static"
cp -r "$SRC/app" "$SRC/static" "$SRC/requirements.txt" "$SRC/requirements-geo.txt" "$SRC/packaging/install-deps.sh" "$DEST/"
find "$DEST" -name __pycache__ -type d -prune -exec rm -rf {} +
sh "$DEST/install-deps.sh" "$DEST"

if [ ! -f "$CERTS/key.pem" ]; then
    # Name the host and its addresses in the certificate, so browsers can check them.
    SAN="DNS:$(hostname)"
    for ip in $(hostname -I 2>/dev/null); do SAN="$SAN,IP:$ip"; done
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$(hostname)" \
        -addext "subjectAltName=$SAN" -keyout "$CERTS/key.pem" -out "$CERTS/cert.pem" 2>/dev/null \
    || openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$(hostname)" \
        -keyout "$CERTS/key.pem" -out "$CERTS/cert.pem" 2>/dev/null
fi
chown root:tuxdeck "$CERTS/key.pem"
chmod 640 "$CERTS/key.pem"
chmod 644 "$CERTS/cert.pem"

install -m 644 "$SRC/pam/$PAM_FILE" /etc/pam.d/tuxdeck
cp "$SRC/systemd/tuxdeck.service" "$SRC/systemd/tuxdeck-session.socket" "$SRC/systemd/tuxdeck-session@.service" \
   "$SRC/systemd/tuxdeck-alerts.service" "$SRC/systemd/tuxdeck-alerts.timer" "$SRC/systemd/tuxdeck-history.service" \
   "$SRC/systemd/tuxdeck-admin.socket" "$SRC/systemd/tuxdeck-admin@.service" "$SRC/systemd/tuxdeck-admin-restore.service" \
   "$SRC/systemd/tuxdeck-integrity@.service" "$SRC/systemd/tuxdeck-integrity.timer" /etc/systemd/system/
install -m 755 "$SRC/bin/tuxdeck-alerts" /usr/local/bin/tuxdeck-alerts
install -m 755 "$SRC/bin/tuxdeck-https" /usr/local/bin/tuxdeck-https
install -m 755 "$SRC/bin/tuxdeck-metrics" /usr/local/bin/tuxdeck-metrics
install -m 755 "$SRC/bin/tuxdeck-2fa" /usr/local/bin/tuxdeck-2fa
install -m 755 "$SRC/bin/tuxdeck-integrity" /usr/local/bin/tuxdeck-integrity
install -d -m 700 -o root -g root /etc/tuxdeck/2fa
systemctl daemon-reload
systemctl enable tuxdeck-session.socket
systemctl restart tuxdeck-session.socket
systemctl enable tuxdeck-admin.socket tuxdeck-admin-restore.service
systemctl restart tuxdeck-admin.socket
systemctl enable tuxdeck-history
systemctl enable --now tuxdeck-integrity.timer
systemctl start --no-block tuxdeck-integrity@scan.service  # save the first baseline now
systemctl restart tuxdeck-history
systemctl enable tuxdeck
systemctl restart tuxdeck
sleep 3
systemctl is-active --quiet tuxdeck || { echo "Service failed: journalctl -u tuxdeck"; exit 1; }

echo
echo "Installed. Open: https://$(hostname -I | awk '{print $1}'):9443"
echo "The browser warns about the self-signed certificate; that is expected."
echo "To be sure it is YOUR server, compare the SHA-256 fingerprint the browser shows with:"
echo "  $(openssl x509 -in "$CERTS/cert.pem" -noout -fingerprint -sha256)"
echo "To get alerts on Telegram or email, run: sudo tuxdeck-alerts setup"
echo "For Prometheus/Grafana numbers, run: sudo tuxdeck-metrics enable"
echo "Two-factor login is recommended: turn it on from the Security page after you log in."
echo "For a trusted HTTPS certificate with a free DuckDNS name, run: sudo tuxdeck-https setup"
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
    echo "Firewall is on. To allow your LAN: sudo ufw allow from <your-subnet> to any port 9443 proto tcp"
elif command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
    echo "Firewall is on. To allow access: sudo firewall-cmd --permanent --add-port=9443/tcp && sudo firewall-cmd --reload"
fi

# Administrators can also change things from the dashboard (start/stop services, firewall blocks, end processes,
# alert settings). Everyone else can only look. Asked, never assumed: sudo rights are the keys to the server.
offer_admin() {
    local name="$1" admin_group="" answer="${TUXDECK_ADMIN:-}"
    for g in sudo wheel admin; do getent group "$g" >/dev/null && { admin_group="$g"; break; }; done
    [ -n "$admin_group" ] || return 0
    if id -nG "$name" | tr ' ' '\n' | grep -qx "$admin_group"; then
        echo "'$name' is already an administrator ($admin_group), so the dashboard's change buttons will work."; return 0
    fi
    if [ -z "$answer" ]; then
        echo
        echo "Administrator rights let '$name' change things from the dashboard (services, firewall blocks, processes, alerts)"
        echo "and also run sudo on this server. Without them the account can only look."
        read -rp "Make '$name' an administrator ($admin_group group)? [y/N]: " answer </dev/tty
    fi
    if [[ "$answer" == [yY]* ]]; then
        usermod -aG "$admin_group" "$name" && echo "'$name' added to '$admin_group'. Log in again for it to take effect."
    else
        echo "'$name' can look but not change. Later: sudo usermod -aG $admin_group $name"
    fi
}

# The Docker page needs the docker group. That group equals root on the server, so it is asked about separately.
offer_docker() {
    local name="$1" answer="${TUXDECK_DOCKER:-}"
    getent group docker >/dev/null || return 0
    id -nG "$name" | tr ' ' '\n' | grep -qx docker && return 0
    if [ -z "$answer" ]; then
        read -rp "Let '$name' see Docker containers on the Docker page? Members of the docker group are effectively root. [y/N]: " answer </dev/tty
    fi
    [[ "$answer" == [yY]* ]] && usermod -aG docker "$name" && echo "'$name' added to the docker group."
    return 0
}

# Offer to set up a login user. Skipped when there is no terminal to ask on.
setup_user() {
    local name answer created=0
    echo
    read -rp "Dashboard username to create [deck, or 'skip']: " name </dev/tty
    name="${name:-deck}"
    [ "$name" = "skip" ] && return 0
    if id "$name" >/dev/null 2>&1; then
        if [ "$(id -u "$name")" -lt 1000 ]; then
            echo "'$name' is a system account. Nothing changed."; return 0
        fi
    else
        if ! [[ "$name" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
            echo "Use lowercase letters, digits, - or _. Nothing changed."; return 0
        fi
        useradd --create-home --shell /bin/bash "$name"
        created=1
    fi
    # Only members of tuxdeck-users can log in. Also let them read the system log.
    usermod -aG tuxdeck-users "$name"
    getent group systemd-journal >/dev/null && usermod -aG systemd-journal "$name"
    offer_admin "$name"
    offer_docker "$name"
    if [ "$created" -eq 0 ]; then
        read -rp "User '$name' already exists. Set a new password? [y/N]: " answer </dev/tty
        if ! [[ "$answer" == [yY] ]]; then
            echo "Added '$name' to tuxdeck-users. Password unchanged."
            echo "Log in to the dashboard as: $name"
            return 0
        fi
    fi
    # passwd hides what is typed, so the password never appears on screen or in history.
    passwd "$name" </dev/tty || echo "Password not set. Run: sudo passwd $name"
    echo "Log in to the dashboard as: $name"
}
if { true </dev/tty; } 2>/dev/null; then
    setup_user
else
    echo "No terminal: create a login user with 'sudo adduser <name>'."
fi
if [ -z "$(getent group tuxdeck-users | cut -d: -f4)" ]; then
    echo
    echo "IMPORTANT: nobody can log in yet. Only members of the group tuxdeck-users may."
    echo "Allow an existing account with:  sudo usermod -aG tuxdeck-users <username>"
fi
