"""
Websuche und Webseiten-Lesen für Nova (für Ollama und Gemini sowie als Fallback für Claude).

Suche: Brave Search API oder Tavily (mit API-Key), sonst DuckDuckGo (HTML-Seite, ohne Key).
Lesen: Seite laden, Hauptinhalt extrahieren (ohne Menüs, Skripte, Werbung), auf ~8000 Zeichen kürzen.
Alle Funktionen sind synchron und werfen keine Ausnahmen nach außen – Fehler kommen als Text zurück,
damit die KI damit umgehen und es dem Nutzer sagen kann.
"""
import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36 Nova-Assistent")
MAX_CHARS = 8000


# --------------------------------------------------------------------------
# Suche
# --------------------------------------------------------------------------
def search(query, provider="auto", api_key="", count=5, country="DE"):
    """Sucht im Web. Rückgabe: (ergebnisse, quelle, fehler). ergebnisse = [{title, url, snippet}]."""
    query = (query or "").strip()
    if not query:
        return [], "", "Leere Suchanfrage."
    provider = (provider or "auto").lower()
    if provider == "auto":
        provider = guess_provider(api_key)
    keyless = ["duckduckgo", "ddg_lite", "bing"]          # ohne Key; wenn einer blockiert, den nächsten
    order = [provider] + [k for k in keyless if k != provider]
    errors = []
    for p in order:
        try:
            if p == "brave":
                res = _brave(query, api_key, count, country)
            elif p == "tavily":
                res = _tavily(query, api_key, count, country)
            elif p == "ddg_lite":
                res = _ddg_lite(query, count, country)
            elif p == "bing":
                res = _bing(query, count, country)
            else:
                p = "duckduckgo"
                res = _duckduckgo(query, count, country)
            if not res:
                raise RuntimeError("keine Treffer")
            return res, p, None
        except Exception as e:                      # nächste Quelle versuchen
            errors.append(f"{p}: {type(e).__name__}: {e}")
    return [], "", "Websuche fehlgeschlagen (" + "; ".join(errors)[:400] + ")"


def guess_provider(api_key):
    key = (api_key or "").strip()
    if not key:
        return "duckduckgo"
    return "tavily" if key.startswith("tvly-") else "brave"


def _brave(query, key, count, country):
    if not key:
        raise RuntimeError("kein Brave-API-Key")
    r = httpx.get("https://api.search.brave.com/res/v1/web/search",
                  params={"q": query, "count": count, "country": country.lower(), "search_lang": "de"},
                  headers={"X-Subscription-Token": key, "Accept": "application/json"}, timeout=12)
    r.raise_for_status()
    items = (r.json().get("web") or {}).get("results") or []
    return [{"title": _clean(i.get("title")), "url": i.get("url", ""),
             "snippet": _clean(i.get("description"))} for i in items[:count] if i.get("url")]


def _tavily(query, key, count, country):
    if not key:
        raise RuntimeError("kein Tavily-API-Key")
    r = httpx.post("https://api.tavily.com/search",
                   json={"api_key": key, "query": query, "max_results": count, "search_depth": "basic"},
                   headers={"Authorization": f"Bearer {key}"}, timeout=15)
    r.raise_for_status()
    items = r.json().get("results") or []
    return [{"title": _clean(i.get("title")), "url": i.get("url", ""),
             "snippet": _clean(i.get("content"))[:400]} for i in items[:count] if i.get("url")]


def _duckduckgo(query, count, country):
    region = {"DE": "de-de", "AT": "at-de", "CH": "ch-de"}.get(country.upper(), "wt-wt")
    r = httpx.post("https://html.duckduckgo.com/html/", data={"q": query, "kl": region},
                   headers={"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9"},
                   timeout=12, follow_redirects=True)
    r.raise_for_status()
    results = parse_duckduckgo(r.text)
    if not results and ("anomaly" in r.text.lower() or "captcha" in r.text.lower()):
        raise RuntimeError("DuckDuckGo blockiert gerade automatische Anfragen")
    return results[:count]


def _ddg_lite(query, count, country):
    region = {"DE": "de-de", "AT": "at-de", "CH": "ch-de"}.get(country.upper(), "wt-wt")
    r = httpx.post("https://lite.duckduckgo.com/lite/", data={"q": query, "kl": region},
                   headers={"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9"}, timeout=12, follow_redirects=True)
    r.raise_for_status()
    return parse_ddg_lite(r.text)[:count]


