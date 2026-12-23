"""Client HTTPS de contrôle de la démonstration (J2-A) : se comporte comme un
navigateur first-party sur https://localhost:8443, sans jamais affaiblir
une protection.

- TLS vérifié contre le certificat local (racine explicite), jamais
  verify=False ; aucun proxy (trust_env=False).
- Cookies : jar minimal par « navigateur » (Set-Cookie lus, Max-Age=0 =
  suppression), renvoyés dans un seul en-tête Cookie, comme un navigateur
  pour des cookies __Host- (Secure, Path=/, sans Domain).
- En-têtes de provenance d'un navigateur same-origin : Sec-Fetch-Site
  same-origin ; Origin sur toute mutation ; jeton CSRF obtenu par la VRAIE
  route /api/auth/f2/csrf/bootstrap.
- Les valeurs de cookie, jetons CSRF et codes OTP ne quittent jamais cet
  objet : seules des réponses JSON sans secret sont rendues à l'appelant.
"""
import json
import uuid

import httpx

from tests.demo_f2 import config, tls

AUTH = "/api/auth/f2"
V2 = "/api/v2"


class Browser:
    def __init__(self, label: str):
        self.label = label
        cert, _ = tls.paths()
        self._http = httpx.Client(base_url=config.ORIGIN, verify=str(cert), trust_env=False, timeout=60.0)
        self._cookies = {}
        self._csrf = None
        self.generation_id = None

    # -- cookies ------------------------------------------------------------

    def _absorb(self, response):
        for raw in response.headers.get_list("set-cookie"):
            pair, *attributes = [part.strip() for part in raw.split(";")]
            name, _, value = pair.partition("=")
            max_age = next((a.split("=", 1)[1] for a in attributes if a.lower().startswith("max-age=")), None)
            if max_age is not None and int(max_age) <= 0:
                self._cookies.pop(name, None)
            else:
                self._cookies[name] = value

    def cookie_names(self) -> list:
        return sorted(self._cookies)

    def export_cookies(self) -> dict:
        """Copie des cookies (pour simuler la réouverture du navigateur)."""
        return dict(self._cookies)

    def import_cookies(self, cookies: dict):
        self._cookies = dict(cookies)

    def secret_values(self) -> list:
        return list(self._cookies.values()) + ([self._csrf] if self._csrf else [])

    # -- requêtes -------------------------------------------------------------

    def request(self, method, path, *, body=None, origin=True, csrf=True, generation=True, extra=None,
                cookies=True):
        headers = {"sec-fetch-site": "same-origin"}
        if method != "GET" and origin:
            headers["origin"] = config.ORIGIN
        if method != "GET" and csrf:
            if self._csrf is None:
                self.bootstrap_csrf()
            headers["x-oryx-csrf"] = self._csrf
        if generation and path.startswith(V2) and self.generation_id:
            headers["x-oryx-generation-id"] = self.generation_id
        if cookies and self._cookies:
            headers["cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        content = None
        if body is not None:
            headers["content-type"] = "application/json"
            content = json.dumps(body).encode()
        headers.update(extra or {})
        self._http.cookies.clear()  # seul le jar explicite ci-dessus fait foi (httpx en tient un implicite)
        response = self._http.request(method, path, headers=headers, content=content)
        self._http.cookies.clear()
        self._absorb(response)
        try:
            data = response.json()
        except ValueError:
            data = None
        return response.status_code, data

    def raw(self, method, path):
        """Requête nue (aucun cookie, aucune provenance) : réponse httpx complète."""
        self._http.cookies.clear()
        response = self._http.request(method, path, follow_redirects=False)
        self._http.cookies.clear()
        return response

    def bootstrap_csrf(self):
        status, data = self.request("GET", AUTH + "/csrf/bootstrap")
        if status != 200:
            raise RuntimeError(f"csrf/bootstrap : {status}")
        self._csrf = data["csrf_token"]

    def close(self):
        self._http.close()


def new_operation_id() -> str:
    return str(uuid.uuid4())
