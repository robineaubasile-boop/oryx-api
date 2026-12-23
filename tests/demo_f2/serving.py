"""Configuration Uvicorn de la démonstration isolée F2 (J2-A).

Module SANS garde réseau ni import Oryx : la même fonction sert au serveur
de démonstration et aux tests.

Confiance proxy DÉSACTIVÉE explicitement. Par défaut, Uvicorn 0.27 applique
ProxyHeadersMiddleware (proxy_headers=True) et fait confiance aux en-têtes
X-Forwarded-For / X-Forwarded-Proto venus de FORWARDED_ALLOW_IPS, ou de
127.0.0.1 à défaut : tout client local pourrait alors choisir l'adresse vue
par l'application (scope["client"]), donc par le résolveur d'adresse et les
limites anti-abus F2. La démonstration n'a aucun proxy : Uvicorn sert
directement HTTPS sur la boucle locale ; seul le pair TCP fait foi.

- proxy_headers=False : ProxyHeadersMiddleware n'est jamais appliqué ;
- forwarded_allow_ips=[] : aucune adresse de confiance, et la variable
  d'environnement FORWARDED_ALLOW_IPS n'est jamais lue.

Ceci ne valide PAS P1 / F04-D (résolution d'adresse derrière le proxy de
production), qui reste ouvert.
"""
import uvicorn

HOST = "127.0.0.1"


def uvicorn_config(app, *, port: int, certfile, keyfile, log_level: str = "info") -> uvicorn.Config:
    return uvicorn.Config(app, host=HOST, port=port, lifespan="on", ssl_certfile=str(certfile),
                          ssl_keyfile=str(keyfile), log_level=log_level, server_header=False, date_header=True,
                          proxy_headers=False, forwarded_allow_ips=[])


def trusts_proxy_headers(config: uvicorn.Config) -> bool:
    """Après config.load() : ProxyHeadersMiddleware est-il dans la chaîne ?"""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    app = getattr(config, "loaded_app", None)  # absent tant que load() n'a pas eu lieu
    for _ in range(16):  # chaîne de middlewares Uvicorn, bornée
        if app is None:
            return False
        if isinstance(app, ProxyHeadersMiddleware):
            return True
        app = getattr(app, "app", None)
    return False