def parse_ddg_lite(page):
    results = []
    links = list(re.finditer(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*class=[\"']result-link[\"'][^>]*>(.*?)</a>", page, re.S))
    links += list(re.finditer(r"<a[^>]+class=[\"']result-link[\"'][^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", page, re.S))
    links.sort(key=lambda m: m.start())
    for i, m in enumerate(links):
        end = links[i + 1].start() if i + 1 < len(links) else len(page)
        sn = re.search(r"class=[\"']result-snippet[\"'][^>]*>(.*?)</td>", page[m.end():end], re.S)
        url = _ddg_target(html.unescape(m.group(1)))
        if url and "duckduckgo.com/y.js" not in url:
            results.append({"title": _clean(_strip_tags(m.group(2))), "url": url,
                            "snippet": _clean(_strip_tags(sn.group(1))) if sn else ""})
    return results


def _bing(query, count, country):
    r = httpx.get("https://www.bing.com/search", params={"q": query, "setlang": "de", "cc": country.lower()},
                  headers={"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9"}, timeout=12, follow_redirects=True)
    r.raise_for_status()
    return parse_bing(r.text)[:count]


def parse_bing(page):
    results = []
    for m in re.finditer(r'<li class="b_algo"(.*?)</li>', page, re.S):
        block = m.group(1)
        a = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not a:
            continue
        sn = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
        url = _bing_target(html.unescape(a.group(1)))
        if url:
            results.append({"title": _clean(_strip_tags(a.group(2))), "url": url,
                            "snippet": _clean(_strip_tags(sn.group(1))) if sn else ""})
    return results


def _bing_target(href):
    """Bing verpackt Links als /ck/a?...&u=a1<base64>; daraus die echte Adresse holen."""
    import base64
    u = urlparse(href)
    if u.netloc.endswith("bing.com") and u.path.startswith("/ck/"):
        enc = parse_qs(u.query).get("u", [""])[0]
        if enc.startswith("a1"):
            enc = enc[2:]
            try:
                return base64.urlsafe_b64decode(enc + "=" * (-len(enc) % 4)).decode("utf-8", "replace")
            except Exception:
                return ""
        return ""
    return href if u.scheme in ("http", "https") else ""


def parse_duckduckgo(page):
    """Zieht Titel, Link und Textausschnitt aus der DuckDuckGo-HTML-Ergebnisseite."""
    results = []
    for m in re.finditer(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>(.*?)'
                         r'(?=<a[^>]+class="[^"]*result__a|$)', page, re.S):
        href, title, rest = m.groups()
        url = _ddg_target(html.unescape(href))
        if not url or "duckduckgo.com/y.js" in url:          # Werbung überspringen
            continue
        sn = re.search(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div|td)>', rest, re.S)
        results.append({"title": _clean(_strip_tags(title)), "url": url,
                        "snippet": _clean(_strip_tags(sn.group(1))) if sn else ""})
    return results


def _ddg_target(href):
    if href.startswith("//"):
        href = "https:" + href
    u = urlparse(href)
    if u.netloc.endswith("duckduckgo.com") and u.path.startswith("/l/"):
        target = parse_qs(u.query).get("uddg", [""])[0]
        return unquote(target)
    return href if u.scheme in ("http", "https") else ""


def format_results(results, source):
    """Kurzer Text für die KI."""
    if not results:
        return "Keine Treffer gefunden."
    lines = [f"Suchergebnisse ({source}):"]
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r['title']}\n   {r['url']}\n   {r['snippet']}")
    lines.append("Lies die 2-3 besten Treffer mit web_fetch, bevor du antwortest, wenn die Ausschnitte nicht reichen.")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Webseite lesen
