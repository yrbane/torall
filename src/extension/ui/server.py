#!/usr/bin/env python3
"""Interface de réglages de torall : petit serveur HTTP local.

Écoute uniquement sur 127.0.0.1, sur un port libre, et protège son API par un
jeton aléatoire remis dans l'URL d'ouverture : ni une page web tierce ni un autre
compte de la machine ne peuvent piloter Tor à travers lui. Il s'arrête de
lui-même quand plus aucune page ne l'interroge.
"""
import argparse
import hmac
import json
import os
import secrets
import shlex
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import control  # noqa: E402
import settings  # noqa: E402
import speed  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/world.json": ("world.json", "application/json"),
}
CHECK_URL = "https://check.torproject.org/api/ip"
IDLE_TIMEOUT_S = 300
EXIT_COUNTS_TTL_S = 6 * 3600
MAX_BODY = 16 * 1024
HELPER_DENIED = (126, 127)
# Circuits qui transportent le trafic de l'utilisateur. Depuis Tor 0.4.8, les
# circuits de sortie vont par paires « Conflux » partageant le même relais final.
EXIT_PURPOSES = ("GENERAL", "CONFLUX_LINKED", "CONFLUX_UNLINKED")


class App:
    """État et logique de l'interface, indépendants du transport HTTP."""

    def __init__(self, tor, settings_path, helper_cmd, version=""):
        self.tor = tor
        self.settings_path = settings_path
        self.helper_cmd = helper_cmd
        self.version = version
        self.token = secrets.token_urlsafe(24)
        self.last_seen = time.monotonic()
        self._exit_counts = None
        self._exit_counts_at = 0.0
        self._exit_counts_busy = False
        self._lock = threading.Lock()
        self.speed = speed.SpeedTest(
            tor, lambda: speed.measure(lambda: speed.probe(tor)), self.path_of)

    # --- lecture ---

    def state(self):
        saved = settings.load(self.settings_path)
        common = {"settings": saved, "ui_version": self.version,
                  "speed": self.speed.snapshot()}
        try:
            info = self.tor.getinfo(
                ["version", "status/bootstrap-phase", "traffic/read",
                 "traffic/written", "circuit-status", "stream-status"]
            )
        except control.ControlError:
            return {"running": False, **common}
        return {
            **common,
            "running": True,
            "tor_version": info.get("version", ""),
            "bootstrap": control.parse_bootstrap(
                info.get("status/bootstrap-phase", "")),
            "traffic": {
                "read": int(info.get("traffic/read", 0) or 0),
                "written": int(info.get("traffic/written", 0) or 0),
            },
            "circuits": self._circuits(
                info.get("circuit-status", ""), info.get("stream-status", "")),
        }

    def path_of(self, circuit_id):
        """Relais d'un circuit, tels que la page les affiche."""
        text = self.tor.getinfo(["circuit-status"]).get("circuit-status", "")
        for circuit in self._circuits(text, ""):
            if circuit["id"] == circuit_id:
                return circuit["path"]
        return []

    def _circuits(self, circuit_text, stream_text):
        targets = {}
        for stream in control.parse_streams(stream_text):
            targets.setdefault(stream["circuit"], []).append(stream["target"])
        built = [c for c in control.parse_circuits(circuit_text)
                 if c["status"] == "BUILT" and c["path"]]
        relays = self.tor.relays(
            sorted({hop["fp"] for c in built for hop in c["path"]}))
        result = []
        for circuit in built:
            attrs = circuit["attrs"]
            flags = attrs.get("BUILD_FLAGS", "").split(",")
            result.append({
                "id": circuit["id"],
                "purpose": attrs.get("PURPOSE", ""),
                "internal": "IS_INTERNAL" in flags
                or attrs.get("PURPOSE") not in EXIT_PURPOSES,
                "created": attrs.get("TIME_CREATED", ""),
                "targets": sorted(set(targets.get(circuit["id"], []))),
                "path": [
                    {
                        "fp": hop["fp"],
                        "nick": relays[hop["fp"]]["nick"] or hop["nick"],
                        "ip": relays[hop["fp"]]["ip"],
                        "cc": relays[hop["fp"]]["cc"],
                        "flags": relays[hop["fp"]]["flags"],
                    }
                    for hop in circuit["path"]
                ],
            })
        return result

    def exit_counts(self):
        """Relais de sortie par pays ; calculé en tâche de fond puis mis en cache."""
        with self._lock:
            fresh = (self._exit_counts is not None and
                     time.monotonic() - self._exit_counts_at < EXIT_COUNTS_TTL_S)
            if not fresh and not self._exit_counts_busy:
                self._exit_counts_busy = True
                threading.Thread(target=self._compute_exit_counts,
                                 daemon=True).start()
            return {"counts": self._exit_counts, "ready": fresh}

    def _compute_exit_counts(self):
        try:
            counts = self.tor.exit_counts()
        except control.ControlError:
            counts = None
        with self._lock:
            if counts:
                self._exit_counts = counts
                self._exit_counts_at = time.monotonic()
            self._exit_counts_busy = False

    def check(self):
        """Demande à check.torproject.org comment Internet nous voit."""
        try:
            request = urllib.request.Request(
                CHECK_URL, headers={"User-Agent": "torall"})
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.load(response)
            return {"ok": True, "is_tor": data.get("IsTor") is True,
                    "ip": str(data.get("IP", ""))}
        except (OSError, ValueError):
            return {"ok": False}

    # --- actions ---

    def new_identity(self):
        try:
            self.tor.signal("NEWNYM")
        except control.ControlError as error:
            return 503, {"error": str(error)}
        return 200, {"ok": True}

    def start_speed(self, body):
        """Lance une mesure (« test ») ou une recherche de chemin (« search »)."""
        mode = body.get("mode") if isinstance(body, dict) else None
        if mode not in ("test", "search"):
            return 400, {"error": "Mode de mesure inconnu."}
        try:
            info = self.tor.getinfo(["status/bootstrap-phase"])
        except control.ControlError:
            info = {}
        if control.parse_bootstrap(info.get("status/bootstrap-phase", "")) < 100:
            return 409, {"error": "Le routage est inactif : il n'y a pas de "
                                  "chemin Tor à mesurer."}
        if mode == "search" and settings.load(
                self.settings_path)["isolate_destinations"]:
            return 409, {"error": "Avec « Une adresse IP par destination », "
                                  "chaque site a son propre chemin : il n'y a "
                                  "pas un chemin unique à accélérer."}
        if not self.speed.start(mode):
            return 409, {"error": "Une mesure est déjà en cours."}
        return 202, {"ok": True}

    def stop_speed(self):
        self.speed.stop()
        return 200, {"ok": True}

    def save_settings(self, values):
        """Valide, enregistre, puis demande au helper d'appliquer à chaud."""
        try:
            clean = settings.validate(values)
        except settings.InvalidSettings as error:
            return 400, {"error": str(error)}
        settings.save(self.settings_path, clean)
        code = self._reload()
        if code == 0:
            try:
                self.tor.signal("NEWNYM")  # bascule vite sur de nouveaux circuits
            except control.ControlError:
                pass
            return 200, {"settings": clean, "applied": "now"}
        if code == 2:
            return 200, {"settings": clean, "applied": "next_start"}
        if code in HELPER_DENIED:
            message = ("Réglages enregistrés, mais l'autorisation de les "
                       "appliquer a été refusée.")
        else:
            message = ("Réglages enregistrés, mais Tor n'a pas pu les "
                       "appliquer. Désactivez puis réactivez le routage.")
        return 500, {"settings": clean, "error": message}

    def _reload(self):
        try:
            return subprocess.run(
                [*self.helper_cmd, "reload"], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=60, check=False).returncode
        except (OSError, subprocess.TimeoutExpired):
            return -1


