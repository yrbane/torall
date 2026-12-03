#!/usr/bin/env bats
# Tests d'intégration : le helper charge son jeu de règles dans le VRAI nftables,
# mais à l'intérieur d'un namespace réseau jetable (unshare) — le pare-feu de la
# machine n'est jamais touché. Tor reste un stub.
#
# Les scripts passés à in_ns sont volontairement entre apostrophes : ils sont
# développés par le shell du namespace, pas par celui du test.
# shellcheck disable=SC2016

setup() {
    # root : namespace réseau seul ; sinon namespace utilisateur + réseau.
    if [[ "$(id -u)" -eq 0 ]]; then NS=(unshare -n); else NS=(unshare -rn); fi
    if ! "${NS[@]}" nft list ruleset >/dev/null 2>&1; then
        skip "namespace réseau ou nft indisponible"
    fi

    TESTDIR="$(mktemp -d)"
    export TORALL_DATA_DIR="$TESTDIR/data"
    export TORALL_RUN_DIR="$TESTDIR/run"
    export TORALL_PIDFILE="$TESTDIR/tor.pid"
    export TORALL_BOOTSTRAP_TIMEOUT=2
    export TORALL_TOR_UID="root" # root dans le namespace : pas de runuser

    cat >"$TESTDIR/tor" <<'STUB'
#!/usr/bin/env bash
mkdir -p "$TORALL_DATA_DIR"
echo "Bootstrapped 100% (done)" >> "$TORALL_DATA_DIR/tor.log"
sleep 30 &
echo $! > "$TORALL_PIDFILE"
STUB
    chmod +x "$TESTDIR/tor"
    export TORALL_TOR_BIN="$TESTDIR/tor"

    HELPER="${BATS_TEST_DIRNAME}/../src/torall-helper"
    export HELPER
}

teardown() {
    [[ -n "${TESTDIR:-}" ]] || return 0
    pkill -f "$TESTDIR/tor" 2>/dev/null || true
    rm -rf "$TESTDIR"
}

# Exécute un script shell dans le namespace jetable.
in_ns() {
    "${NS[@]}" bash -c "$1"
}

@test "nft réel : le jeu de règles est accepté et status passe à on" {
    run in_ns '"$HELPER" start && "$HELPER" status; rc=$?; kill "$(cat "$TORALL_PIDFILE")"; exit $rc'
    [ "$status" -eq 0 ]
    [[ "$output" == *on ]]
}

@test "nft réel : chaînes nat et filtre présentes avec les redirections" {
    run in_ns '"$HELPER" start >/dev/null 2>&1; nft list table inet torall; kill "$(cat "$TORALL_PIDFILE")"'
    [ "$status" -eq 0 ]
    [[ "$output" == *"type nat hook output"* ]]
    [[ "$output" == *"type filter hook output"* ]]
    [[ "$output" == *"redirect to :9040"* ]]
    [[ "$output" == *"redirect to :5353"* ]]
}

@test "nft réel : réparer (Tor mort puis start) ne duplique aucune règle" {
    run in_ns '
        "$HELPER" start >/dev/null 2>&1
        before="$(nft list table inet torall | wc -l)"
        kill "$(cat "$TORALL_PIDFILE")"
        "$HELPER" start >/dev/null 2>&1
        after="$(nft list table inet torall | wc -l)"
        kill "$(cat "$TORALL_PIDFILE")"
        [ "$before" -eq "$after" ]'
    [ "$status" -eq 0 ]
}

@test "nft réel : aucun paquet ne sort hors Tor (TCP, DNS, .onion, UDP)" {
    # Tor tourne sous un autre uid que la sonde, comme en production : un faux
    # runuser évite le changement d'utilisateur, impossible dans le namespace.
    mkdir "$TESTDIR/bin"
    printf '#!/usr/bin/env bash\nshift 3\nexec "$@"\n' >"$TESTDIR/bin/runuser"
    chmod +x "$TESTDIR/bin/runuser"
    export TORALL_TOR_UID="nobody"
    PROBE="${BATS_TEST_DIRNAME}/leak-probe.py"
    export PROBE
    PATH="$TESTDIR/bin:$PATH" run in_ns '
        ip link set lo up
        ip link add lan0 type veth peer name lan1
        ip addr add 192.168.1.50/24 dev lan0
        ip link set lan0 up
        ip link set lan1 up
        ip route add default via 192.168.1.1
        "$HELPER" start >/dev/null 2>&1 || exit 1
        python3 "$PROBE"
        kill "$(cat "$TORALL_PIDFILE")"'
    [ "$status" -eq 0 ]
    [[ "$output" == *"tcp_public_via_tor=yes"* ]]
    [[ "$output" == *"tcp_onion_via_tor=yes"* ]]
    [[ "$output" == *"dns_public_via_tor=yes"* ]]
    [[ "$output" == *"dns_lan_via_tor=yes"* ]]
    [[ "$output" == *"udp_public_blocked=yes"* ]]
    [[ "$output" == *"tcp_dns_lan_refused=yes"* ]]
}

@test "nft réel : réseau local fermé (allow_lan=0), seul DHCP reste autorisé" {
    echo 'allow_lan=0' >"$TESTDIR/settings.conf"
    export TORALL_SETTINGS="$TESTDIR/settings.conf"
    run in_ns '"$HELPER" start >/dev/null 2>&1 || exit 1; nft list table inet torall; kill "$(cat "$TORALL_PIDFILE")"'
    [ "$status" -eq 0 ]
    [[ "$output" == *"ip daddr @lan udp dport 67 accept"* ]]
    [[ "$output" != *"ip daddr @lan accept"* ]]
}

@test "nft réel : stop ne laisse aucune table torall" {
    run in_ns '"$HELPER" start >/dev/null 2>&1; "$HELPER" stop >/dev/null 2>&1; nft list ruleset'
    [ "$status" -eq 0 ]
    [[ "$output" != *torall* ]]
}

@test "nft réel : status renvoie off (code 2) après stop" {
    run in_ns '"$HELPER" start >/dev/null 2>&1; "$HELPER" stop >/dev/null 2>&1; "$HELPER" status'
    [ "$status" -eq 2 ]
}
