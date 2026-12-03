"""Client minimal du port de contrôle de Tor (lecture des circuits, NEWNYM).

Seule la partie du protocole utile à l'interface est gérée. Les fonctions
parse_* sont pures, donc testables sans Tor.
"""
import re
import socket
import threading

BATCH = 400  # nombre de clés par GETINFO


class ControlError(Exception):
    """Tor injoignable, authentification refusée ou commande rejetée."""


def parse_reply(lines):
    """Découpe une réponse en (code, entrées).

    « 250-clé=valeur » donne une entrée ; « 250+clé= » ouvre un bloc de données
    terminé par « . » dont les lignes sont jointes à l'entrée.
    """
    entries = []
    code = None
    data = None
    for line in lines:
        if data is not None:
            if line == ".":
                entries[-1] += "\n".join(data)
                data = None
            else:
                data.append(line[1:] if line.startswith("..") else line)
            continue
        code, kind, rest = line[:3], line[3:4], line[4:]
        entries.append(rest)
        if kind == "+":
            data = []
    return code, entries


def parse_circuits(text):
    """Analyse la sortie de « GETINFO circuit-status »."""
    circuits = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        circuit = {"id": parts[0], "status": parts[1], "path": [], "attrs": {}}
        for part in parts[2:]:
            if part.startswith("$"):
                for hop in part.split(","):
                    match = re.match(r"\$([0-9A-Fa-f]{40})(?:[~=](.*))?$", hop)
                    if match:
                        circuit["path"].append(
                            {"fp": match.group(1), "nick": match.group(2) or ""}
                        )
            elif "=" in part:
                key, _, value = part.partition("=")
                circuit["attrs"][key] = value
        circuits.append(circuit)
    return circuits


def parse_streams(text):
    """Analyse « GETINFO stream-status » : flux -> circuit et destination."""
    streams = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4:
            streams.append(
                {"id": parts[0], "status": parts[1], "circuit": parts[2],
                 "target": parts[3]}
            )
    return streams


def parse_relay(text):
    """Extrait IP, nom et drapeaux d'une entrée de consensus (ns/id/…)."""
    relay = {"nick": "", "ip": "", "flags": []}
    for line in text.splitlines():
        parts = line.split()
        if line.startswith("r ") and len(parts) >= 7:
            relay["nick"] = parts[1]
            relay["ip"] = parts[6]
        elif line.startswith("s "):
            relay["flags"] = parts[1:]
    return relay


def parse_exit_ips(text):
    """Adresses des relais de sortie utilisables d'un consensus (ns/all)."""
    ips = []
    current = None
    for line in text.splitlines():
        if line.startswith("r "):
            parts = line.split()
            current = parts[6] if len(parts) >= 7 else None
        elif line.startswith("s ") and current:
            flags = line.split()[1:]
            if "Exit" in flags and "BadExit" not in flags and "Running" in flags:
                ips.append(current)
            current = None
    return ips


def parse_bootstrap(text):
    match = re.search(r"PROGRESS=(\d+)", text)
    return int(match.group(1)) if match else 0


class TorControl:
    """Connexion authentifiée par cookie, rouverte à la demande."""

    def __init__(self, host, port, cookie_path, timeout=10):
        self._address = (host, port)
        self._cookie_path = cookie_path
        self._timeout = timeout
        self._lock = threading.Lock()
        self._sock = None
        self._file = None
        self._relays = {}

    def close(self):
        with self._lock:
            self._close()

    def _close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._file = None

    def _connect(self):
        try:
            with open(self._cookie_path, "rb") as handle:
                cookie = handle.read()
            self._sock = socket.create_connection(self._address, self._timeout)
        except OSError as error:
            raise ControlError(f"Tor injoignable : {error}") from error
        self._file = self._sock.makefile("rwb")
        self._relays = {}
        code, _ = self._exchange(f"AUTHENTICATE {cookie.hex()}")
        if code != "250":
            self._close()
            raise ControlError("Authentification refusée par Tor.")

    def _exchange(self, command):
        self._file.write(command.encode() + b"\r\n")
        self._file.flush()
        lines = []
        in_data = False
        while True:
            raw = self._file.readline()
            if not raw:
                raise OSError("connexion fermée par Tor")
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            lines.append(line)
            if in_data:
                in_data = line != "."
            elif line[3:4] == "+":
                in_data = True
            elif line[3:4] == " ":
                return parse_reply(lines)

    def command(self, command):
        """Envoie une commande ; renvoie (code, entrées)."""
        with self._lock:
            try:
                if self._sock is None:
                    self._connect()
                return self._exchange(command)
            except OSError as error:
                self._close()
                raise ControlError(f"Tor injoignable : {error}") from error

    def getinfo(self, keys):
        """GETINFO sur plusieurs clés ; les clés inconnues sont ignorées."""
        keys = list(keys)
        result = {}
        for start in range(0, len(keys), BATCH):
            chunk = keys[start:start + BATCH]
            code, entries = self.command("GETINFO " + " ".join(chunk))
            if code != "250":
                if len(chunk) == 1:
                    continue
                for key in chunk:  # une clé fautive invalide tout le lot
                    result.update(self.getinfo([key]))
                continue
            for entry in entries:
                key, sep, value = entry.partition("=")
                if sep:
                    result[key] = value
        return result

    def signal(self, name):
        code, entries = self.command(f"SIGNAL {name}")
        if code != "250":
            raise ControlError(entries[0] if entries else "Signal refusé.")

    def countries(self, ips):
        """Pays (code ISO à deux lettres, ou « ?? ») de chaque adresse IP."""
        info = self.getinfo(f"ip-to-country/{ip}" for ip in ips)
        return {ip: info.get(f"ip-to-country/{ip}", "??") for ip in ips}

    def relays(self, fingerprints):
        """Détails des relais, mis en cache le temps de la connexion."""
        missing = [fp for fp in fingerprints if fp not in self._relays]
        if missing:
            info = self.getinfo(f"ns/id/{fp}" for fp in missing)
            found = {
                fp: parse_relay(info.get(f"ns/id/{fp}", "")) for fp in missing
            }
            ips = [relay["ip"] for relay in found.values() if relay["ip"]]
            countries = self.countries(ips) if ips else {}
            for fp, relay in found.items():
                relay["cc"] = countries.get(relay["ip"], "??")
                self._relays[fp] = relay
        return {fp: self._relays[fp] for fp in fingerprints}

    def exit_counts(self):
        """Nombre de relais de sortie utilisables par pays."""
        ips = parse_exit_ips(self.getinfo(["ns/all"]).get("ns/all", ""))
        counts = {}
        for country in self.countries(ips).values():
            counts[country] = counts.get(country, 0) + 1
        counts.pop("??", None)
        return counts
