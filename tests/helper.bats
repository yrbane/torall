#!/usr/bin/env bats
# Tests du torall-helper en isolation. Tor et nft sont remplacés par des stubs :
# on vérifie la logique (torrc, idempotence, restauration, codes de retour, validation)
# sans toucher au vrai pare-feu ni lancer Tor.

setup() {
    TESTDIR="$(mktemp -d)"
    export TORALL_DATA_DIR="$TESTDIR/data"
    export TORALL_RUN_DIR="$TESTDIR/run"
    export TORALL_TORRC="$TESTDIR/torrc"
    export TORALL_PIDFILE="$TESTDIR/tor.pid"
    export TORALL_BOOTSTRAP_TIMEOUT=2
    export TORALL_SETTINGS="$TESTDIR/settings.conf"
    TORALL_TOR_UID="$(id -un)" # évite runuser/chown vers un autre user en test
    export TORALL_TOR_UID

    # Faux nft : journalise les appels, mémorise le dernier jeu de règles chargé
    # et simule la présence de la table.
    export NFT_STATE="$TESTDIR/nft_state"
    cat >"$TESTDIR/nft" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$NFT_STATE.log"
case "$1 $2" in
  "list table") [[ -f "$NFT_STATE.table.$4" ]] ;  exit ;;
  "delete table") rm -f "$NFT_STATE.table.$4"; exit 0 ;;
esac
if [[ "$1" == "-f" ]]; then
  cat > "$NFT_STATE.ruleset"
  touch "$NFT_STATE.table.torall"
fi
exit 0
STUB
    chmod +x "$TESTDIR/nft"
    export TORALL_NFT_BIN="$TESTDIR/nft"

    # Faux tor : écrit un log "Bootstrapped 100%", un cookie de contrôle, et laisse
    # un processus vivant qui journalise les SIGHUP (rechargement de config).
    cat >"$TESTDIR/tor" <<'STUB'
#!/usr/bin/env bash
mkdir -p "$TORALL_DATA_DIR" "$TORALL_RUN_DIR"
echo "Bootstrapped 100% (done)" >> "$TORALL_DATA_DIR/tor.log"
echo "cookie-secret" > "$TORALL_RUN_DIR/control.cookie"
bash -c 'trap "echo hup >> \"$TORALL_DATA_DIR/hup.log\"" HUP; for _ in $(seq 150); do sleep 0.2; done' &
echo $! > "$TORALL_PIDFILE"
STUB
    chmod +x "$TESTDIR/tor"
    export TORALL_TOR_BIN="$TESTDIR/tor"

    HELPER="${BATS_TEST_DIRNAME}/../src/torall-helper"
    RULESET="$NFT_STATE.ruleset"
}

teardown() {
    if [[ -f "$TORALL_PIDFILE" ]]; then
        kill "$(cat "$TORALL_PIDFILE")" 2>/dev/null || true
    fi
    rm -rf "$TESTDIR"
}

# Remplace le faux tor par une variante qui ne bootstrappe jamais.
stub_tor_never_bootstraps() {
    cat >"$TESTDIR/tor" <<'STUB'
#!/usr/bin/env bash
mkdir -p "$TORALL_DATA_DIR"
sleep 30 & echo $! > "$TORALL_PIDFILE"
STUB
    chmod +x "$TESTDIR/tor"
}

# Numéro de la première ligne du jeu de règles contenant le motif.
rule_line() {
    grep -n -- "$1" "$RULESET" | head -1 | cut -d: -f1
}

@test "argument invalide : sortie non-zéro, aucune action" {
    run "$HELPER" bogus
    [ "$status" -eq 64 ]
    [ ! -f "$NFT_STATE.log" ]
}

@test "argument surnuméraire : refusé, aucune action" {
    run "$HELPER" start extra
    [ "$status" -eq 64 ]
    [ ! -f "$NFT_STATE.log" ]
}

@test "status sur système propre renvoie off (code 2)" {
    run "$HELPER" status
    [ "$status" -eq 2 ]
    [ "$output" = "off" ]
}

@test "start génère un torrc avec les bons ports" {
    run "$HELPER" start
    [ "$status" -eq 0 ]
    grep -q "TransPort 127.0.0.1:9040" "$TORALL_TORRC"
    grep -q "DNSPort 127.0.0.1:5353" "$TORALL_TORRC"
    grep -q "AutomapHostsOnResolve 1" "$TORALL_TORRC"
    grep -q "DataDirectory $TORALL_DATA_DIR/tor" "$TORALL_TORRC"
}

@test "start rend la main même si Tor reste vivant (stdio détachées)" {
    # Sans détachement, le Tor en arrière-plan garderait le tube ouvert et
    # l'appelant (l'extension) attendrait indéfiniment la fin de `start`.
    # shellcheck disable=SC2016
    run timeout 10 bash -c '"$0" start 2>&1 | cat' "$HELPER"
    [ "$status" -eq 0 ]
}

