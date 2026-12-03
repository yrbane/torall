# Changelog

## 1.0.1 — 2026-12-03 · « CI verte »

- Tests : le nettoyage de `tests/helper.bats` n'utilise plus la forme
  `A && B || C`, refusée par le shellcheck de la CI (Ubuntu 24.04). Aucun
  changement fonctionnel par rapport à la 1.0.0.

## 1.0.0 — 2026-12-03 · « Zéro fuite »

Première version publiée : l'extension couvre toute la spec, et le routage est
désormais réellement étanche.

### Sécurité (helper)

- **Fuite DNS corrigée** : les requêtes DNS sont redirigées vers Tor *avant*
  l'exclusion du réseau local. Auparavant, un résolveur situé sur le LAN (la box)
  recevait les requêtes en clair.
- **Fail-closed complet** : une chaîne filtre rejette tout ce que Tor ne transporte
  pas — UDP hors DNS (QUIC, WebRTC, NTP…), ICMP, IPv6, et les connexions ouvertes
  avant l'activation. Seuls le loopback, le LAN et le Tor dédié restent autorisés.
- **Services `.onion` joignables** : la plage virtuelle `10.192.0.0/10` est
  redirigée vers Tor au lieu d'être traitée comme une adresse du LAN.
- **Jeu de règles atomique** dans une table unique `inet torall` : rejouable sans
  doublon (réparation après une panne de Tor).
- **Bootstrap fiable** : le journal Tor est vidé avant chaque lancement ; un
  « Bootstrapped 100% » d'une session précédente ne valide plus un démarrage raté.
- `start` détache les entrées/sorties de Tor : l'appelant n'attend plus
  indéfiniment.
- `SocksPort 0` : le Tor dédié n'entre plus en conflit avec un `tor.service` système.
- `stop` attend la fin effective de Tor ; les arguments surnuméraires sont refusés.

### Extension

- Entrée **« Vérifier la connexion »** : interroge `check.torproject.org` et
  notifie le verdict avec l'IP de sortie.
- En état d'erreur, actions **« Réparer »** et **« Désactiver »**.
- **Refus polkit** (pkexec annulé ou refusé) distingué d'une panne : notification,
  et l'interface se réaligne sur l'état réel.
- Correction : sous GNOME Shell récent, le passage en état d'erreur déclenchait un
  arrêt involontaire du routage (l'alignement de l'interrupteur était pris pour un
  clic).
- L'interrupteur est verrouillé pendant une action ; plus d'accès à l'indicateur
  après sa destruction.
- Le helper est appelé par son chemin absolu, celui qu'autorise la règle polkit.
- Version affichée dans le menu ; compatibilité **GNOME Shell 51**.

### Outillage

- `Makefile` : `make lint`, `make test`, `make e2e`, `make dist`.
- Tests d'intégration sur le **vrai nftables** dans un namespace réseau jetable,
  dont un test de fuite qui émet du trafic et vérifie où il aboutit.
- Tests unitaires de la logique de l'extension (`node --test`).
- Test E2E de l'extension dans un GNOME Shell headless isolé.
- CI GitHub Actions ; `uninstall.sh`.