def make_handler(app, allowed_hosts):
    class Handler(BaseHTTPRequestHandler):
        server_version = "torall-ui"

        def log_message(self, format, *args):  # noqa: A002
            pass  # silencieux : pas de journal des requêtes

        def _send(self, status, body, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, payload):
            self._send(status, json.dumps(payload).encode(),
                       "application/json")

        def _authorized(self):
            """Hôte attendu (anti DNS-rebinding) et jeton valide."""
            if self.headers.get("Host", "") not in allowed_hosts:
                return False
            token = self.headers.get("X-Torall-Token", "")
            return hmac.compare_digest(token.encode(), app.token.encode())

        def _api(self, method):
            if not self._authorized():
                self._json(403, {"error": "Accès refusé."})
                return
            app.last_seen = time.monotonic()
            route = (method, self.path)
            if route == ("GET", "/api/state"):
                self._json(200, app.state())
            elif route == ("GET", "/api/schema"):
                self._json(200, {"groups": settings.GROUPS,
                                 "settings": settings.SCHEMA})
            elif route == ("GET", "/api/countries"):
                self._json(200, app.exit_counts())
            elif route == ("GET", "/api/check"):
                self._json(200, app.check())
            elif route == ("GET", "/api/ping"):
                self._json(200, {"ok": True})
            elif route == ("POST", "/api/identity"):
                self._json(*app.new_identity())
            elif route == ("POST", "/api/speed"):
                self._json(*app.start_speed(self._body()))
            elif route == ("POST", "/api/speed/stop"):
                self._json(*app.stop_speed())
            elif route == ("PUT", "/api/settings"):
                self._json(*app.save_settings(self._body()))
            else:
                self._json(404, {"error": "Inconnu."})

        def _body(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_BODY:
                    return None
                return json.loads(self.rfile.read(length))
            except ValueError:
                return None

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/api/"):
                self._api("GET")
                return
            entry = STATIC_FILES.get(self.path.split("?", 1)[0])
            if entry is None:
                self._send(404, b"Introuvable", "text/plain; charset=utf-8")
                return
            self._send(200, (STATIC_DIR / entry[0]).read_bytes(), entry[1])

        def do_POST(self):  # noqa: N802
            self._api("POST")

        def do_PUT(self):  # noqa: N802
            self._api("PUT")

    return Handler


def create_server(app, port=0):
    """Serveur lié à 127.0.0.1 ; renvoie (serveur, URL d'ouverture avec jeton)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
    bound = server.server_address[1]
    hosts = {f"127.0.0.1:{bound}", f"localhost:{bound}"}
    server.RequestHandlerClass = make_handler(app, hosts)
    server.daemon_threads = True
    return server, f"http://127.0.0.1:{bound}/#token={app.token}"


# --- lancement ---

def state_file():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/torall-ui-{os.getuid()}"
    return Path(runtime) / "torall-ui.json"


def running_instance_url(path):
    """URL d'une instance déjà lancée et qui répond, sinon None."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        request = urllib.request.Request(
            f"http://127.0.0.1:{saved['port']}/api/ping",
            headers={"X-Torall-Token": saved["token"]})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=2) as response:
            if response.status == 200:
                return f"http://127.0.0.1:{saved['port']}/#token={saved['token']}"
    except (OSError, ValueError, KeyError):
        pass
    return None


