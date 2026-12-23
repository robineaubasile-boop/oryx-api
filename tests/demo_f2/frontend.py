"""Frontend de la démonstration isolée F2 (J2-B) : l'interface web-v2
existante, raccordée au backend F2, servie dans le SEUL périmètre de la
démonstration.

Périmètre : préfixe /demo-f2/, servi par le serveur de démonstration EN
AMONT de l'enveloppe F2 (DemoFrontend), même origine
https://localhost:<port> que les routes F2 (contrats CSRF / provenance
inchangés). Le registre F2 n'est pas modifié : /web-v2 reste 404, les routes
historiques 410 ; toute autre requête est transmise telle quelle à
l'enveloppe F2.

Ressources servies (liste FERMÉE, GET / HEAD seulement, sans query) :

  /demo-f2/                 web-v2/index.html lu tel quel, avec deux
                            insertions seulement (feuille et script de
                            l'adaptateur, avant le script web-v2) et le
                            retrait des trois liens Google Fonts (aucune
                            requête externe) ;
  /demo-f2/f2-adapter.js    adaptateur F2 (tests/demo_f2/web) ;
  /demo-f2/f2-adapter.css   styles du panneau d'authentification ;
  /demo-f2                  redirection 308 vers /demo-f2/.

En-têtes : Content-Security-Policy stricte (default-src 'none' ; scripts :
'self' + empreinte sha256 du SEUL script en ligne de web-v2 ; connect-src
'self' ; aucune ressource externe ; frame-ancestors 'none'),
Cache-Control: no-store, nosniff, Referrer-Policy: no-referrer,
X-Frame-Options: DENY, Cross-Origin-Opener-Policy: same-origin.

Module SANS garde réseau ni import Oryx : testable dans le processus pytest.
"""
import base64
import hashlib
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_V2 = REPO_ROOT / "web-v2" / "index.html"
ASSETS = Path(__file__).resolve().parent / "web"
PREFIX = "/demo-f2/"
PAGE = PREFIX
ADAPTER_JS = PREFIX + "f2-adapter.js"
ADAPTER_CSS = PREFIX + "f2-adapter.css"
INLINE_SCRIPT_TAG = "<script>"
INJECTION = (f'<link rel="stylesheet" href="{ADAPTER_CSS}">\n'
             f'<script src="{ADAPTER_JS}"></script>\n')
EXTERNAL_FONT_LINES = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">\n',
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n',
)
EXTERNAL_FONT_STYLESHEET = re.compile(r'<link href="https://fonts\.googleapis\.com/css2\?[^"]*" rel="stylesheet">\n')


class PageBuildError(RuntimeError):
    """web-v2/index.html ne correspond plus aux hypothèses d'insertion."""


def build_page(source: str) -> tuple:
    """(HTML servi, empreinte CSP du script en ligne). Refuse toute page dont
    la structure ne permet pas une insertion exacte et unique."""
    if source.count("<script") != 1 or source.count(INLINE_SCRIPT_TAG) != 1 or source.count("</script>") != 1:
        raise PageBuildError("web-v2 doit contenir exactement un script en ligne")
    if re.search(r"\son[a-z]+\s*=", source):
        raise PageBuildError("gestionnaire d'événement en ligne inattendu (CSP)")
    html = source
    for line in EXTERNAL_FONT_LINES:
        if html.count(line) != 1:
            raise PageBuildError("liens de polices attendus introuvables")
        html = html.replace(line, "")
    html, count = EXTERNAL_FONT_STYLESHEET.subn("", html)
    if count != 1:
        raise PageBuildError("feuille de polices attendue introuvable")
    if "https://" in html.split("<body", 1)[0]:
        raise PageBuildError("ressource externe restante dans <head>")
    html = html.replace(INLINE_SCRIPT_TAG, INJECTION + INLINE_SCRIPT_TAG, 1)
    inline = html.split(INLINE_SCRIPT_TAG, 1)[1].split("</script>", 1)[0]
    digest = base64.b64encode(hashlib.sha256(inline.encode("utf-8")).digest()).decode("ascii")
    return html, digest


def content_security_policy(script_digest: str) -> str:
    return ("default-src 'none'; "
            f"script-src 'self' 'sha256-{script_digest}'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


COMMON_HEADERS = (
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-opener-policy", b"same-origin"),
)


class DemoFrontend:
    """ASGI : sert la liste fermée /demo-f2/* ; transmet tout le reste,
    inchangé, à l'application F2 (self.app)."""

    def __init__(self, app, *, page_source: str = None):
        self.app = app
        source = WEB_V2.read_text(encoding="utf-8") if page_source is None else page_source
        html, digest = build_page(source)
        csp = content_security_policy(digest).encode("ascii")
        self.resources = {
            PAGE: (b"text/html; charset=utf-8", html.encode("utf-8"), csp),
            ADAPTER_JS: (b"text/javascript; charset=utf-8", (ASSETS / "f2-adapter.js").read_bytes(), None),
            ADAPTER_CSS: (b"text/css; charset=utf-8", (ASSETS / "f2-adapter.css").read_bytes(), None),
        }
        self.served = {path: 0 for path in self.resources}

    @staticmethod
    def owns(path: str) -> bool:
        return path == PREFIX.rstrip("/") or path.startswith(PREFIX)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self.owns(scope.get("path", "")):
            return await self._serve(scope, send)
        return await self.app(scope, receive, send)

    async def _serve(self, scope, send):
        path, method = scope["path"], scope["method"]
        raw_path = scope.get("raw_path")
        if raw_path is not None and raw_path != path.encode("ascii", "replace"):
            return await _respond(send, 404, b"text/plain; charset=utf-8", b"Not Found")
        if method not in ("GET", "HEAD"):
            return await _respond(send, 405, b"text/plain; charset=utf-8", b"Method Not Allowed",
                                  extra=((b"allow", b"GET, HEAD"),))
        if scope.get("query_string"):
            return await _respond(send, 400, b"text/plain; charset=utf-8", b"Bad Request")
        if path == PREFIX.rstrip("/"):
            return await _respond(send, 308, b"text/plain; charset=utf-8", b"", extra=((b"location", PREFIX.encode()),))
        resource = self.resources.get(path)
        if resource is None:
            return await _respond(send, 404, b"text/plain; charset=utf-8", b"Not Found")
        content_type, body, csp = resource
        self.served[path] += 1
        extra = ((b"content-security-policy", csp),) if csp else ()
        return await _respond(send, 200, content_type, body, extra=extra, head=method == "HEAD")


async def _respond(send, status, content_type, body, *, extra=(), head=False):
    headers = [(b"content-type", content_type), (b"content-length", str(len(body)).encode("ascii")),
               *COMMON_HEADERS, *extra]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": b"" if head else body})
