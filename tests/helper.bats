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

    # Faux tor : écrit un log "Bootstrapped 100%" et laisse un processus vivant.
    cat >"$TESTDIR/tor" <<'STUB'
#!/usr/bin/env bash
mkdir -p "$TORALL_DATA_DIR"
echo "Bootstrapped 100% (done)" >> "$TORALL_DATA_DIR/tor.log"
sleep 30 &   # reste vivant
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
