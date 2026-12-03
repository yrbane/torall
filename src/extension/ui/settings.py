"""Réglages de torall : schéma auto-documenté, validation, lecture et écriture.

Le schéma est la source unique de l'interface : chaque réglage y porte son
libellé, son explication, ses risques et l'option Tor qu'il pilote. Le fichier
produit (clé=valeur) est relu par torall-helper, qui le revalide de son côté.
"""
import os
import re
from pathlib import Path

COUNTRY_LIST_MAX = 50
_COUNTRY = re.compile(r"^[a-z]{2}$")

GROUPS = [
    {
        "id": "route",
        "title": "Trajet",
        "intro": "Par quels pays passent vos connexions. Tor choisit ses relais "
        "au hasard ; ces réglages restreignent ce hasard. Plus vous le "
        "restreignez, plus votre trafic se distingue de celui des autres.",
    },
    {
        "id": "identity",
        "title": "Identité",
        "intro": "À quelle fréquence vous changez d'adresse IP de sortie, et si "
        "tous les sites voient la même.",
    },
    {
        "id": "network",
        "title": "Réseau",
        "intro": "Ce que la machine a le droit de joindre hors de Tor, et comment "
        "Tor lui-même atteint son premier relais.",
    },
]

SCHEMA = [
    {
        "key": "exit_countries",
        "group": "route",
        "type": "countries",
        "default": [],
        "label": "Pays de sortie",
        "help": "Le dernier relais, celui dont les sites voient l'adresse IP, "
        "sera choisi dans ces pays. Utile pour apparaître depuis un pays "
        "précis. Vide : n'importe quel pays.",
        "caution": "Peu de relais dans un pays = connexions lentes ou impossibles, "
        "et un trafic plus facile à reconnaître. Choisissez plusieurs pays "
        "si possible.",
        "option": "ExitNodes",
    },
    {
        "key": "entry_countries",
        "group": "route",
        "type": "countries",
        "default": [],
        "label": "Pays d'entrée",
        "help": "Le premier relais (le « garde »), le seul qui voit votre "
        "véritable adresse IP, sera choisi dans ces pays. Vide : n'importe "
        "quel pays.",
        "caution": "Rarement utile. Tor garde volontairement le même relais "
        "d'entrée pendant des mois ; le contraindre réduit cette protection.",
        "option": "EntryNodes",
    },
    {
        "key": "exclude_countries",
        "group": "route",
        "type": "countries",
        "default": [],
        "label": "Pays à éviter",
        "help": "Aucun relais de ces pays ne sera utilisé, à aucune position du "
        "circuit.",
        "caution": "Par défaut, Tor peut encore y recourir s'il n'a pas d'autre "
        "choix. Activez « Exclusion stricte » pour l'interdire absolument.",
        "option": "ExcludeNodes",
    },
    {
        "key": "strict_nodes",
        "group": "route",
        "type": "bool",
        "default": False,
        "label": "Exclusion stricte",
        "help": "Les pays à éviter deviennent une interdiction absolue : Tor "
        "préfère échouer plutôt que de passer par eux.",
        "caution": "Peut rendre injoignables certains services .onion et, avec "
        "une liste d'exclusion longue, couper toute connexion.",
        "option": "StrictNodes",
    },
    {
        "key": "circuit_lifetime",
        "group": "identity",
        "type": "int",
        "default": 600,
        "min": 60,
        "max": 3600,
        "step": 30,
        "unit": "secondes",
        "label": "Renouvellement des circuits",
        "help": "Durée pendant laquelle un circuit accepte de nouvelles "
        "connexions. Passé ce délai, les connexions suivantes partent sur un "
        "nouveau circuit, donc avec une autre adresse IP de sortie. Les "
        "connexions déjà ouvertes ne sont pas coupées.",
        "caution": "Une valeur basse change d'IP plus souvent, mais charge "
        "davantage le réseau Tor et peut déclencher des CAPTCHA.",
        "option": "MaxCircuitDirtiness",
    },
    {
        "key": "isolate_destinations",
        "group": "identity",
        "type": "bool",
        "default": False,
        "label": "Une adresse IP par destination",
        "help": "Chaque site contacté passe par son propre circuit : deux sites "
        "différents ne voient pas la même adresse IP et ne peuvent pas "
        "recouper vos visites par ce biais.",
        "caution": "Beaucoup plus de circuits à construire : navigation plus "
        "lente, surtout sur les pages qui chargent des dizaines de domaines.",
        "option": "TransPort … IsolateDestAddr",
    },
    {
        "key": "allow_lan",
        "group": "network",
        "type": "bool",
        "default": True,
        "label": "Accès au réseau local",
        "help": "Laisse joindre directement les appareils de votre réseau : "
        "imprimante, NAS, interface de la box.",
        "caution": "Désactivé, seul le renouvellement d'adresse (DHCP) reste "
        "autorisé : à privilégier sur un Wi-Fi public, où le réseau local "
        "n'est pas de confiance.",
        "option": "pare-feu nftables",
    },
    {
        "key": "restricted_firewall",
        "group": "network",
        "type": "bool",
        "default": False,
        "label": "Réseau restrictif (ports 80 et 443)",
        "help": "Tor ne contacte que des relais écoutant sur les ports du Web. "
        "À activer derrière un pare-feu d'entreprise, d'hôtel ou d'université "
        "qui bloque les autres ports.",
        "caution": "Réduit le nombre de relais d'entrée utilisables.",
        "option": "ReachableAddresses",
    },
    {
        "key": "tor_ipv6",
        "group": "network",
        "type": "bool",
        "default": False,
        "label": "Relais joignables en IPv6",
        "help": "Autorise Tor à contacter son relais d'entrée en IPv6. Vos "
        "applications, elles, restent bloquées en IPv6 : seul Tor en profite.",
        "caution": "Sans effet si votre fournisseur d'accès ne propose pas "
        "l'IPv6.",
        "option": "ClientUseIPv6",
    },
    {
        "key": "padding",
        "group": "network",
        "type": "choice",
        "default": "auto",
        "choices": [
            {"value": "auto", "label": "Automatique"},
            {"value": "reduced", "label": "Réduit"},
            {"value": "off", "label": "Désactivé"},
        ],
        "label": "Bourrage du trafic",
        "help": "Tor envoie de faux paquets vers son relais d'entrée pour "
        "brouiller l'analyse du rythme de vos échanges. « Réduit » en envoie "
        "moins, pour les connexions limitées en données.",
        "caution": "Le désactiver économise un peu de bande passante au prix "
        "d'une protection moindre contre l'observation de votre ligne.",
        "option": "ConnectionPadding",
    },
]

