#!/usr/bin/env bash
# Installe l'extension torall : helper privilégié + policy polkit + extension GNOME.
# Les parties système (helper, policy) nécessitent sudo ; l'extension est installée
# côté utilisateur. Rien n'est activé automatiquement.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/src" && pwd)"
UUID="torall@seb"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions/$UUID"

echo "==> Vérification des prérequis"
for bin in tor nft pkexec python3; do
    command -v "$bin" >/dev/null 2>&1 ||
        echo "   ! '$bin' est introuvable (Arch : pacman -S tor nftables polkit python)"
done
id tor >/dev/null 2>&1 ||
    echo "   ! L'utilisateur 'tor' est absent : installe le paquet 'tor'."

echo "==> Installation du helper et de la policy (sudo requis)"
sudo install -o root -g root -m 755 "$SRC/torall-helper" /usr/local/bin/torall-helper
sudo install -o root -g root -m 644 "$SRC/org.seb.torall.policy" \
    /usr/share/polkit-1/actions/org.seb.torall.policy

echo "==> Installation de l'extension GNOME dans $EXT_DIR"
rm -rf "$EXT_DIR"
mkdir -p "$EXT_DIR"
cp -r "$SRC"/extension/. "$EXT_DIR/"
find "$EXT_DIR" -name __pycache__ -prune -exec rm -rf {} +

echo
echo "Terminé. Pour activer :"
echo "  1. Recharge GNOME Shell (Xorg : Alt+F2 puis 'r' ; Wayland : ferme/rouvre la session)"
echo "  2. gnome-extensions enable $UUID"
echo "  3. Clique l'icône dans la barre puis bascule « Router via Tor »"