@test "start redirige TCP et DNS vers Tor" {
    "$HELPER" start
    grep -q "udp dport 53 redirect to :5353" "$RULESET"
    grep -q "meta l4proto tcp redirect to :9040" "$RULESET"
}

@test "DNS redirigé avant l'exclusion du LAN (pas de fuite vers le résolveur local)" {
    "$HELPER" start
    [ "$(rule_line 'udp dport 53 redirect')" -lt "$(rule_line 'ip daddr @lan return')" ]
}

@test "plage .onion (10.192.0.0/10) redirigée avant l'exclusion du LAN" {
    "$HELPER" start
    [ "$(rule_line 'ip daddr 10.192.0.0/10 meta l4proto tcp redirect')" -lt "$(rule_line 'ip daddr @lan return')" ]
}

@test "fail-closed : IPv6 et tout trafic non routable par Tor sont rejetés" {
    "$HELPER" start
    grep -q "meta nfproto ipv6 reject" "$RULESET"
    # La chaîne filtre se termine par un rejet inconditionnel.
    [ "$(grep -c '^ *reject$' "$RULESET")" -eq 1 ]
}

@test "le trafic du Tor dédié est exempté (pas de boucle)" {
    "$HELPER" start
    [ "$(grep -c "meta skuid $(id -u)" "$RULESET")" -eq 2 ]
}

@test "status après start renvoie on (code 0)" {
    "$HELPER" start
    run "$HELPER" status
    [ "$status" -eq 0 ]
    [ "$output" = "on" ]
}

@test "start est idempotent : pas de double pose de règles" {
    "$HELPER" start
    "$HELPER" start
    [ "$(grep -c '^-f' "$NFT_STATE.log")" -eq 1 ]
}

@test "le jeu de règles remplace la table de façon atomique (réparation sans doublon)" {
    "$HELPER" start
    grep -q "^delete table inet torall$" "$RULESET"
}

@test "status renvoie error (code 3) si Tor meurt alors que les règles sont posées" {
    "$HELPER" start
    kill "$(cat "$TORALL_PIDFILE")"
    run "$HELPER" status
    [ "$status" -eq 3 ]
    [ "$output" = "error" ]
}

@test "start répare : relance Tor quand les règles sont posées mais Tor mort" {
    "$HELPER" start
    kill "$(cat "$TORALL_PIDFILE")"
    "$HELPER" start
    run "$HELPER" status
    [ "$status" -eq 0 ]
}

@test "stop retire toutes les règles torall" {
    "$HELPER" start
    "$HELPER" stop
    [ ! -f "$NFT_STATE.table.torall" ]
}

@test "stop arrête le Tor dédié" {
    "$HELPER" start
    pid="$(cat "$TORALL_PIDFILE")"
    "$HELPER" stop
    run kill -0 "$pid"
    [ "$status" -ne 0 ]
    [ ! -f "$TORALL_PIDFILE" ]
}

@test "status après stop renvoie off (code 2)" {
    "$HELPER" start
    "$HELPER" stop
    run "$HELPER" status
    [ "$status" -eq 2 ]
}

@test "échec bootstrap : règles retirées, Tor arrêté, code 3" {
    stub_tor_never_bootstraps
    run "$HELPER" start
    [ "$status" -eq 3 ]
    [ ! -f "$NFT_STATE.table.torall" ]
    [ ! -f "$TORALL_PIDFILE" ]
}

@test "un ancien journal Tor ne fait pas croire à un bootstrap réussi" {
    mkdir -p "$TORALL_DATA_DIR"
    echo "Bootstrapped 100% (done)" >"$TORALL_DATA_DIR/tor.log"
    stub_tor_never_bootstraps
    run "$HELPER" start
    [ "$status" -eq 3 ]
}

# --- Réglages utilisateur (settings.conf) ---

@test "sans réglages : torrc par défaut, port de contrôle protégé par cookie" {
    "$HELPER" start
    grep -q "^ControlPort 127.0.0.1:9041$" "$TORALL_TORRC"
    grep -q "^CookieAuthentication 1$" "$TORALL_TORRC"
    grep -q "^TransPort 127.0.0.1:9040$" "$TORALL_TORRC"
    run grep -q "ExitNodes" "$TORALL_TORRC"
    [ "$status" -ne 0 ]
}

@test "réglages : pays de sortie, d'entrée et exclus" {
    printf 'exit_countries=de,nl\nentry_countries=fr\nexclude_countries=ru,cn\nstrict_nodes=1\n' >"$TORALL_SETTINGS"
    "$HELPER" start
    grep -q "^ExitNodes {de},{nl}$" "$TORALL_TORRC"
    grep -q "^EntryNodes {fr}$" "$TORALL_TORRC"
    grep -q "^ExcludeNodes {ru},{cn}$" "$TORALL_TORRC"
    grep -q "^StrictNodes 1$" "$TORALL_TORRC"
}