# --------------------------------------------------------------------------
def fetch(url, max_chars=MAX_CHARS):
    """Lädt eine Seite und gibt (titel, text, fehler) zurück. Text = Hauptinhalt, gekürzt."""
    url = (url or "").strip()
    if not re.match(r"^https?://", url):
        url = "https://" + url
    host = (urlparse(url).hostname or "").lower()
    if host in ("localhost",) or host.startswith(("127.", "10.", "192.168.", "169.254.")) or host.endswith(".local"):
        return "", "", "Lokale Adressen lade ich nicht."
    try:
        with httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": UA,
                          "Accept-Language": "de-DE,de;q=0.9,en;q=0.6"}) as h:
            with h.stream("GET", url) as r:
                r.raise_for_status()
                ctype = r.headers.get("content-type", "").lower()
                body = b""
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > 3_000_000:
                        break
                enc = r.encoding or "utf-8"
    except Exception as e:
        return "", "", f"Seite konnte nicht geladen werden: {type(e).__name__}: {e}"
    if "pdf" in ctype:
        return "", "", "Das ist eine PDF-Datei – die kann ich nicht direkt lesen."
    text = body.decode(enc, "replace")
    if "html" not in ctype and not text.lstrip()[:100].lower().startswith(("<!doctype", "<html")):
        return "", _shorten(text, max_chars), None
    title, main = extract_main_text(text)
    if not main:
        return title, "", "Auf der Seite habe ich keinen lesbaren Text gefunden."
    return title, _shorten(main, max_chars), None


SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "header", "footer", "aside", "form", "button",
             "iframe", "template", "select", "option", "figure", "menu"}
BLOCK_TAGS = {"p", "div", "section", "article", "main", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5",
              "h6", "tr", "table", "blockquote", "pre", "dd", "dt"}
NOISE = re.compile(r"cookie|consent|banner|newsletter|share|social|comment|related|advert|promo|sidebar|"
                   r"breadcrumb|navigation|menu|footer|header|popup|modal|subscribe", re.I)


class _Extractor(HTMLParser):
    """Sammelt sichtbaren Text, getrennt nach <article>/<main> und dem Rest; Menüs und Rauschen fliegen raus."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.in_title = "", False
        self.skip = 0                 # Tiefe in übersprungenen Bereichen
        self.stack = []               # (tag, übersprungen?)
        self.main_depth = 0
        self.main_parts, self.all_parts = [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "img", "hr", "meta", "link", "input"):
            if tag == "br":
                self._add("\n")
            return
        a = dict(attrs)
        noisy = tag in SKIP_TAGS or (tag in ("div", "section", "ul", "span") and
                                     NOISE.search((a.get("class") or "") + " " + (a.get("id") or "")))
        if a.get("aria-hidden") == "true" or a.get("hidden") is not None:
            noisy = True
        self.stack.append((tag, noisy))
        if noisy:
            self.skip += 1
        if tag in ("article", "main") or a.get("role") == "main":
            self.main_depth += 1
        if tag == "title":
            self.in_title = True
        if tag in BLOCK_TAGS:
            self._add("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        # bis zum passenden Tag zurück (HTML ist oft unsauber)
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                for t, noisy in self.stack[i:]:
                    if noisy:
                        self.skip -= 1
                    if t in ("article", "main"):
                        self.main_depth = max(0, self.main_depth - 1)
                del self.stack[i:]
                break
        if tag in BLOCK_TAGS:
            self._add("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
            return
        if self.skip > 0:
            return
        self._add(data)

    def _add(self, s):
        if self.skip > 0 and s != "\n":
            return
        self.all_parts.append(s)
        if self.main_depth > 0:
            self.main_parts.append(s)


def extract_main_text(page):
    p = _Extractor()
    try:
        p.feed(page)
        p.close()
    except Exception:
        pass
    main = _tidy("".join(p.main_parts))
    full = _tidy("".join(p.all_parts))
    text = main if len(main) >= 400 or (main and len(main) > len(full) * 0.4) else full
    return _clean(p.title), text


def _tidy(text):
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in text.split("\n")]
    out, last_blank = [], True
    for ln in lines:
        if not ln:
            if not last_blank:
                out.append("")
            last_blank = True
            continue
        # sehr kurze Menüreste ohne Satzzeichen weglassen
        if len(ln) < 3:
            continue
        out.append(ln)
        last_blank = False
    return "\n".join(out).strip()


def _shorten(text, max_chars):
    text = text.strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    end = max(cut.rfind(". "), cut.rfind("\n"))
    return (cut[:end + 1] if end > max_chars * 0.7 else cut) + "\n…[gekürzt]"


def _strip_tags(s):
    return re.sub(r"<[^>]+>", "", s or "")


def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(s or "")).strip()
