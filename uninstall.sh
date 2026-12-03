#!/usr/bin/env bash
# Désinstalle torall : restaure le trafic direct, puis retire l'extension, le
# helper, la policy polkit et les données du Tor dédié.
set -euo pipefail

UUID="torall@seb"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions/$UUID"
HELPER="/usr/local/bin/torall-helper"

echo "==> Désactivation de l'extension"
gnome-extensions disable "$UUID" 2>/dev/null || true
rm -rf "$EXT_DIR" "${XDG_CONFIG_HOME:-$HOME/.config}/torall"

echo "==> Arrêt du routage et suppression des fichiers système (sudo requis)"
if [[ -x "$HELPER" ]]; then
    sudo "$HELPER" stop
fi
sudo rm -f "$HELPER" /usr/share/polkit-1/actions/org.seb.torall.policy
sudo rm -rf /var/lib/torall /run/torall

echo "Terminé : torall est désinstallé, le trafic est direct."
