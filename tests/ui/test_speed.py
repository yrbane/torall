"""Tests de la mesure de vitesse et de la recherche d'un chemin plus rapide."""
import http.client
import json
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "extension" / "ui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import control  # noqa: E402
import server  # noqa: E402
import speed  # noqa: E402
from fake_tor import DEFAULT_INFO, FakeTor  # noqa: E402


class FakeSignals:
    """Tor réduit à ses signaux."""

    def __init__(self):
        self.signals = []

    def signal(self, name):
        self.signals.append(name)


class Clock:
    """Horloge simulée : dormir avance le temps, sans attendre."""

    def __init__(self):
        self.now = 0.0
        self.naps = []

    def sleep(self, seconds):
        self.naps.append(seconds)
        self.now += seconds

    def __call__(self):
        return self.now


def runner(latencies, tor=None, clock=None, describe=None):
    """Recherche dont chaque mesure rend la latence suivante, sur un circuit neuf."""
    feed = iter(latencies)
    count = iter(range(1, 1000))

    def measure():
        value = next(feed)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, dict):
            return value
        return {"ms": value, "circuit": str(next(count)), "ip": "171.25.0.3"}

    clock = clock or Clock()
    return speed.SpeedTest(
        tor or FakeSignals(), measure,
        describe or (lambda circuit: [{"cc": "se", "nick": "n" + circuit}]),
        sleep=clock.sleep, clock=clock)


class DecisionTest(unittest.TestCase):
    def test_clear_win_stops_at_once(self):
        self.assertTrue(speed.good_enough([1000, 650]))

    def test_slightly_better_is_not_enough_early(self):
        self.assertFalse(speed.good_enough([1000, 900]))

    def test_after_exploring_keeps_a_path_close_to_the_best_seen(self):
        self.assertFalse(speed.good_enough([1000, 800, 900]))
        self.assertTrue(speed.good_enough([1000, 800, 900, 850]))
        self.assertFalse(speed.good_enough([1000, 800, 900, 990]))


class SpeedTestTest(unittest.TestCase):
    def test_test_mode_measures_without_changing_path(self):
        tor = FakeSignals()
        job = runner([420], tor=tor)
        job.run("test")
        snap = job.snapshot()
        self.assertEqual(tor.signals, [])
        self.assertFalse(snap["running"])
        self.assertEqual(snap["outcome"], "measured")
        self.assertEqual(
            snap["trials"],
            [{"ms": 420, "ip": "171.25.0.3", "circuit": "1",
              "path": [{"cc": "se", "nick": "n1"}]}])

    def test_search_stops_on_a_clearly_faster_path(self):
        tor = FakeSignals()
        job = runner([1000, 950, 500, 100], tor=tor)
        job.run("search")
        snap = job.snapshot()
        self.assertEqual([t["ms"] for t in snap["trials"]], [1000, 950, 500])
        self.assertEqual(tor.signals, ["NEWNYM", "NEWNYM"])
        self.assertEqual(snap["outcome"], "faster")

    def test_search_gives_up_after_the_budget(self):
        tor = FakeSignals()
        job = runner([300] + [900 + i * 100 for i in range(speed.MAX_PATHS)],
                     tor=tor)
        job.run("search")
        snap = job.snapshot()
        self.assertEqual(len(snap["trials"]), speed.MAX_PATHS + 1)
        self.assertEqual(len(tor.signals), speed.MAX_PATHS)
        self.assertEqual(snap["outcome"], "not_faster")
        self.assertEqual(snap["limit"], speed.MAX_PATHS)

    def test_search_respects_tor_newnym_rate_limit(self):
        clock = Clock()
        stamps = []

        class Tor(FakeSignals):
            def signal(self, name):
                stamps.append(clock.now)

        runner([1000, 990, 980, 500], tor=Tor(), clock=clock).run("search")
        gaps = [b - a for a, b in zip(stamps, stamps[1:])]
        self.assertEqual(len(stamps), 3)
        self.assertTrue(all(gap >= speed.NEWNYM_GAP_S for gap in gaps), gaps)

    def test_search_waits_until_tor_really_switches_circuit(self):
        same = {"ms": 800, "circuit": "1", "ip": "1.1.1.1"}
        job = runner([{"ms": 1000, "circuit": "1", "ip": "1.1.1.1"}, same, same,
                      {"ms": 400, "circuit": "2", "ip": "2.2.2.2"}])
        job.run("search")
        snap = job.snapshot()
        self.assertEqual([t["circuit"] for t in snap["trials"]], ["1", "2"])
        self.assertEqual(snap["outcome"], "faster")

    def test_search_fails_when_tor_never_switches(self):
        same = {"ms": 1000, "circuit": "1", "ip": "1.1.1.1"}
        job = runner([same] * 10)
        job.run("search")
        snap = job.snapshot()
        self.assertEqual(snap["outcome"], "failed")
        self.assertIn("nouveau chemin", snap["error"])
        self.assertEqual(len(snap["trials"]), 1)

    def test_probe_failure_is_reported(self):
        job = runner([speed.ProbeError("La mesure a échoué.")])
        job.run("test")
        snap = job.snapshot()
        self.assertEqual(snap["outcome"], "failed")
        self.assertEqual(snap["error"], "La mesure a échoué.")
        self.assertFalse(snap["running"])

    def test_control_failure_is_reported(self):
        class Tor:
            def signal(self, name):
                raise control.ControlError("Tor injoignable")

        job = runner([1000, 500], tor=Tor())
        job.run("search")
        self.assertEqual(job.snapshot()["outcome"], "failed")

    def test_stop_keeps_the_current_path(self):
        tor = FakeSignals()
        job = runner([1000, 990, 980, 970], tor=tor)
        original = tor.signal

        def signal(name):
            original(name)
            job.stop()

        tor.signal = signal
        job.run("search")
        snap = job.snapshot()
        self.assertEqual(snap["outcome"], "stopped")
        self.assertEqual(len(snap["trials"]), 2)

    def test_start_refuses_a_second_run(self):
        gate = threading.Event()
        job = speed.SpeedTest(
            FakeSignals(),
            lambda: gate.wait(5) and {"ms": 1, "circuit": "1", "ip": ""},
            lambda circuit: [])
        self.assertTrue(job.start("test"))
        self.assertFalse(job.start("test"))
        self.assertTrue(job.snapshot()["running"])
        gate.set()
        job.join(5)
        self.assertFalse(job.snapshot()["running"])


