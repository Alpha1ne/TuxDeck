#!/bin/sh
# Creates TuxDeck's Python environment. Run as root by install.sh and by the .deb package.
# Usage: install-deps.sh [folder]   (default /opt/tuxdeck)
set -eu
DEST="${1:-/opt/tuxdeck}"

# Always start from a clean environment, so an upgrade never keeps stale or half-updated packages
# (for example after the system's Python was upgraded).
case "$DEST" in ""|/) echo "install-deps.sh: refusing to use '$DEST'" >&2; exit 1 ;; esac
rm -rf "$DEST/venv"
python3 -m venv "$DEST/venv"
# Prebuilt packages only: nothing downloaded here is allowed to run build code as root.
"$DEST/venv/bin/pip" install -q --disable-pip-version-check --only-binary=:all: -r "$DEST/requirements.txt"

# The country list has no prebuilt package. Build it as the unprivileged "nobody" user,
# then install the finished wheel as root. If anything fails, TuxDeck still works without countries.
if [ -f "$DEST/requirements-geo.txt" ]; then
    built=no
    reason="setpriv or the nobody user is missing"
    if command -v setpriv >/dev/null 2>&1 && id nobody >/dev/null 2>&1; then
        work="$(mktemp -d)"
        chown "$(id -u nobody):$(id -g nobody)" "$work"
        chmod 700 "$work"
        if setpriv --reuid="$(id -u nobody)" --regid="$(id -g nobody)" --clear-groups \
                env HOME="$work" TMPDIR="$work" \
                "$DEST/venv/bin/pip" wheel -q --disable-pip-version-check --no-cache-dir --no-deps \
                -w "$work" -r "$DEST/requirements-geo.txt" >"$work/build.log" 2>&1 \
           && "$DEST/venv/bin/pip" install -q --disable-pip-version-check --no-index --find-links "$work" geoip2fast >>"$work/build.log" 2>&1; then
            built=yes
        else
            reason="$(grep -v '^[[:space:]]*$' "$work/build.log" | tail -n 2 | tr '\n' ' ')"
        fi
        rm -rf "$work"
    fi
    [ "$built" = yes ] || echo "Note: the country lookup could not be installed ($reason). The dashboard works without it."
fi

# The service user must only be able to read the program, never change it.
chown -R root:root "$DEST"
chmod -R go-w,a+rX "$DEST"
