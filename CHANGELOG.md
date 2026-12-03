# Changelog

## 1.2.0 — 2026-12-03 · « Chemin rapide »

Mesurer la vitesse du chemin Tor, et en chercher un plus rapide.

### Page de réglages

- Nouveau bloc **« Vitesse du chemin »**, sous l'itinéraire.
- **« Tester la vitesse »** : chronomètre la réponse d'un site
  (`check.torproject.org`) à travers le circuit en cours, sans rien changer.
- **« Chercher un chemin plus rapide »** : mesure le chemin en cours, demande une
  nouvelle identité, mesure le suivant, et recommence jusqu'à six fois. La
  recherche garde tout de suite un chemin nettement plus rapide que celui de
  départ (30 % de mieux) ; après trois essais, elle se contente d'un chemin à
  10 % du meilleur vu. Elle peut être arrêtée à tout moment.
- Chaque chemin mesuré est listé avec ses pays, son adresse de sortie et son
  temps de réponse ; en fin de recherche, la carte montre le chemin retenu.
- La page dit ce que la recherche coûte : dix secondes entre deux essais (limite
  de Tor), une adresse IP qui change à chaque essai, et un gain qui dure jusqu'au
  prochain renouvellement des circuits. Tor ne permettant pas de revenir à un
  circuit quitté, la recherche peut aussi finir sur un chemin plus lent : elle le
  dit.
- Une mesure que Tor ne voit pas passer est refusée, pour ne jamais présenter la
  vitesse de la connexion directe comme celle de Tor.
- Recherche indisponible avec « Une adresse IP par destination » : chaque site a
  alors son propre chemin.

### Outillage

- 23 nouveaux tests Python (règle de décision, recherche, sonde, API).

## 1.1.0 — 2026-12-03 · « Tableau de bord »

Une page locale pour voir le trajet de ses données et régler Tor.

### Page de réglages

- Nouvelle entrée de menu **« Réglages de Tor… »** : ouvre dans le navigateur une
  page servie par un petit serveur local (Python, bibliothèque standard seule),
  lancé à la demande et arrêté après cinq minutes d'inactivité.
- **Carte du trajet** : les relais du circuit sélectionné tracés sur une carte du
  monde embarquée, cadrée automatiquement, et un itinéraire qui dit pour chaque
  relais son pays, son nom, son IP et ce qu'il sait de vous.
- **Circuits ouverts** avec les destinations qui les empruntent, **débit** en direct,
  bouton **« Changer d'adresse IP »** (nouvelle identité) et vérification de la
  connexion.
- **Dix réglages documentés** : pays de sortie, d'entrée et à éviter, exclusion
  stricte, renouvellement des circuits, une IP par destination, accès au réseau
  local, réseau restrictif (80/443), relais en IPv6, bourrage du trafic. Chacun
  explique son effet, son coût et l'option Tor pilotée.
- Choix des pays de sortie au clic sur la carte, avec le **nombre de relais de
  sortie par pays** ; un pays sans relais ne peut pas être choisi.
- La page explique aussi ce qui ne se règle pas — le nombre de relais, fixé à trois
  par Tor — et pourquoi.
- API protégée par jeton, écoute sur `127.0.0.1` uniquement, aucune ressource
  externe.

### Helper

- Lecture de `~/.config/torall/settings.conf` : clés sur liste blanche, valeurs
  validées par expressions strictes, fichier lu sous l'identité de l'appelant. Un
  fichier invalide fait échouer l'action (code 4) au lieu d'être ignoré.
- Nouvelle action **`reload`** : applique les réglages à chaud (SIGHUP à Tor,
  règles rejouées).
- Port de contrôle de Tor sur `127.0.0.1:9041`, protégé par cookie ; une copie du
  cookie est remise à l'utilisateur appelant.
- Mode **réseau local fermé** : seul le DHCP reste autorisé hors de Tor.

### Extension

- Notification dédiée quand le démarrage échoue à cause de réglages invalides.

### Outillage

- 40 tests Python (schéma, protocole de contrôle, API HTTP face à un faux Tor),
  16 nouveaux tests bats dont la validation du torrc généré par le vrai `tor`.
- `install.sh` vérifie `python3` et installe la page avec l'extension.
- **Mise à jour** : relancer `./install.sh` (le helper change) puis rouvrir la
  session.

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