class ProbeTest(unittest.TestCase):
    """Sonde réelle face à un serveur HTTP local et un faux Tor."""

    def setUp(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_GET(self):  # noqa: N802
                body = json.dumps({"IsTor": True, "IP": "171.25.0.3"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.web = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.port = self.web.server_address[1]
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def tor_with_streams(self, streams):
        fake = FakeTor(info={**DEFAULT_INFO, "stream-status": streams})
        self.addCleanup(fake.stop)
        cookie = Path(self.tmp.name) / "cookie"
        cookie.write_bytes(fake.cookie)
        tor = control.TorControl("127.0.0.1", fake.port, cookie)
        self.addCleanup(tor.close)
        return tor

    def connect(self, host, timeout):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)

    def test_probe_times_the_request_and_finds_its_circuit(self):
        tor = self.tor_with_streams(
            f"21 SUCCEEDED 7 example.org:443\n30 SUCCEEDED 11 127.0.0.1:{self.port}")
        result = speed.probe(tor, connect=self.connect)
        self.assertEqual(result["circuit"], "11")
        self.assertEqual(result["ip"], "171.25.0.3")
        self.assertIsInstance(result["ms"], int)
        self.assertGreaterEqual(result["ms"], 0)

    def test_probe_refuses_a_request_that_bypasses_tor(self):
        tor = self.tor_with_streams("21 SUCCEEDED 7 example.org:443")
        with self.assertRaises(speed.ProbeError) as caught:
            speed.probe(tor, connect=self.connect)
        self.assertIn("Tor", str(caught.exception))

    def test_probe_reports_an_unreachable_site(self):
        tor = self.tor_with_streams("")
        self.web.server_close()

        def refused(host, timeout):
            return http.client.HTTPConnection("127.0.0.1", 1, timeout=1)

        with self.assertRaises(speed.ProbeError):
            speed.probe(tor, connect=refused)

    def test_measure_keeps_the_best_sample(self):
        samples = iter([{"ms": 900, "circuit": "7", "ip": "a"},
                        {"ms": 400, "circuit": "7", "ip": "a"}])
        self.assertEqual(speed.measure(lambda: next(samples))["ms"], 400)


class SpeedApiTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeTor()
        self.addCleanup(self.fake.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tmp = Path(self.tmp.name)
        (tmp / "cookie").write_bytes(self.fake.cookie)
        helper = tmp / "helper"
        helper.write_text("#!/bin/sh\nexit 0\n")
        helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
        tor = control.TorControl("127.0.0.1", self.fake.port, tmp / "cookie")
        self.addCleanup(tor.close)
        self.app = server.App(tor, tmp / "settings.conf", [str(helper)], "9.9.9")
        self.app.speed = speed.SpeedTest(
            tor, lambda: {"ms": 420, "circuit": "7", "ip": "171.25.0.3"},
            self.app.path_of)
        self.httpd, url = server.create_server(self.app)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = url.split("/#")[0]

    def json(self, method, path, body=None):
        request = urllib.request.Request(
            self.base + path, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"X-Torall-Token": self.app.token})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_state_exposes_idle_speed_test(self):
        _, state = self.json("GET", "/api/state")
        self.assertEqual(state["speed"]["running"], False)
        self.assertEqual(state["speed"]["trials"], [])

    def test_test_run_reports_latency_and_route(self):
        status, _ = self.json("POST", "/api/speed", {"mode": "test"})
        self.assertEqual(status, 202)
        self.app.speed.join(5)
        _, state = self.json("GET", "/api/state")
        trial = state["speed"]["trials"][0]
        self.assertEqual(trial["ms"], 420)
        self.assertEqual([hop["cc"] for hop in trial["path"]], ["fr", "de", "se"])
        self.assertEqual(state["speed"]["outcome"], "measured")

    def test_unknown_mode_is_rejected(self):
        for body in ({"mode": "turbo"}, {}, None):
            status, data = self.json("POST", "/api/speed", body)
            self.assertEqual(status, 400, body)
            self.assertTrue(data["error"])

    def test_refused_while_tor_is_down(self):
        self.fake.stop()
        self.app.tor.close()
        status, data = self.json("POST", "/api/speed", {"mode": "test"})
        self.assertEqual(status, 409)
        self.assertIn("inactif", data["error"])

    def test_search_is_refused_with_one_circuit_per_destination(self):
        self.json("PUT", "/api/settings", {"isolate_destinations": True})
        status, data = self.json("POST", "/api/speed", {"mode": "search"})
        self.assertEqual(status, 409)
        self.assertIn("destination", data["error"])
        status, _ = self.json("POST", "/api/speed", {"mode": "test"})
        self.assertEqual(status, 202)
        self.app.speed.join(5)

    def test_stop_is_always_accepted(self):
        status, data = self.json("POST", "/api/speed/stop")
        self.assertEqual((status, data), (200, {"ok": True}))


if __name__ == "__main__":
    unittest.main()
