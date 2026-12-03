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
- **Réglages de Tor…** : ouvre la page de réglages dans le navigateur.

## Réglages de Tor

![Page de réglages : carte du trajet, itinéraire commenté et réglages documentés](docs/screenshots/settings.png)

Une page locale, servie à la demande, pour voir par où passent vos données et
régler Tor sans toucher à un fichier de configuration. Chaque réglage y est
expliqué : ce qu'il fait, ce qu'il coûte, et l'option Tor qu'il pilote.

- **Carte du trajet** : les trois relais du circuit sélectionné, cadrés sur la
  carte, avec pour chacun son pays, son nom, son adresse IP et ce qu'il sait de
  vous. La liste des circuits ouverts montre quels sites passent par lequel.
- **Changer d'adresse IP** en un clic (nouvelle identité Tor), et **vérifier** comment
  Internet vous voit.
- **Débit** en direct, reçu et envoyé.
- **Vitesse du chemin** : tester le temps de réponse du circuit en cours, ou
  chercher un chemin plus rapide (voir ci-dessous).

| Réglage | Effet | Option pilotée |
|---------|-------|----------------|
| Pays de sortie | Apparaître depuis les pays choisis (cliquables sur la carte, avec le nombre de relais de sortie disponibles par pays) | `ExitNodes` |
| Pays d'entrée | Choisir le pays du premier relais | `EntryNodes` |
| Pays à éviter | Écarter des pays de tout le circuit | `ExcludeNodes` |
| Exclusion stricte | Rendre cette exclusion absolue | `StrictNodes` |
| Renouvellement des circuits | Changer d'IP automatiquement, de 1 à 60 minutes | `MaxCircuitDirtiness` |
| Une adresse IP par destination | Empêcher deux sites de recouper vos visites | `IsolateDestAddr` |
| Accès au réseau local | Autoriser ou fermer le LAN (Wi-Fi public) | pare-feu nftables |
| Réseau restrictif | Ne passer que par les ports 80 et 443 | `ReachableAddresses` |
| Relais joignables en IPv6 | Laisser Tor joindre son relais d'entrée en IPv6 | `ClientUseIPv6` |
| Bourrage du trafic | Automatique, réduit ou désactivé | `ConnectionPadding` |

Les réglages s'appliquent à chaud (Tor recharge sa configuration, les nouvelles
connexions les utilisent aussitôt) et sont conservés dans
`~/.config/torall/settings.conf`. Routage inactif, ils se préparent quand même et
s'appliquent à l'activation.

**Le nombre de relais ne se règle pas** : Tor fixe la longueur des circuits à trois
et n'offre aucune option pour la changer. La page explique pourquoi.

### Chercher un chemin plus rapide

![Bloc « Vitesse du chemin » : quatre chemins mesurés, le plus rapide retenu](docs/screenshots/speed.png)

Tor tire ses relais au hasard, et tous les chemins ne se valent pas. La page
mesure le temps que met un site à répondre à travers le circuit en cours, puis,
sur demande, en cherche un meilleur : nouvelle identité, nouvelle mesure, jusqu'à
six fois. Elle garde aussitôt un chemin nettement plus rapide que celui de départ,
et se contente après trois essais d'un chemin proche du meilleur vu.

À savoir :

- Tor n'accepte qu'un changement d'identité toutes les dix secondes : une
  recherche complète prend environ une minute.
- Les connexions ouvertes ne sont pas coupées, mais les sites voient l'adresse IP
  changer à chaque essai.
- Tor ne permet pas de revenir à un circuit quitté : si aucun essai ne fait mieux,
  la recherche finit sur le dernier chemin tiré, et le dit.
- Le chemin trouvé sert jusqu'au prochain renouvellement des circuits (dix
  minutes par défaut).
- La mesure contacte `check.torproject.org`, deux fois par chemin.

### Sécurité de la page

- Le serveur n'écoute que sur `127.0.0.1`, sur un port libre, et son API exige un
  jeton aléatoire remis dans l'URL d'ouverture : ni une page web tierce ni un autre
  compte de la machine ne peuvent piloter Tor à travers lui. Il s'arrête seul après
  cinq minutes sans page ouverte.
- La page ne charge aucune ressource externe (carte du monde embarquée).
- Le fichier de réglages appartient à l'utilisateur, mais il est relu par le helper
  root : celui-ci n'accepte que des clés connues et des valeurs validées par des
  expressions strictes, et refuse de démarrer (plutôt que d'ignorer) si le fichier
  est invalide.
- Le port de contrôle de Tor (`127.0.0.1:9041`) est protégé par un cookie, dont une
  copie est remise au seul utilisateur qui a activé le routage.

## Prérequis

- GNOME Shell 45 à 51.
- `tor`, `nftables`, `polkit` — sur Arch : `pacman -S tor nftables polkit`.
- `python3` (bibliothèque standard seule) pour la page de réglages.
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
make test    # tests bats du helper, tests node de l'extension, tests Python de la page
make e2e     # cycle complet de l'extension dans un GNOME Shell headless isolé
make dist    # dist/torall@seb.shell-extension.zip
```

- `tests/helper.bats` : logique du helper, `tor` et `nft` remplacés par des stubs.
- `tests/nft-integration.bats` : le helper charge ses règles dans le **vrai
  nftables**, à l'intérieur d'un namespace réseau jetable (`unshare`) ; un test de
  fuite y émet du trafic et vérifie où il aboutit. Le pare-feu de la machine n'est
  jamais touché.
- `tests/logic.test.mjs` : logique pure de l'extension.
- `tests/ui/` : schéma des réglages, protocole du port de contrôle, mesure de
  vitesse et API HTTP de la page, face à un faux Tor ; vérifie aussi que le helper accepte tout ce que la
  page sait écrire.
- `tests/e2e.sh` : charge l'extension dans un GNOME Shell headless (HOME et bus
  D-Bus jetables, `pkexec` simulé) et déroule OFF → démarrage → ON → panne →
  réparer → OFF → refus polkit.

`bats` est cherché dans le `PATH`, sinon dans `./.bats/bin/bats`
(`git clone https://github.com/bats-core/bats-core .bats`).

## Structure

```
src/torall-helper           script privilégié (start|stop|status|reload)
src/org.seb.torall.policy   règle polkit
src/extension/              extension GNOME (extension.js, logic.js, metadata.json, stylesheet.css)
src/extension/ui/           page de réglages : serveur local (Python) et page statique
tools/build-world.mjs       régénère la carte du monde embarquée (Natural Earth)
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
- Pas de bridges ni de transports obfs4/Snowflake : torall ne contourne pas un
  réseau qui bloque Tor.
- Les pays des relais viennent de la base GeoIP livrée avec Tor : une estimation,
  pas une garantie.
- Le routage transparent masque l'adresse IP, pas l'empreinte des applications :
  pour naviguer anonymement, Tor Browser reste l'outil adapté.
