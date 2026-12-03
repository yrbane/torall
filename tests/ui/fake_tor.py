"""Faux port de contrôle Tor pour les tests : répond à un jeu de clés figé."""
import socketserver
import threading

FP_GUARD = "A" * 40
FP_MIDDLE = "B" * 40
FP_EXIT = "C" * 40

DEFAULT_INFO = {
    "version": "0.4.9.17",
    "status/bootstrap-phase":
        'NOTICE BOOTSTRAP PROGRESS=100 TAG=done SUMMARY="Done"',
    "traffic/read": "1000",
    "traffic/written": "500",
    "circuit-status": "\n".join([
        f"7 BUILT ${FP_GUARD}~garde,${FP_MIDDLE}~milieu,${FP_EXIT}~sortie "
        "BUILD_FLAGS=NEED_CAPACITY PURPOSE=GENERAL "
        "TIME_CREATED=2026-12-03T10:00:00.000000",
        f"8 BUILT ${FP_GUARD}~garde,${FP_MIDDLE}~milieu "
        "BUILD_FLAGS=IS_INTERNAL,NEED_CAPACITY PURPOSE=GENERAL",
        f"9 EXTENDED ${FP_GUARD}~garde PURPOSE=GENERAL",
        f"11 BUILT ${FP_GUARD}~garde,${FP_MIDDLE}~milieu,${FP_EXIT}~sortie "
        "BUILD_FLAGS=NEED_CAPACITY PURPOSE=CONFLUX_LINKED",
        f"12 BUILT ${FP_GUARD}~garde,${FP_MIDDLE}~milieu,${FP_EXIT}~sortie "
        "BUILD_FLAGS=NEED_CAPACITY PURPOSE=HS_CLIENT_REND",
        "10 LAUNCHED PURPOSE=GENERAL",
    ]),
    "stream-status": "21 SUCCEEDED 7 example.org:443\n22 SUCCEEDED 7 1.2.3.4:80",
    f"ns/id/{FP_GUARD}":
        "r garde AAAA BBBB 2026-12-03 09:00:00 51.15.0.1 9001 0\n"
        "s Fast Guard Running Stable Valid",
    f"ns/id/{FP_MIDDLE}":
        "r milieu AAAA BBBB 2026-12-03 09:00:00 185.220.0.2 443 0\n"
        "s Fast Running Valid",
    f"ns/id/{FP_EXIT}":
        "r sortie AAAA BBBB 2026-12-03 09:00:00 171.25.0.3 443 0\n"
        "s Exit Fast Running Valid",
    "ns/all":
        "r sortie AAAA BBBB 2026-12-03 09:00:00 171.25.0.3 443 0\n"
        "s Exit Fast Running Valid\n"
        "r mauvais AAAA BBBB 2026-12-03 09:00:00 9.9.9.9 443 0\n"
        "s BadExit Exit Running Valid\n"
        "r garde AAAA BBBB 2026-12-03 09:00:00 51.15.0.1 9001 0\n"
        "s Fast Guard Running Stable Valid\n"
        "r autre AAAA BBBB 2026-12-03 09:00:00 171.25.0.9 443 0\n"
        "s Exit Running Valid",
    "ip-to-country/51.15.0.1": "fr",
    "ip-to-country/185.220.0.2": "de",
    "ip-to-country/171.25.0.3": "se",
    "ip-to-country/171.25.0.9": "se",
}


class FakeTor:
    """Serveur TCP éphémère ; `signals` et `commands` tracent ce qui est reçu."""

    def __init__(self, cookie=b"\x01\x02\x03", info=None):
        self.cookie = cookie
        self.info = dict(DEFAULT_INFO if info is None else info)
        self.signals = []
        self.commands = []
        fake = self

        class Handler(socketserver.StreamRequestHandler):
            def reply(self, text):
                self.wfile.write(text.encode() + b"\r\n")

            def handle(self):
                authenticated = False
                for raw in self.rfile:
                    line = raw.decode().strip()
                    fake.commands.append(line)
                    verb, _, rest = line.partition(" ")
                    if verb == "AUTHENTICATE":
                        authenticated = rest == fake.cookie.hex()
                        self.reply("250 OK" if authenticated
                                   else "515 Authentication failed")
                    elif not authenticated:
                        self.reply("514 Authentication required")
                    elif verb == "GETINFO":
                        self.getinfo(rest.split())
                    elif verb == "SIGNAL":
                        fake.signals.append(rest)
                        self.reply("250 OK")
                    else:
                        self.reply("510 Unrecognized command")

            def getinfo(self, keys):
                unknown = [key for key in keys if key not in fake.info]
                if unknown:
                    self.reply(f'552 Unrecognized key "{unknown[0]}"')
                    return
                for key in keys:
                    value = fake.info[key]
                    if "\n" in value:
                        self.reply(f"250+{key}=")
                        for part in value.split("\n"):
                            self.reply(part)
                        self.reply(".")
                    else:
                        self.reply(f"250-{key}={value}")
                self.reply("250 OK")

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self):
        self._server.shutdown()
        self._server.server_close()