@test "réglages : durée de vie des circuits, isolation, pare-feu restrictif, bourrage, IPv6" {
    printf 'circuit_lifetime=120\nisolate_destinations=1\nrestricted_firewall=1\npadding=reduced\ntor_ipv6=1\n' >"$TORALL_SETTINGS"
    "$HELPER" start
    grep -q "^MaxCircuitDirtiness 120$" "$TORALL_TORRC"
    grep -q "^TransPort 127.0.0.1:9040 IsolateDestAddr$" "$TORALL_TORRC"
    grep -q "^ReachableAddresses \*:80,\*:443$" "$TORALL_TORRC"
    grep -q "^ReducedConnectionPadding 1$" "$TORALL_TORRC"
    grep -q "^ClientUseIPv6 1$" "$TORALL_TORRC"
}

@test "réglages : padding=off désactive le bourrage" {
    echo 'padding=off' >"$TORALL_SETTINGS"
    "$HELPER" start
    grep -q "^ConnectionPadding 0$" "$TORALL_TORRC"
}

@test "réglages : lignes vides et commentaires ignorés" {
    printf '# commentaire\n\nexit_countries=ch\n' >"$TORALL_SETTINGS"
    "$HELPER" start
    grep -q "^ExitNodes {ch}$" "$TORALL_TORRC"
}

@test "réglage invalide : refus (code 4), rien n'est lancé, valeur jamais affichée" {
    echo 'exit_countries=fr;SocksPort 0.0.0.0:9050' >"$TORALL_SETTINGS"
    run "$HELPER" start
    [ "$status" -eq 4 ]
    [[ "$output" != *SocksPort* ]]
    [ ! -f "$TORALL_PIDFILE" ]
    [ ! -f "$NFT_STATE.log" ]
}

@test "réglage invalide : clé inconnue, saut de ligne injecté, borne dépassée" {
    for bad in 'Bridge=1.2.3.4:443' 'circuit_lifetime=5' 'circuit_lifetime=99999' \
        'strict_nodes=2' 'padding=max' 'exit_countries=FR' 'exit_countries=fra' 'allow_lan='; do
        echo "$bad" >"$TORALL_SETTINGS"
        run "$HELPER" start
        [ "$status" -eq 4 ]
    done
}

@test "allow_lan=0 : le LAN n'est plus autorisé, sauf DHCP" {
    echo 'allow_lan=0' >"$TORALL_SETTINGS"
    "$HELPER" start
    run grep -q "ip daddr @lan accept" "$RULESET"
    [ "$status" -ne 0 ]
    grep -q "ip daddr @lan udp dport 67 accept" "$RULESET"
}

@test "allow_lan par défaut : LAN autorisé" {
    "$HELPER" start
    grep -q "ip daddr @lan accept" "$RULESET"
}

@test "start publie le cookie de contrôle pour l'interface (mode 600)" {
    "$HELPER" start
    [ "$(cat "$TORALL_RUN_DIR/ui.cookie")" = "cookie-secret" ]
    [ "$(stat -c %a "$TORALL_RUN_DIR/ui.cookie")" = "600" ]
}

@test "stop retire le cookie publié" {
    "$HELPER" start
    "$HELPER" stop
    [ ! -f "$TORALL_RUN_DIR/ui.cookie" ]
}

@test "reload inactif : code 2, rien n'est touché" {
    run "$HELPER" reload
    [ "$status" -eq 2 ]
    [ ! -f "$NFT_STATE.log" ]
}

@test "reload actif : torrc réécrit, Tor reçoit SIGHUP, règles rejouées" {
    "$HELPER" start
    echo 'exit_countries=se' >"$TORALL_SETTINGS"
    run "$HELPER" reload
    [ "$status" -eq 0 ]
    grep -q "^ExitNodes {se}$" "$TORALL_TORRC"
    sleep 0.5
    [ "$(grep -c hup "$TORALL_DATA_DIR/hup.log")" -eq 1 ]
    [ "$(grep -c '^-f' "$NFT_STATE.log")" -eq 2 ]
    run "$HELPER" status
    [ "$status" -eq 0 ]
}

@test "reload avec réglage invalide : code 4, configuration en place conservée" {
    echo 'exit_countries=de' >"$TORALL_SETTINGS"
    "$HELPER" start
    echo 'exit_countries=??' >"$TORALL_SETTINGS"
    run "$HELPER" reload
    [ "$status" -eq 4 ]
    grep -q "^ExitNodes {de}$" "$TORALL_TORRC"
    [ ! -f "$TORALL_DATA_DIR/hup.log" ]
}

@test "le vrai tor valide le torrc généré avec tous les réglages" {
    command -v tor >/dev/null || skip "tor absent"
    printf 'exit_countries=de,nl\nentry_countries=fr\nexclude_countries=ru\nstrict_nodes=1\ncircuit_lifetime=300\nisolate_destinations=1\nrestricted_firewall=1\npadding=reduced\ntor_ipv6=1\nallow_lan=0\n' >"$TORALL_SETTINGS"
    "$HELPER" start
    run tor --verify-config --hush -f "$TORALL_TORRC"
    [ "$status" -eq 0 ]
}
