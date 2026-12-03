# torall — tout le trafic via Tor (extension GNOME Shell)

[![CI](https://github.com/yrbane/torall/actions/workflows/ci.yml/badge.svg)](https://github.com/yrbane/torall/actions/workflows/ci.yml)

Bascule en un clic le routage **transparent** de tout le trafic réseau de la machine
via Tor, avec une icône dans la barre supérieure dont la couleur reflète l'état.

| Actif | Panne de Tor (trafic bloqué) |
|-------|------------------------------|
| ![Menu torall, routage actif](docs/screenshots/on.png) | ![Menu torall, état d'erreur](docs/screenshots/error.png) |

| Couleur | État |
|---------|------|
| ⚪ Gris | Inactif — trafic direct |
| 🟡 Jaune (pulsant) | Démarrage / bootstrap Tor |
| 🟢 Vert | Actif — tout le trafic routé via Tor |
| 🔴 Rouge | Erreur — Tor mort, trafic bloqué (*fail-closed*, aucune fuite) |

## Fonctionnement

- Un **Tor dédié** est lancé avec `TransPort`/`DNSPort` (torrc propre, sans
  `SocksPort` : il ne gêne pas un éventuel `tor.service` système).
- Des règles **nftables** (table `inet torall`) redirigent vers Tor tout le TCP
  sortant et toutes les requêtes DNS — y compris celles destinées à un résolveur du
  réseau local — ainsi que la plage virtuelle des services `.onion`.
- **Fail-closed** : tout ce que Tor ne sait pas transporter est rejeté plutôt que
  de sortir en clair — UDP hors DNS (QUIC, WebRTC, NTP…), ICMP, IPv6, connexions
  ouvertes avant l'activation. Si Tor tombe, plus rien ne sort et l'icône passe au
  rouge.
- Le **réseau local** (10/8, 172.16/12, 192.168/16, 169.254/16) reste joignable en
  direct : imprimante, NAS, box.
- L'élévation de privilèges passe par **polkit** (`pkexec`) sans mot de passe pour
  l'utilisateur de la session active — bascule fluide. Compromis assumé : qui a
  accès à la session contrôle le routage.

### Menu

- **Router via Tor** : l'interrupteur principal.
- **Vérifier la connexion** : interroge `check.torproject.org` et notifie le
  verdict avec l'IP de sortie.
- **Réparer** / **Désactiver** : proposés quand Tor est tombé — relancer Tor, ou
  revenir au trafic direct.

## Prérequis

- GNOME Shell 45 à 51.
- `tor`, `nftables`, `polkit` — sur Arch : `pacman -S tor nftables polkit`.
- Un utilisateur système `tor` (fourni par le paquet `tor`).

## Installation

```bash
./install.sh                          # helper + règle polkit (sudo), extension (utilisateur)
# recharger GNOME Shell (Wayland : fermer/rouvrir la session)
gnome-extensions enable torall@seb
```

Désinstallation (restaure d'abord le trafic direct) :

```bash
./uninstall.sh
```

En cas de pépin, `sudo torall-helper stop` retire toujours les règles et rend le
trafic direct.

## Développement

```bash
make lint    # shellcheck, shfmt, syntaxe JS et JSON
make test    # tests bats du helper + tests node de la logique de l'extension
make e2e     # cycle complet de l'extension dans un GNOME Shell headless isolé
make dist    # dist/torall@seb.shell-extension.zip
```

- `tests/helper.bats` : logique du helper, `tor` et `nft` remplacés par des stubs.
- `tests/nft-integration.bats` : le helper charge ses règles dans le **vrai
  nftables**, à l'intérieur d'un namespace réseau jetable (`unshare`) ; un test de
  fuite y émet du trafic et vérifie où il aboutit. Le pare-feu de la machine n'est
  jamais touché.
- `tests/logic.test.mjs` : logique pure de l'extension.
- `tests/e2e.sh` : charge l'extension dans un GNOME Shell headless (HOME et bus
  D-Bus jetables, `pkexec` simulé) et déroule OFF → démarrage → ON → panne →
  réparer → OFF → refus polkit.

`bats` est cherché dans le `PATH`, sinon dans `./.bats/bin/bats`
(`git clone https://github.com/bats-core/bats-core .bats`).

## Structure

```
src/torall-helper           script privilégié (start|stop|status)
src/org.seb.torall.policy   règle polkit
src/extension/              extension GNOME (extension.js, logic.js, metadata.json, stylesheet.css)
tests/                      tests bats, node et E2E
install.sh, uninstall.sh    déploiement
docs/superpowers/specs/     spec de conception
```

## Limites connues

- Seul le trafic émis par la machine est couvert : celui que la machine *relaie*
  (conteneurs en réseau bridge, machines virtuelles en NAT) n'est pas redirigé.
- Tor ne transporte que du TCP : visioconférence, jeux et autres usages UDP ne
  fonctionnent pas tant que le routage est actif (ils sont bloqués, pas divulgués).
- L'IPv6 est bloqué, pas routé via Tor.
- Le routage ne survit pas à un redémarrage : au boot, le trafic est direct tant
  que l'interrupteur n'a pas été réactivé.
- Pas de sélection de pays de sortie, de bridges/obfs4, ni d'interface de
  préférences.
- Le routage transparent masque l'adresse IP, pas l'empreinte des applications :
  pour naviguer anonymement, Tor Browser reste l'outil adapté.
