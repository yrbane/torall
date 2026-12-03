#!/usr/bin/env python3
"""Sonde de fuite : joue le rôle de Tor (TransPort/DNSPort) puis émet du trafic.

Affiche une ligne « clé=valeur » par scénario ; à lancer dans un namespace
réseau jetable une fois les règles torall posées.
"""
import socket
import threading
import time

TRANS_PORT = 9040
DNS_PORT = 5353
hits = {"tcp": 0, "dns": 0}


def trans_listener():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", TRANS_PORT))
    srv.listen(8)
    while True:
        conn, _ = srv.accept()
        hits["tcp"] += 1
        conn.close()


def dns_listener():
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", DNS_PORT))
    while True:
        srv.recvfrom(64)
        hits["dns"] += 1


def tcp_reaches_tor(ip, port):
    """True si la connexion aboutit sur le faux TransPort."""
    before = hits["tcp"]
    try:
        socket.create_connection((ip, port), timeout=2).close()
    except OSError:
        return False
    time.sleep(0.2)
    return hits["tcp"] == before + 1


def dns_reaches_tor(ip):
    """True si le datagramme DNS aboutit sur le faux DNSPort."""
    before = hits["dns"]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(b"x", (ip, 53))
    except OSError:
        return False
    time.sleep(0.2)
    return hits["dns"] == before + 1


def udp_blocked(ip, port):
    """True si l'émission UDP est rejetée par le pare-feu."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((ip, port))
        sock.send(b"x")
        time.sleep(0.2)
        sock.send(b"x")
    except OSError:
        return True
    return False


def tcp_refused(ip, port):
    try:
        socket.create_connection((ip, port), timeout=2).close()
    except ConnectionRefusedError:
        return True
    except OSError:
        return False
    return False


def main():
    for target in (trans_listener, dns_listener):
        threading.Thread(target=target, daemon=True).start()
    time.sleep(0.3)
    results = {
        "tcp_public_via_tor": tcp_reaches_tor("93.184.216.34", 443),
        "tcp_onion_via_tor": tcp_reaches_tor("10.200.1.1", 80),
        "dns_public_via_tor": dns_reaches_tor("8.8.8.8"),
        "dns_lan_via_tor": dns_reaches_tor("192.168.1.1"),
        "udp_public_blocked": udp_blocked("8.8.8.8", 123),
        "tcp_dns_lan_refused": tcp_refused("192.168.1.1", 53),
    }
    for key, value in results.items():
        print(f"{key}={'yes' if value else 'no'}")


if __name__ == "__main__":
    main()