BY_KEY = {entry["key"]: entry for entry in SCHEMA}


class InvalidSettings(ValueError):
    """Réglage refusé ; le message est destiné à l'utilisateur."""


def defaults():
    return {entry["key"]: _copy(entry["default"]) for entry in SCHEMA}


def _copy(value):
    return list(value) if isinstance(value, list) else value


def _validate_one(entry, value):
    label = entry["label"]
    kind = entry["type"]
    if kind == "countries":
        if not isinstance(value, list) or len(value) > COUNTRY_LIST_MAX:
            raise InvalidSettings(f"{label} : liste de pays invalide.")
        if not all(isinstance(cc, str) and _COUNTRY.match(cc) for cc in value):
            raise InvalidSettings(f"{label} : code pays invalide.")
        return sorted(set(value))
    if kind == "bool":
        if not isinstance(value, bool):
            raise InvalidSettings(f"{label} : valeur oui/non attendue.")
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidSettings(f"{label} : nombre entier attendu.")
        if not entry["min"] <= value <= entry["max"]:
            raise InvalidSettings(
                f"{label} : doit être entre {entry['min']} et {entry['max']} "
                f"{entry['unit']}."
            )
        return value
    if value not in [choice["value"] for choice in entry["choices"]]:
        raise InvalidSettings(f"{label} : choix inconnu.")
    return value


def validate(values):
    """Renvoie des réglages complets et normalisés, ou lève InvalidSettings."""
    if not isinstance(values, dict):
        raise InvalidSettings("Réglages illisibles.")
    unknown = set(values) - set(BY_KEY)
    if unknown:
        raise InvalidSettings(f"Réglage inconnu : {sorted(unknown)[0]}.")
    result = defaults()
    for key, value in values.items():
        result[key] = _validate_one(BY_KEY[key], value)
    overlap = set(result["exclude_countries"]) & (
        set(result["exit_countries"]) | set(result["entry_countries"])
    )
    if overlap:
        raise InvalidSettings(
            f"Le pays « {sorted(overlap)[0]} » est à la fois choisi et à éviter."
        )
    return result


def serialize(values):
    """Format clé=valeur relu par torall-helper."""
    lines = ["# Réglages torall — écrits par l'interface, relus par torall-helper"]
    for entry in SCHEMA:
        value = values[entry["key"]]
        if entry["type"] == "countries":
            text = ",".join(value)
        elif entry["type"] == "bool":
            text = "1" if value else "0"
        else:
            text = str(value)
        lines.append(f"{entry['key']}={text}")
    return "\n".join(lines) + "\n"


def parse(text):
    """Relit le format clé=valeur ; tolère l'absence de clés, pas les erreurs."""
    raw = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        entry = BY_KEY.get(key)
        if not sep or entry is None:
            raise InvalidSettings("Fichier de réglages illisible.")
        if entry["type"] == "countries":
            raw[key] = [cc for cc in value.split(",") if cc]
        elif entry["type"] == "bool":
            if value not in ("0", "1"):
                raise InvalidSettings("Fichier de réglages illisible.")
            raw[key] = value == "1"
        elif entry["type"] == "int":
            if not value.isdigit():
                raise InvalidSettings("Fichier de réglages illisible.")
            raw[key] = int(value)
        else:
            raw[key] = value
    return validate(raw)


def default_path():
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "torall" / "settings.conf"


def load(path):
    """Réglages enregistrés ; valeurs par défaut si absents ou corrompus."""
    try:
        return parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, InvalidSettings, UnicodeDecodeError):
        return defaults()


def save(path, values):
    """Écriture atomique (fichier temporaire puis renommage)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(serialize(values), encoding="utf-8")
    os.replace(tmp, path)
