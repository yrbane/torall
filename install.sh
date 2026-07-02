#!/usr/bin/env bash
# Installe l'extension torall : helper privilégié + policy polkit + extension GNOME.
# Les parties système (helper, policy) nécessitent sudo ; l'extension est installée
# côté utilisateur. Rien n'est activé automatiquement.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/src" && pwd)"
UUID="torall@seb"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions/$UUID"

echo "==> Installation du helper et de la policy (sudo requis)"
sudo install -o root -g root -m 755 "$SRC/torall-helper" /usr/local/bin/torall-helper
sudo install -o root -g root -m 644 "$SRC/org.seb.torall.policy" \
    /usr/share/polkit-1/actions/org.seb.torall.policy

echo "==> Vérification du prérequis : utilisateur 'tor'"
if ! id tor >/dev/null 2>&1; then
    echo "   ! L'utilisateur 'tor' est absent. Installe le paquet 'tor' (pacman -S tor)"
    echo "     ou ajuste TORALL_TOR_UID dans le helper."
fi

echo "==> Installation de l'extension GNOME dans $EXT_DIR"
mkdir -p "$EXT_DIR"
cp "$SRC/extension/extension.js" "$SRC/extension/metadata.json" \
   "$SRC/extension/stylesheet.css" "$EXT_DIR/"

echo
echo "Terminé. Pour activer :"
echo "  1. Recharge GNOME Shell (Xorg : Alt+F2 puis 'r' ; Wayland : ferme/rouvre la session)"
echo "  2. gnome-extensions enable $UUID"
echo "  3. Clique l'icône dans la barre puis bascule « Router via Tor »"
