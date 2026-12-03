"""Mesure de la vitesse du chemin Tor et recherche d'un chemin plus rapide.

Tor ne permet ni de choisir ses relais ni de revenir à un circuit abandonné : la
recherche avance donc par tirages. Elle mesure le chemin en cours, demande une
nouvelle identité, mesure le chemin suivant, et s'arrête dès qu'elle en tient un
bon. Les connexions déjà ouvertes ne sont pas coupées.
"""
import http.client
import json
import threading
import time

import control

PROBE_HOST = "check.torproject.org"
PROBE_PATH = "/api/ip"
SAMPLES = 2            # mesures par chemin ; la meilleure compte
MAX_PATHS = 6          # nouveaux chemins essayés au plus par recherche
MIN_EXPLORED = 3       # chemins à voir avant de se contenter d'un « presque meilleur »
CLEAR_WIN = 0.7        # nettement plus rapide que le départ : on garde tout de suite
NEAR_BEST = 1.1        # à 10 % du meilleur chemin vu : on garde
NEWNYM_GAP_S = 10.5    # Tor n'accepte qu'une nouvelle identité toutes les 10 s
SWITCH_WAITS_S = (1.5, 3, 3, 3)   # attentes avant de constater le changement de circuit


class ProbeError(Exception):
    """La mesure n'a pas abouti, ou ne passait pas par Tor."""


def _circuit_of(tor, peer, host):
    """Circuit qui transporte la connexion ouverte vers `peer`, sinon None."""
    targets = {f"{peer[0]}:{peer[1]}", f"{host}:{peer[1]}"}
    text = tor.getinfo(["stream-status"]).get("stream-status", "")
    for stream in control.parse_streams(text):
        if stream["target"] in targets and stream["circuit"] != "0":
            return stream["circuit"]
    return None


def probe(tor, host=PROBE_HOST, path=PROBE_PATH, timeout=20,
          connect=http.client.HTTPSConnection):
    """Chronomètre une requête et identifie le circuit qui l'a transportée.

    Le circuit est relevé pendant que la connexion est ouverte ; le temps de cette
    lecture n'est pas compté. Une requête que Tor ne voit pas passer est refusée :
    elle mesurerait la connexion directe.
    """
    conn = connect(host, timeout=timeout)
    try:
        began = time.monotonic()
        conn.connect()
        elapsed = time.monotonic() - began
        circuit = _circuit_of(tor, conn.sock.getpeername(), host)
        began = time.monotonic()
        conn.request("GET", path, headers={"User-Agent": "torall"})
        data = json.load(conn.getresponse())
        elapsed += time.monotonic() - began
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise ProbeError(f"Le site de mesure ne répond pas ({host}).") from error
    finally:
        conn.close()
    if circuit is None:
        raise ProbeError("La mesure ne passe pas par Tor : le routage est-il actif ?")
    return {"ms": round(elapsed * 1000), "circuit": circuit,
            "ip": str(data.get("IP", "")) if isinstance(data, dict) else ""}


def measure(sample, samples=SAMPLES):
    """Meilleure de plusieurs mesures : la première paie l'ouverture du circuit."""
    return min((sample() for _ in range(samples)), key=lambda trial: trial["ms"])


def good_enough(times):
    """Faut-il garder le dernier chemin mesuré ? `times` commence par le départ."""
    latest, earlier = times[-1], times[:-1]
    if latest <= CLEAR_WIN * times[0]:
        return True
    return len(earlier) >= MIN_EXPLORED and latest <= NEAR_BEST * min(earlier)


class SpeedTest:
    """Une mesure ou une recherche à la fois, suivie par instantanés."""

    def __init__(self, tor, measure, describe, sleep=time.sleep,
                 clock=time.monotonic):
        self._tor = tor
        self._measure = measure
        self._describe = describe
        self._sleep = sleep
        self._clock = clock
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._last_newnym = None
        self._state = {"running": False, "mode": None, "trials": [],
                       "outcome": None, "error": None, "limit": MAX_PATHS}

    def snapshot(self):
        with self._lock:
            return {**self._state, "trials": list(self._state["trials"])}

    def start(self, mode):
        """Lance en tâche de fond ; False si une mesure est déjà en cours."""
        with self._lock:
            if self._state["running"]:
                return False
            self._begin(mode)
            self._thread = threading.Thread(
                target=self._work, args=(mode,), daemon=True)
            self._thread.start()
        return True

    def run(self, mode):
        """Variante synchrone de start()."""
        with self._lock:
            self._begin(mode)
        self._work(mode)

    def stop(self):
        """Arrête la recherche au prochain chemin ; le chemin en cours est gardé."""
        self._stop.set()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def _begin(self, mode):
        self._stop.clear()
        self._state.update(running=True, mode=mode, trials=[], outcome=None,
                           error=None)

    def _work(self, mode):
        error = None
        try:
            outcome = self._search() if mode == "search" else self._test()
        except (ProbeError, control.ControlError) as failure:
            outcome, error = "failed", str(failure)
        with self._lock:
            self._state.update(running=False, outcome=outcome, error=error)

    def _record(self, trial):
        trial = {**trial, "path": self._describe(trial["circuit"])}
        with self._lock:
            self._state["trials"].append(trial)
        return trial

    def _test(self):
        self._record(self._measure())
        return "measured"

    def _search(self):
        times = [self._record(self._measure())["ms"]]
        seen = {self._state["trials"][0]["circuit"]}
        for _ in range(MAX_PATHS):
            self._wait_for_newnym()
            if self._stop.is_set():
                return "stopped"
            trial = self._record(self._next_path(seen))
            seen.add(trial["circuit"])
            times.append(trial["ms"])
            if good_enough(times):
                break
        return "faster" if times[-1] < times[0] else "not_faster"

    def _wait_for_newnym(self):
        while self._last_newnym is not None and not self._stop.is_set():
            remaining = self._last_newnym + NEWNYM_GAP_S - self._clock()
            if remaining <= 0:
                return
            self._sleep(min(0.5, remaining))

    def _next_path(self, seen):
        """Demande une nouvelle identité et mesure le chemin qui en résulte."""
        self._tor.signal("NEWNYM")
        self._last_newnym = self._clock()
        for wait in SWITCH_WAITS_S:
            self._sleep(wait)
            trial = self._measure()
            if trial["circuit"] not in seen:
                return trial
        raise ProbeError("Tor n'a pas fourni de nouveau chemin. Réessayez dans "
                         "un instant.")
