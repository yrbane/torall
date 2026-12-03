#!/usr/bin/env bash
# E2E : charge l'extension dans un GNOME Shell headless isolé (HOME, runtime dir
# et bus D-Bus jetables). pkexec est remplacé par un stub qui lance le vrai helper
# avec de faux tor/nft : aucune élévation, aucun effet sur le système.
# Déroule le cycle complet (OFF → démarrage → ON → panne → réparer → OFF → refus
# polkit → disable/enable), affiche l'état à chaque étape et dépose des captures
# d'écran dans dist/e2e/. Usage : make e2e
#
# Les scripts entre apostrophes sont développés par le shell de la session D-Bus.
# shellcheck disable=SC2016
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$REPO/dist/e2e"
W="$(mktemp -d)"
rm -rf "$OUT" && mkdir -p "$OUT"
mkdir -p "$W/home" "$W/run" "$W/bin" "$W/state"
chmod 700 "$W/run"

EXT="$W/home/.local/share/gnome-shell/extensions/torall@seb"
mkdir -p "$EXT" && cp -r "$REPO"/src/extension/. "$EXT/"

cat >"$W/bin/nft" <<'S'
#!/usr/bin/env bash
case "$1 $2" in
  "list table") [[ -f "$NFT_STATE" ]]; exit ;;
  "delete table") rm -f "$NFT_STATE"; exit 0 ;;
esac
[[ "$1" == "-f" ]] && { cat >/dev/null; touch "$NFT_STATE"; }
exit 0
S
cat >"$W/bin/faketor" <<'S'
#!/usr/bin/env bash
mkdir -p "$TORALL_DATA_DIR"
sleep 2
echo "Bootstrapped 100% (done)" >> "$TORALL_DATA_DIR/tor.log"
sleep 300 &
echo $! > "$TORALL_PIDFILE"
S
cat >"$W/bin/xdg-open" <<S
#!/usr/bin/env bash
echo "\$1" >> "$W/state/opened.log"
S
cat >"$W/bin/pkexec" <<S
#!/usr/bin/env bash
echo "\$*" >> "$W/state/pkexec.log"
[[ -f "$W/state/deny" ]] && exit 126
shift
export NFT_STATE="$W/state/nft" TORALL_NFT_BIN="$W/bin/nft" TORALL_TOR_BIN="$W/bin/faketor"
export TORALL_DATA_DIR="$W/state/data" TORALL_RUN_DIR="$W/state/run" TORALL_PIDFILE="$W/state/tor.pid"
export TORALL_TOR_UID="\$(id -un)" TORALL_BOOTSTRAP_TIMEOUT=6
exec "$REPO/src/torall-helper" "\$@"
S
chmod +x "$W"/bin/*

export HOME="$W/home" XDG_RUNTIME_DIR="$W/run" PATH="$W/bin:$PATH"
unset WAYLAND_DISPLAY DISPLAY XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME DBUS_SESSION_BUS_ADDRESS
export W OUT

dbus-run-session -- bash -c '
ev() { gdbus call --session -d org.gnome.Shell -o /org/gnome/Shell -m org.gnome.Shell.Eval "$1" 2>&1; }
state() { ev "Main.panel.statusArea.torall._state"; }
shot() {
    ev "Main.panel.statusArea.torall.menu.open()" >/dev/null; sleep 1
    gdbus call --session -d org.gnome.Shell.Screenshot -o /org/gnome/Shell/Screenshot \
        -m org.gnome.Shell.Screenshot.Screenshot false false "$OUT/$1.png" 2>&1 | head -1
}
gsettings set org.gnome.shell enabled-extensions "[\"torall@seb\"]"
gsettings set org.gnome.shell disable-user-extensions false
gsettings set org.gnome.shell welcome-dialog-last-shown-version "99"
gnome-shell --headless --unsafe-mode --virtual-monitor 1280x720 --wayland-display torall-e2e >"$OUT/shell.log" 2>&1 &
SHELL_PID=$!
for i in $(seq 1 40); do ev "1" 2>/dev/null | grep -q "true" && break; sleep 0.5; done
sleep 3
echo "version shell : $(gnome-shell --version)"
echo "extension     : $(gnome-extensions info torall@seb 2>&1 | grep -iE "state|état|error|erreur" | tr "\n" " ")"
ev "Main.overview.hide()" >/dev/null; sleep 1
echo "1 initial     : $(state)"
echo "  version menu: $(ev "Main.panel.statusArea.torall.menu._getMenuItems().at(-1).label.text")"
echo "  réparer vis.: $(ev "Main.panel.statusArea.torall._repairItem.visible")"
shot 1-off
ev "Main.panel.statusArea.torall._toggle.toggle()" >/dev/null; sleep 1
echo "2 bascule     : $(state)  (interrupteur sensible : $(ev "Main.panel.statusArea.torall._toggle.sensitive"))"
shot 2-starting
sleep 5
echo "3 après start : $(state)"
shot 3-on
kill "$(cat "$W/state/tor.pid")"; sleep 7
echo "4 tor tué     : $(state)  (réparer visible : $(ev "Main.panel.statusArea.torall._repairItem.visible"))"
shot 4-error
ev "Main.panel.statusArea.torall._repairItem.activate(null)" >/dev/null; sleep 6
echo "5 réparer     : $(state)"
ev "Main.panel.statusArea.torall._toggle.toggle()" >/dev/null; sleep 2
echo "6 bascule off : $(state)"
touch "$W/state/deny"
ev "Main.panel.statusArea.torall._toggle.toggle()" >/dev/null; sleep 2
echo "7 refus polkit: $(state)"
rm "$W/state/deny"
gnome-extensions disable torall@seb; sleep 1
echo "8 disable     : indicateur présent = $(ev "Main.panel.statusArea.torall !== undefined")"
gnome-extensions enable torall@seb; sleep 2
echo "9 ré-enable   : $(state)"
ev "Main.panel.statusArea.torall._openSettings()" >/dev/null
sleep 3
echo "10 réglages   : page ouverte = $(grep -c "^http://127.0.0.1:[0-9]*/#token=" "$W/state/opened.log" 2>/dev/null)"
pkill -f "$HOME/.local/share/gnome-shell/extensions/torall@seb/ui/server.py"
kill $SHELL_PID; wait $SHELL_PID 2>/dev/null
'
echo "--- appels pkexec : $(sort "$W/state/pkexec.log" | uniq -c | tr '\n' ';')"
echo "--- erreurs JS mentionnant torall :"
grep -iE 'torall|JS ERROR' "$OUT/shell.log" | head -15
echo "--- captures :"
ls -la "$OUT"/*.png 2>&1
pkill -f "$W/bin/faketor" 2>/dev/null
[[ -f "$W/state/tor.pid" ]] && kill "$(cat "$W/state/tor.pid")" 2>/dev/null
rm -rf "$W"
