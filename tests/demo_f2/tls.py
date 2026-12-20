"""Certificat TLS LOCAL de la démonstration (J2-A) : auto-signé, CN=localhost,
SAN DNS:localhost et IP:127.0.0.1, RSA 2048, 30 jours. Produit par l'outil
système openssl (aucune dépendance Python nouvelle). La clé privée reste
dans le répertoire d'état (0600) ; le certificat (public) sert de racine de
confiance explicite au client de contrôle : aucune vérification TLS n'est
désactivée nulle part.

    python -m tests.demo_f2.tls      # crée le certificat s'il est absent
"""
import os
import subprocess
import sys

from tests.demo_f2 import config


def paths():
    state = config.state_dir()
    return state / "tls-cert.pem", state / "tls-key.pem"


def ensure_certificate():
    cert, key = paths()
    if cert.exists() and key.exists():
        return cert, key
    old_umask = os.umask(0o077)
    try:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "30",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                        "-addext", "basicConstraints=critical,CA:TRUE",
                        "-keyout", str(key), "-out", str(cert)],
                       check=True, capture_output=True)
    finally:
        os.umask(old_umask)
    os.chmod(cert, 0o644)
    return cert, key


if __name__ == "__main__":
    cert, _ = ensure_certificate()
    print(f"certificat local : {cert.name} (répertoire d'état)")
    sys.exit(0)
