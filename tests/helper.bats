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
    export TORALL_TOR_UID="$(id -un)"      # évite runuser/chown vers un autre user en test

    # Faux nft : journalise les appels dans un fichier, simule un état persistant.
    export NFT_STATE="$TESTDIR/nft_state"
    cat > "$TESTDIR/nft" <<'STUB'
#!/usr/bin/env bash
log="$NFT_STATE.log"; echo "$*" >> "$log"
case "$1 $2" in
  "list table") grep -q "created:$3 $4" "$NFT_STATE" 2>/dev/null && exit 0 || exit 1 ;;
  "delete table") sed -i "/created:$3 $4/d" "$NFT_STATE" 2>/dev/null || true; exit 0 ;;
esac
# `nft -f -` : lit la stdin ; on repère la table par son nom dans le flux.
if [[ "$1" == "-f" ]]; then
  content="$(cat)"
  [[ "$content" =~ table\ inet\ torall6 ]] && echo "created:inet torall6" >> "$NFT_STATE"
  [[ "$content" =~ table\ inet\ torall[^6] || "$content" =~ table\ inet\ torall$ ]] && echo "created:inet torall" >> "$NFT_STATE"
  # cas "table inet torall {" en début de flux
  echo "$content" | grep -q "table inet torall " && echo "created:inet torall" >> "$NFT_STATE"
fi
exit 0
STUB
    chmod +x "$TESTDIR/nft"
    export TORALL_NFT_BIN="$TESTDIR/nft"

    # Faux tor : écrit un pidfile et un log "Bootstrapped 100%".
    cat > "$TESTDIR/tor" <<'STUB'
#!/usr/bin/env bash
# -f <torrc> ; on lit le DataDirectory pour placer le log.
mkdir -p "$TORALL_DATA_DIR"
echo $$ > "$TORALL_PIDFILE"
echo "Bootstrapped 100% (done)" > "$TORALL_DATA_DIR/tor.log"
sleep 30 &   # reste vivant
echo $! > "$TORALL_PIDFILE"
STUB
    chmod +x "$TESTDIR/tor"
    export TORALL_TOR_BIN="$TESTDIR/tor"

    HELPER="${BATS_TEST_DIRNAME}/../src/torall-helper"
}

teardown() {
    [[ -f "$TORALL_PIDFILE" ]] && kill "$(cat "$TORALL_PIDFILE")" 2>/dev/null || true
    rm -rf "$TESTDIR"
}

@test "argument invalide : sortie non-zéro, aucune action" {
    run "$HELPER" bogus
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
}

@test "start pose les règles nftables (v4 et v6)" {
    "$HELPER" start
    grep -q "created:inet torall" "$NFT_STATE"
    grep -q "created:inet torall6" "$NFT_STATE"
}

@test "status après start renvoie on (code 0)" {
    "$HELPER" start
    run "$HELPER" status
    [ "$status" -eq 0 ]
    [ "$output" = "on" ]
}

@test "start est idempotent : pas de double pose de règles" {
    "$HELPER" start
    before="$(grep -c "created:inet torall$" "$NFT_STATE" || true)"
    "$HELPER" start
    after="$(grep -c "created:inet torall$" "$NFT_STATE" || true)"
    [ "$before" = "$after" ]
}

@test "stop retire toutes les règles torall" {
    "$HELPER" start
    "$HELPER" stop
    ! grep -q "created:inet torall" "$NFT_STATE"
    ! grep -q "created:inet torall6" "$NFT_STATE"
}

@test "status après stop renvoie off (code 2)" {
    "$HELPER" start
    "$HELPER" stop
    run "$HELPER" status
    [ "$status" -eq 2 ]
}

@test "échec bootstrap : règles retirées, code 3 (fail-closed)" {
    # tor stub qui ne bootstrappe jamais
    cat > "$TESTDIR/tor" <<'STUB'
#!/usr/bin/env bash
mkdir -p "$TORALL_DATA_DIR"
sleep 30 & echo $! > "$TORALL_PIDFILE"
STUB
    chmod +x "$TESTDIR/tor"
    run "$HELPER" start
    [ "$status" -eq 3 ]
    ! grep -q "created:inet torall" "$NFT_STATE"
}
