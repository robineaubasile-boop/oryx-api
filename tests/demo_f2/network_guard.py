"""Garde réseau du processus de démonstration (J2-A).

Installé AVANT tout import de code Oryx par server.py : toute connexion
sortante (socket.connect / connect_ex) vers une adresse qui n'est pas de
boucle locale, et toute résolution DNS d'un nom autre que localhost, sont
REFUSÉES (PermissionError) et comptées. Les sockets Unix restent permises.

C'est une preuve d'isolation complémentaire des simulateurs : même un
adaptateur réel construit par erreur ne pourrait joindre ni un fournisseur
externe ni une base distante. Le garde ne journalise jamais l'adresse
refusée (seulement la famille et le compte).
"""
import ipaddress
import socket
import threading

_LOCAL_NAMES = {"localhost", "localhost.", "ip6-localhost"}
_lock = threading.Lock()
BLOCKED = {"connect": 0, "dns": 0}
_installed = False


def _loopback(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    if host.lower() in _LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _allowed(sock, address) -> bool:
    if sock.family == getattr(socket, "AF_UNIX", None):
        return True
    if isinstance(address, tuple) and address:
        return _loopback(address[0])
    return False


def _refuse(kind):
    with _lock:
        BLOCKED[kind] += 1
    raise PermissionError(f"démonstration isolée : {kind} hors boucle locale refusé")


def install() -> None:
    global _installed
    if _installed:
        return
    original_connect, original_connect_ex = socket.socket.connect, socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def connect(self, address):
        if not _allowed(self, address):
            _refuse("connect")
        return original_connect(self, address)

    def connect_ex(self, address):
        if not _allowed(self, address):
            _refuse("connect")
        return original_connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if host is not None and not _loopback(host):
            _refuse("dns")
        return original_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = getaddrinfo
    _installed = True


def blocked() -> dict:
    with _lock:
        return dict(BLOCKED)
