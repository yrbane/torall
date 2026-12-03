"""Tests de l'interface de réglages : schéma, port de contrôle, API HTTP."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "extension" / "ui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import control  # noqa: E402
import server  # noqa: E402
import settings  # noqa: E402
from fake_tor import FP_EXIT, FP_GUARD, FakeTor  # noqa: E402


class SettingsTest(unittest.TestCase):
    def test_defaults_are_valid_and_complete(self):
        self.assertEqual(settings.validate({}), settings.defaults())
        self.assertEqual(set(settings.defaults()),
                         {entry["key"] for entry in settings.SCHEMA})

    def test_every_setting_is_documented(self):
        groups = {group["id"] for group in settings.GROUPS}
        for entry in settings.SCHEMA:
            for field in ("label", "help", "caution", "option"):
                self.assertTrue(entry[field], f"{entry['key']}.{field}")
            self.assertIn(entry["group"], groups)

    def test_countries_are_normalized(self):
        clean = settings.validate({"exit_countries": ["nl", "de", "nl"]})
        self.assertEqual(clean["exit_countries"], ["de", "nl"])

    def test_rejects_bad_values(self):
        bad = [
            {"exit_countries": ["FR"]},
            {"exit_countries": ["fra"]},
            {"exit_countries": "fr"},
            {"exit_countries": ["fr} ExitNodes {ru"]},
            {"exit_countries": ["fr"] * 51},
            {"strict_nodes": 1},
            {"circuit_lifetime": 59},
            {"circuit_lifetime": 3601},
            {"circuit_lifetime": True},
            {"circuit_lifetime": "600"},
            {"padding": "max"},
            {"unknown": 1},
        ]
        for values in bad:
            with self.assertRaises(settings.InvalidSettings, msg=values):
                settings.validate(values)
        with self.assertRaises(settings.InvalidSettings):
            settings.validate(["exit_countries"])

    def test_rejects_country_both_chosen_and_excluded(self):
        with self.assertRaises(settings.InvalidSettings):
            settings.validate({"exit_countries": ["fr"],
                               "exclude_countries": ["fr"]})

    def test_serialize_parse_round_trip(self):
        values = settings.validate({
            "exit_countries": ["de", "nl"], "exclude_countries": ["ru"],
            "strict_nodes": True, "circuit_lifetime": 120,
            "isolate_destinations": True, "allow_lan": False,
            "padding": "reduced"})
        self.assertEqual(settings.parse(settings.serialize(values)), values)

    def test_serialized_format(self):
        text = settings.serialize(settings.validate(
            {"exit_countries": ["de", "nl"], "allow_lan": False}))
        self.assertIn("\nexit_countries=de,nl\n", text)
        self.assertIn("\nallow_lan=0\n", text)
        self.assertIn("\ncircuit_lifetime=600\n", text)

    def test_load_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.conf"
            self.assertEqual(settings.load(path), settings.defaults())
            path.write_text("n'importe quoi\n", encoding="utf-8")
            self.assertEqual(settings.load(path), settings.defaults())

    def test_save_then_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "settings.conf"
            values = settings.validate({"exit_countries": ["ch"]})
            settings.save(path, values)
            self.assertEqual(settings.load(path), values)


class ParserTest(unittest.TestCase):
    def test_parse_reply_with_data_block(self):
        code, entries = control.parse_reply(
            ["250-version=0.4.9", "250+circuit-status=", "1 BUILT", "2 BUILT",
             ".", "250 OK"])
        self.assertEqual(code, "250")
        self.assertEqual(entries,
                         ["version=0.4.9", "circuit-status=1 BUILT\n2 BUILT", "OK"])

    def test_parse_circuits(self):
        circuits = control.parse_circuits(
            f"7 BUILT ${FP_GUARD}~garde,${FP_EXIT}=sortie PURPOSE=GENERAL\n"
            "10 LAUNCHED PURPOSE=GENERAL\n")
        self.assertEqual(circuits[0]["id"], "7")
        self.assertEqual(circuits[0]["path"],
                         [{"fp": FP_GUARD, "nick": "garde"},
                          {"fp": FP_EXIT, "nick": "sortie"}])
        self.assertEqual(circuits[0]["attrs"]["PURPOSE"], "GENERAL")
        self.assertEqual(circuits[1]["path"], [])

    def test_parse_streams(self):
        streams = control.parse_streams("21 SUCCEEDED 7 example.org:443\n\n")
        self.assertEqual(streams, [{"id": "21", "status": "SUCCEEDED",
                                    "circuit": "7", "target": "example.org:443"}])

    def test_parse_relay(self):
        relay = control.parse_relay(
            "r nom AAAA BBBB 2026-12-03 09:00:00 1.2.3.4 9001 0\ns Exit Fast")
        self.assertEqual(relay, {"nick": "nom", "ip": "1.2.3.4",
                                 "flags": ["Exit", "Fast"]})
        self.assertEqual(control.parse_relay("")["ip"], "")

    def test_parse_bootstrap(self):
        self.assertEqual(control.parse_bootstrap(
            "NOTICE BOOTSTRAP PROGRESS=85 TAG=ap_conn"), 85)
        self.assertEqual(control.parse_bootstrap(""), 0)


class ControlTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeTor()
        self.addCleanup(self.fake.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cookie = Path(self.tmp.name) / "cookie"
        self.cookie.write_bytes(self.fake.cookie)
        self.tor = control.TorControl("127.0.0.1", self.fake.port, self.cookie)
        self.addCleanup(self.tor.close)

    def test_getinfo_single_and_multiline(self):
        info = self.tor.getinfo(["version", "stream-status"])
        self.assertEqual(info["version"], "0.4.9.17")
        self.assertEqual(len(info["stream-status"].splitlines()), 2)

    def test_getinfo_ignores_unknown_keys(self):
        info = self.tor.getinfo(["version", "ns/id/" + "F" * 40])
        self.assertEqual(info, {"version": "0.4.9.17"})

    def test_relays_with_country(self):
        relays = self.tor.relays([FP_GUARD, FP_EXIT, "F" * 40])
        self.assertEqual(relays[FP_GUARD]["cc"], "fr")
        self.assertEqual(relays[FP_EXIT]["ip"], "171.25.0.3")
        self.assertEqual(relays["F" * 40]["cc"], "??")

    def test_exit_counts_skip_bad_exits_and_guards(self):
        self.assertEqual(self.tor.exit_counts(), {"se": 2})

    def test_signal(self):
        self.tor.signal("NEWNYM")
        self.assertEqual(self.fake.signals, ["NEWNYM"])

    def test_wrong_cookie(self):
        self.cookie.write_bytes(b"faux")
        with self.assertRaises(control.ControlError):
            self.tor.getinfo(["version"])

    def test_tor_down(self):
        self.fake.stop()
        with self.assertRaises(control.ControlError):
            control.TorControl("127.0.0.1", self.fake.port,
                               self.cookie).getinfo(["version"])

    def test_missing_cookie(self):
        tor = control.TorControl("127.0.0.1", self.fake.port,
                                 Path(self.tmp.name) / "absent")
        with self.assertRaises(control.ControlError):
            tor.getinfo(["version"])


class ServerTest(unittest.TestCase):
    """API HTTP de bout en bout, avec faux Tor et faux helper."""

    def setUp(self):
        self.fake = FakeTor()
        self.addCleanup(self.fake.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tmp = Path(self.tmp.name)
        (tmp / "cookie").write_bytes(self.fake.cookie)
        self.settings_path = tmp / "settings.conf"
        self.helper_log = tmp / "helper.log"
        self.helper_code = tmp / "helper.code"
        helper = tmp / "helper"
        helper.write_text(
            "#!/bin/sh\n"
            f'echo "$@" >> "{self.helper_log}"\n'
            f'exit "$(cat "{self.helper_code}" 2>/dev/null || echo 0)"\n')
        helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
        tor = control.TorControl("127.0.0.1", self.fake.port, tmp / "cookie")
        self.addCleanup(tor.close)
        self.app = server.App(tor, self.settings_path, [str(helper)], "9.9.9")
        self.httpd, self.url = server.create_server(self.app)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = self.url.split("/#")[0]

    def call(self, method, path, body=None, token=None, host=None):
        headers = {"X-Torall-Token": self.app.token if token is None else token}
        if host:
            headers["Host"] = host
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def json(self, *args, **kwargs):
        status, body = self.call(*args, **kwargs)
        return status, json.loads(body)

    def test_url_carries_token_in_fragment(self):
        self.assertTrue(self.url.startswith("http://127.0.0.1:"))
        self.assertTrue(self.url.endswith("#token=" + self.app.token))

    def test_static_page_needs_no_token(self):
        for path in ("/", "/style.css", "/app.js", "/world.json"):
            status, body = self.call("GET", path, token="")
            self.assertEqual(status, 200, path)
            self.assertTrue(body, path)

    def test_no_path_traversal(self):
        for path in ("/../server.py", "/server.py", "/static/index.html"):
            self.assertEqual(self.call("GET", path)[0], 404, path)

    def test_api_requires_token(self):
        for token in ("", "faux"):
            status, _ = self.json("GET", "/api/state", token=token)
            self.assertEqual(status, 403)
        status, _ = self.json("PUT", "/api/settings", body={}, token="faux")
        self.assertEqual(status, 403)
        self.assertFalse(self.settings_path.exists())

    def test_api_rejects_foreign_host(self):
        status, _ = self.json("GET", "/api/state", host="evil.example:80")
        self.assertEqual(status, 403)

    def test_state_running(self):
        status, state = self.json("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(state["running"])
        self.assertEqual(state["bootstrap"], 100)
        self.assertEqual(state["tor_version"], "0.4.9.17")
        self.assertEqual(state["ui_version"], "9.9.9")
        self.assertEqual(state["traffic"], {"read": 1000, "written": 500})
        self.assertEqual(state["settings"], settings.defaults())
        circuits = state["circuits"]
        self.assertEqual([c["id"] for c in circuits], ["7", "8", "11", "12"])
        # Trafic utilisateur : GENERAL et paires Conflux ; le reste est interne.
        self.assertEqual([c["internal"] for c in circuits],
                         [False, True, False, True])
        first = circuits[0]
        self.assertEqual([hop["cc"] for hop in first["path"]], ["fr", "de", "se"])
        self.assertEqual(first["path"][2]["ip"], "171.25.0.3")
        self.assertIn("Exit", first["path"][2]["flags"])
        self.assertEqual(first["targets"], ["1.2.3.4:80", "example.org:443"])

    def test_state_when_tor_is_down(self):
        self.fake.stop()
        self.app.tor.close()
        status, state = self.json("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertFalse(state["running"])
        self.assertEqual(state["settings"], settings.defaults())

    def test_schema(self):
        status, schema = self.json("GET", "/api/schema")
        self.assertEqual(status, 200)
        self.assertEqual(len(schema["settings"]), len(settings.SCHEMA))
        self.assertTrue(schema["groups"])

    def test_save_settings_applies_now(self):
        status, result = self.json(
            "PUT", "/api/settings", body={"exit_countries": ["nl", "de"]})
        self.assertEqual(status, 200)
        self.assertEqual(result["applied"], "now")
        self.assertEqual(result["settings"]["exit_countries"], ["de", "nl"])
        self.assertIn("exit_countries=de,nl",
                      self.settings_path.read_text(encoding="utf-8"))
        self.assertEqual(self.helper_log.read_text().strip(), "reload")
        self.assertEqual(self.fake.signals, ["NEWNYM"])

    def test_save_settings_when_routing_is_off(self):
        self.helper_code.write_text("2")
        status, result = self.json(
            "PUT", "/api/settings", body={"allow_lan": False})
        self.assertEqual(status, 200)
        self.assertEqual(result["applied"], "next_start")
        self.assertEqual(self.fake.signals, [])

    def test_save_settings_denied_by_polkit(self):
        self.helper_code.write_text("126")
        status, result = self.json(
            "PUT", "/api/settings", body={"allow_lan": False})
        self.assertEqual(status, 500)
        self.assertIn("refusée", result["error"])

    def test_save_invalid_settings_changes_nothing(self):
        for body in ({"exit_countries": ["FR"]}, {"nope": 1}, [], "x"):
            status, result = self.json("PUT", "/api/settings", body=body)
            self.assertEqual(status, 400, body)
            self.assertTrue(result["error"])
        self.assertFalse(self.settings_path.exists())
        self.assertFalse(self.helper_log.exists())

    def test_new_identity(self):
        status, _ = self.json("POST", "/api/identity")
        self.assertEqual(status, 200)
        self.assertEqual(self.fake.signals, ["NEWNYM"])

    def test_new_identity_when_tor_is_down(self):
        self.fake.stop()
        self.app.tor.close()
        self.assertEqual(self.json("POST", "/api/identity")[0], 503)

    def test_exit_counts_become_ready(self):
        for _ in range(50):
            status, result = self.json("GET", "/api/countries")
            if result["ready"]:
                break
            threading.Event().wait(0.05)
        self.assertEqual(status, 200)
        self.assertEqual(result["counts"], {"se": 2})

    def test_unknown_route(self):
        self.assertEqual(self.json("GET", "/api/nope")[0], 404)

    def test_running_instance_detection(self):
        path = Path(self.tmp.name) / "torall-ui.json"
        self.assertIsNone(server.running_instance_url(path))
        path.write_text(json.dumps({"port": self.httpd.server_address[1],
                                    "token": self.app.token}))
        self.assertEqual(server.running_instance_url(path), self.url)
        path.write_text(json.dumps({"port": self.httpd.server_address[1],
                                    "token": "faux"}))
        self.assertIsNone(server.running_instance_url(path))


class HelperAgreementTest(unittest.TestCase):
    """Le helper doit accepter tout ce que l'interface sait écrire."""

    def test_helper_accepts_serialized_settings(self):
        values = settings.validate({
            "exit_countries": ["de", "nl"], "entry_countries": ["fr"],
            "exclude_countries": ["ru", "cn"], "strict_nodes": True,
            "circuit_lifetime": 3600, "isolate_destinations": True,
            "allow_lan": False, "restricted_firewall": True, "tor_ipv6": True,
            "padding": "off"})
        for candidate in (values, settings.defaults()):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "settings.conf"
                settings.save(path, candidate)
                env = dict(os.environ, TORALL_SETTINGS=str(path),
                           TORALL_DATA_DIR=tmp, TORALL_RUN_DIR=tmp,
                           TORALL_NFT_BIN="false")
                # `reload` valide les réglages puis s'arrête (routage inactif).
                result = subprocess.run(
                    [str(ROOT / "src" / "torall-helper"), "reload"], env=env,
                    capture_output=True, check=False)
                self.assertEqual(result.returncode, 2, result.stderr)


if __name__ == "__main__":
    unittest.main()
