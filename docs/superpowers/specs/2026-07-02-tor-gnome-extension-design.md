# torall — Extension GNOME Shell : tout le trafic via Tor

**Date :** 2026-07-02
**Cible :** GNOME Shell 50.3 (format ESM, GNOME 45+), Arch Linux
**UUID :** `torall@seb`

## Objectif

Une extension GNOME Shell qui, en un clic depuis la barre supérieure, fait passer
**tout** le trafic réseau de l'ordinateur via Tor (routage transparent), avec une
icône dont la couleur reflète l'état courant.

## Décisions de conception

| Sujet | Choix retenu | Raison |
|-------|--------------|--------|
| Portée du routage | Transparent total (nftables + Tor TransPort/DNSPort) | Couvre 100 % du trafic TCP + DNS, aucune fuite. Le proxy SOCKS ne couvre que les applis compatibles. |
| Privilèges | polkit sans mot de passe pour le helper | Bascule fluide en un clic. Compromis assumé : accès session = contrôle Tor. |
| Démon Tor | Tor dédié géré par l'extension (torrc propre) | Autonome, ne perturbe pas un éventuel `tor.service` système. |
| Comportement en cas de panne | Fail-closed | Si Tor tombe alors que les règles sont posées, on bloque plutôt que de fuiter. |

## Architecture

Trois composants isolés, chacun testable indépendamment.

### 1. `extension.js` — l'indicateur UI
- `PanelMenu.Button` dans la barre supérieure.
- Icône symbolique dont la classe CSS change selon l'état → couleur.
- Menu : interrupteur marche/arrêt + libellé d'état + entrée « Vérifier la connexion ».
- Machine à états : `OFF → STARTING → ON → (STOPPING → OFF)` avec `ERROR` atteignable depuis STARTING/ON.
- Appelle le helper via `Gio.Subprocess` (`pkexec torall-helper start|stop|status`).
- Interroge `status` périodiquement (timer 5 s) pour détecter une panne de Tor et
  passer en ERROR (icône rouge).

### 2. `torall-helper` — le script privilégié (shell)
Interface CLI stricte, un seul argument :
- `start` : écrit le torrc dédié, lance `tor`, attend bootstrap 100 %, pose les règles nftables. Idempotent.
- `stop` : retire les règles nftables, arrête le Tor dédié. Restauration propre.
- `status` : `0` = actif et sain, `2` = inactif, `3` = erreur (règles posées mais Tor mort).

Détails :
- torrc : `TransPort 127.0.0.1:9040`, `DNSPort 127.0.0.1:5353`,
  `AutomapHostsOnResolve 1`, `VirtualAddrNetworkIPv4 10.192.0.0/10`,
  `DataDirectory` dédié sous `/var/lib/torall`.
- nftables : table `inet torall`, chaîne `output`. Redirige le TCP sortant vers 9040
  et l'UDP:53 vers 5353, **sauf** : loopback, réseaux privés/LAN, l'uid de Tor
  (évite la boucle), et le trafic déjà destiné à Tor.
- Validation stricte des arguments (whitelist `start|stop|status`), pas d'entrée
  utilisateur interpolée.

### 3. `org.seb.torall.policy` — règle polkit
Autorise l'utilisateur local actif à exécuter `torall-helper` via `pkexec` sans
mot de passe (`<allow_active>yes</allow_active>`).

## États de l'icône

| État | Couleur | Icône symbolique | Signification |
|------|---------|------------------|---------------|
| OFF | Gris | `security-low-symbolic` | Trafic direct, Tor inactif |
| STARTING | Jaune (pulsant) | `security-medium-symbolic` | Bootstrap Tor / pose des règles |
| ON | Vert | `security-high-symbolic` | Tout le trafic via Tor, vérifié |
| ERROR | Rouge | `dialog-warning-symbolic` | Tor mort / bootstrap échoué (fail-closed) |

Couleurs via classes CSS dans `stylesheet.css` appliquées sur `St.Icon`.

## Flux de données

**Activation :** clic ON → `pkexec torall-helper start` → (helper) torrc + `tor` +
attente bootstrap → règles nftables → sortie 0 → UI passe ON (vert). Pendant
l'attente : UI en STARTING (jaune).

**Vérification :** entrée menu « Vérifier » → requête vers `check.torproject.org`
via le sandbox/`Gio`, confirme `IsTor:true`. (Optionnel, non bloquant.)

**Panne détectée :** timer `status` renvoie 3 → UI passe ERROR (rouge), propose
« Réparer » (relance start) ou « Désactiver » (stop, restaure le trafic direct).

## Gestion d'erreurs

- Bootstrap Tor timeout (> 60 s) → helper retire les règles, sort en erreur, UI ERROR.
- `pkexec` refusé/annulé → UI reste OFF, notification.
- Fail-closed : au `stop`, on retire les règles **après** confirmation ; si le helper
  meurt, un `torall-helper stop` de secours restaure toujours l'état direct.

## Stratégie de test (TDD)

**Helper (bats/shell, isolable) :**
- Génération du torrc : contenu attendu, `DataDirectory` correct.
- Idempotence : `start` deux fois ne duplique pas les règles nft.
- Restauration : `start` puis `stop` → aucune règle `inet torall` résiduelle.
- Validation d'argument : entrée hors whitelist → sortie non-zéro, aucune action.
- `status` : codes de retour corrects selon présence règles + vivacité Tor.

Les tests nft s'exécutent dans un namespace réseau jetable (`ip netns`) pour ne pas
toucher au vrai pare-feu.

**UI :** test manuel (bascule, couleurs, réaction à une panne simulée en tuant Tor).

## Périmètre exclu (YAGNI)

- Pas de sélection de nœuds de sortie / pays.
- Pas de gestion des bridges/obfs4 (ajoutable plus tard dans le torrc).
- Pas de support IPv6 au premier jet (IPv6 bloqué en sortie pour éviter les fuites — fail-closed).
- Pas de préférences GUI ; configuration en dur raisonnable.

## Installation

Fichiers déployés :
- `~/.local/share/gnome-shell/extensions/torall@seb/` (extension.js, metadata.json, stylesheet.css)
- `torall-helper` → `/usr/local/bin/` (root:root, 755)
- `org.seb.torall.policy` → `/usr/share/polkit-1/actions/`

Un `install.sh` copie le helper et la policy (nécessite sudo une fois), et lie
l'extension. L'activation de l'extension et la première bascule restent manuelles.