def open_browser(url):
    subprocess.Popen(["xdg-open", url], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def read_version():
    try:
        metadata = json.loads(
            (STATIC_DIR.parent.parent / "metadata.json").read_text("utf-8"))
        return str(metadata.get("version-name", ""))
    except (OSError, ValueError):
        return ""


def watch_idle(app, server, path):
    while time.monotonic() - app.last_seen < IDLE_TIMEOUT_S:
        time.sleep(5)
    path.unlink(missing_ok=True)
    server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", action="store_true",
                        help="ouvre la page dans le navigateur")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    path = state_file()
    existing = running_instance_url(path)
    if existing:
        if args.open:
            open_browser(existing)
        print(existing, flush=True)
        return

    run_dir = os.environ.get("TORALL_RUN_DIR", "/run/torall")
    tor = control.TorControl(
        "127.0.0.1", int(os.environ.get("TORALL_CONTROL_PORT", "9041")),
        os.environ.get("TORALL_UI_COOKIE", f"{run_dir}/ui.cookie"))
    helper = shlex.split(os.environ.get(
        "TORALL_HELPER_CMD", "pkexec /usr/local/bin/torall-helper"))
    app = App(tor, settings.default_path(), helper, read_version())
    server, url = create_server(app, args.port)

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"port": server.server_address[1], "token": app.token,
                   "pid": os.getpid()}, handle)

    threading.Thread(target=watch_idle, args=(app, server, path),
                     daemon=True).start()
    print(url, flush=True)
    if args.open:
        open_browser(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
