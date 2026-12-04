"""
Google-Dienste für Nova: Kalender, Gmail, Aufgaben, Drive, Kontakte, YouTube (alle für Privatnutzer kostenlos).

Zwei Wege:
1. Einfach (empfohlen): Google Apps Script – der Nutzer fügt google_apps_script.gs unter script.google.com ein und
   stellt es als Web-App bereit. Keine Cloud Console nötig; Nova ruft die Web-App mit einem geheimen Schlüssel auf.
2. Fortgeschritten: OAuth 2.0 "Desktop-App" mit eigenem Google-Cloud-Projekt des Nutzers. Der Browser leitet nach der
Anmeldung auf Nova selbst zurück (http://127.0.0.1:<port>/). Die Zugangsdaten (Refresh-Token) liegen nur
lokal in google_token.json.
"""
import base64
import hashlib
import json
import re
import secrets
import time
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import urlencode

import httpx

SCOPES = [
    "openid", "email",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
]
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com"

ACTIONS = ("kalender_termine", "kalender_anlegen", "kalender_loeschen", "mails_suchen", "mail_lesen", "mail_entwurf",
           "mail_senden", "aufgaben", "aufgabe_anlegen", "aufgabe_erledigt", "drive_suchen", "kontakt_suchen",
           "youtube_suchen")
CONFIRM = {"mail_senden", "kalender_loeschen"}       # nur nach Bestätigung durch den Nutzer


class Google:
    def __init__(self, data_dir, cfg, parse_when=None, tz="Europe/Berlin"):
        self.file = Path(data_dir) / "google_token.json"
        self.cfg = cfg
        self.parse_when = parse_when
        self.tz = tz
        self.pending = {}                              # state -> (verifier, redirect, zeit)
        try:
            self.tok = json.loads(self.file.read_text(encoding="utf-8"))
        except Exception:
            self.tok = {}

    # ---------- Anmeldung ----------
    def configured(self):
        return bool(self.cfg("GOOGLE_CLIENT_ID") and self.cfg("GOOGLE_CLIENT_SECRET"))

    def script_url(self):
        u = (self.cfg("GOOGLE_SCRIPT_URL") or "").strip()
        return u if u.startswith("https://script.google.com/") or u.startswith("https://script.googleusercontent.com/") \
            or (self.cfg("GOOGLE_SCRIPT_ANY_URL") and u.startswith("http")) else ""

    def connected(self):
        return bool(self.script_url() and self.cfg("GOOGLE_SCRIPT_TOKEN")) or bool(self.tok.get("refresh_token"))

    def status(self):
        return {"configured": self.configured(), "connected": self.connected(), "email": self.tok.get("email", ""),
                "scopes": self.tok.get("scope", ""), "script": bool(self.script_url()),
                "mode": "script" if self.script_url() else ("oauth" if self.tok.get("refresh_token") else "")}

    # ---------- Apps-Script-Brücke ----------
    async def _script(self, action, a):
        args = dict(a)
        ms = lambda ts: int(ts * 1000)
        if action == "kalender_termine":
            start, end = self._range(a.get("zeitraum", "heute"))
            args.update(start_ms=ms(start.timestamp()), end_ms=ms(end.timestamp()))
        elif action == "kalender_anlegen":
            start = self._ts(a.get("start"))
            if not start:
                return "Wann soll der Termin sein? (z. B. 'morgen 15:00' oder '24.12. 18:00')"
            end = self._ts(a.get("ende")) or start + float(a.get("dauer_minuten") or 60) * 60
            args.update(start_ms=ms(start), end_ms=ms(end))
        elif action == "aufgabe_anlegen":
            due = self._ts(a.get("faellig"))
            if due:
                args["faellig_ms"] = ms(due)
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
            r = await c.post(self.script_url(), content=json.dumps(
                {"token": self.cfg("GOOGLE_SCRIPT_TOKEN"), "action": action, "args": args}),
                headers={"Content-Type": "text/plain;charset=utf-8"})
        try:
            d = r.json()
        except ValueError:
            if "accounts.google.com" in str(r.url) or "ServiceLogin" in r.text:
                raise RuntimeError("Die Google-Brücke verlangt eine Anmeldung – bei der Bereitstellung "
                                   "„Zugriff: Jeder“ wählen und neu bereitstellen.")
            raise RuntimeError(f"Google-Brücke antwortet nicht wie erwartet (HTTP {r.status_code}). "
                               "Ist die Web-App-Adresse richtig (endet auf /exec)?")
        if not d.get("ok"):
            raise RuntimeError(d.get("text") or "Google-Brücke: unbekannter Fehler")
        return d.get("text", "")

    def auth_url(self, redirect):
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        self.pending = {k: v for k, v in self.pending.items() if time.time() - v[2] < 900}
        self.pending[state] = (verifier, redirect, time.time())
        q = {"client_id": self.cfg("GOOGLE_CLIENT_ID"), "redirect_uri": redirect, "response_type": "code",
             "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent", "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256"}
        return f"{AUTH_URL}?{urlencode(q)}"

    def is_callback(self, state):
        return state in self.pending

    async def finish(self, code, state):
        verifier, redirect, _ = self.pending.pop(state)
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(TOKEN_URL, data={"code": code, "client_id": self.cfg("GOOGLE_CLIENT_ID"),
                                              "client_secret": self.cfg("GOOGLE_CLIENT_SECRET"), "redirect_uri": redirect,
                                              "grant_type": "authorization_code", "code_verifier": verifier})
        if r.status_code >= 300:
            raise RuntimeError(f"Google-Anmeldung fehlgeschlagen: {r.text[:200]}")
        t = r.json()
        t["expires_at"] = time.time() + int(t.get("expires_in", 3600)) - 60
        if t.get("id_token"):
            try:
                payload = t["id_token"].split(".")[1]
                t["email"] = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email", "")
            except Exception:
                pass
        t.pop("id_token", None)
        self.tok = t
        self._save()
        return self.tok.get("email", "")

    def disconnect(self):
        tok = self.tok.get("refresh_token")
        self.tok = {}
        self._save()
        if tok:
            try:
                httpx.post("https://oauth2.googleapis.com/revoke", params={"token": tok}, timeout=10)
            except Exception:
                pass

    def _save(self):
        try:
            self.file.write_text(json.dumps(self.tok), encoding="utf-8")
        except OSError as e:
            print("Google-Anmeldung nicht gespeichert:", e)

    async def _token(self):
        if not self.connected():
            raise RuntimeError("Nicht mit Google verbunden (am PC ⚙ → Google einrichten).")
        if time.time() < self.tok.get("expires_at", 0) and self.tok.get("access_token"):
            return self.tok["access_token"]
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(TOKEN_URL, data={"client_id": self.cfg("GOOGLE_CLIENT_ID"), "client_secret": self.cfg("GOOGLE_CLIENT_SECRET"),
                                              "refresh_token": self.tok["refresh_token"], "grant_type": "refresh_token"})
        if r.status_code >= 300:
            if "invalid_grant" in r.text:
                self.tok = {}
                self._save()
                raise RuntimeError("Die Google-Anmeldung ist abgelaufen – bitte am PC neu verbinden.")
            raise RuntimeError(f"Google-Token: {r.text[:150]}")
        t = r.json()
        self.tok["access_token"] = t["access_token"]
        self.tok["expires_at"] = time.time() + int(t.get("expires_in", 3600)) - 60
        self._save()
        return self.tok["access_token"]

    async def _req(self, method, url, **kw):
        tok = await self._token()
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.request(method, url if url.startswith("http") else API + url,
                                headers={"Authorization": f"Bearer {tok}"}, **kw)
        if r.status_code == 403 and "insufficient" in r.text.lower():
            raise RuntimeError("Dafür fehlt die Google-Berechtigung – bitte am PC neu verbinden und alles erlauben.")
        if r.status_code == 403 and ("accessNotConfigured" in r.text or "has not been used" in r.text):
            raise RuntimeError("Diese Google-Schnittstelle ist im Google-Cloud-Projekt noch nicht aktiviert (siehe Anleitung).")
        if r.status_code >= 300:
            raise RuntimeError(f"Google {r.status_code}: {r.text[:200]}")
        return r.json() if r.content else {}

    # ---------- Hilfen ----------
    def _ts(self, text, default=None):
        if not text:
            return default
        if self.parse_when:
            ts = self.parse_when(str(text))
            if ts:
                return ts
        try:
            return datetime.fromisoformat(str(text)).timestamp()
        except ValueError:
            return default

    def _iso(self, ts):
        return datetime.fromtimestamp(ts).astimezone().isoformat()

    @staticmethod
    def _fmt(dt_str):
        try:
            d = datetime.fromisoformat(dt_str.replace("Z", "+00:00")).astimezone()
            return d.strftime("%d.%m. %H:%M") if "T" in dt_str else d.strftime("%d.%m. (ganztägig)")
        except Exception:
            return dt_str

    # ---------- Aktionen ----------
    async def run(self, action, a):
        a = {k: v for k, v in (a or {}).items() if v not in (None, "")}
        fn = getattr(self, "a_" + action, None)
        if action not in ACTIONS or not fn:
            return f"Unbekannte Google-Aktion {action}."
        if self.script_url() and self.cfg("GOOGLE_SCRIPT_TOKEN"):
            return await self._script(action, a)
        return await fn(a)

    def _range(self, z):
        z = str(z or "heute").lower()
        now = datetime.now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if "morgen" in z and "über" not in z:
            start += timedelta(days=1); end = start + timedelta(days=1)
        elif "woche" in z:
            end = start + timedelta(days=7)
        elif "monat" in z:
            end = start + timedelta(days=31)
        elif z in ("heute", ""):
            end = start + timedelta(days=1)
        else:
            ts = self._ts(z)
            start = datetime.fromtimestamp(ts).replace(hour=0, minute=0, second=0, microsecond=0) if ts else start
            end = start + timedelta(days=1)
        return start, end

    async def a_kalender_termine(self, a):
        start, end = self._range(a.get("zeitraum", "heute"))
        params = {"timeMin": start.astimezone().isoformat(), "timeMax": end.astimezone().isoformat(), "singleEvents": "true",
                  "orderBy": "startTime", "maxResults": 25}
        if a.get("suche"):
            params["q"] = a["suche"]
        d = await self._req("GET", "/calendar/v3/calendars/primary/events", params=params)
        items = d.get("items", [])
        if not items:
            return "Keine Termine in diesem Zeitraum."
        return "Termine:\n" + "\n".join(
            f"- {self._fmt(e['start'].get('dateTime') or e['start'].get('date'))}: {e.get('summary', '(ohne Titel)')}"
            + (f" ({e['location']})" if e.get("location") else "") for e in items)

    async def a_kalender_anlegen(self, a):
        start = self._ts(a.get("start"))
        if not start:
            return "Wann soll der Termin sein? (z. B. 'morgen 15:00' oder '24.12. 18:00')"
        end = self._ts(a.get("ende")) or start + float(a.get("dauer_minuten") or 60) * 60
        body = {"summary": a.get("titel", "Termin"), "start": {"dateTime": self._iso(start), "timeZone": self.tz},
                "end": {"dateTime": self._iso(end), "timeZone": self.tz}}
        if a.get("ort"):
            body["location"] = a["ort"]
        if a.get("beschreibung"):
            body["description"] = a["beschreibung"]
        if a.get("erinnerung_minuten"):
            body["reminders"] = {"useDefault": False, "overrides": [{"method": "popup", "minutes": int(a["erinnerung_minuten"])}]}
        e = await self._req("POST", "/calendar/v3/calendars/primary/events", json=body)
        return f"Im Google-Kalender eingetragen: {e.get('summary')} am {self._fmt(e['start']['dateTime'])}."

    async def a_kalender_loeschen(self, a):
        q = a.get("suche", "")
        start = datetime.now().astimezone()
        d = await self._req("GET", "/calendar/v3/calendars/primary/events",
                            params={"q": q, "timeMin": start.isoformat(), "singleEvents": "true", "orderBy": "startTime", "maxResults": 5})
        items = d.get("items", [])
        if not items:
            return f"Keinen kommenden Termin zu '{q}' gefunden."
        e = items[0]
        await self._req("DELETE", f"/calendar/v3/calendars/primary/events/{e['id']}")
        return f"Termin gelöscht: {e.get('summary')} ({self._fmt(e['start'].get('dateTime') or e['start'].get('date'))})."

    async def a_mails_suchen(self, a):
        q = a.get("suche") or "is:unread in:inbox"
        n = max(1, min(int(a.get("anzahl") or 5), 15))
        d = await self._req("GET", "/gmail/v1/users/me/messages", params={"q": q, "maxResults": n})
        ids = [m["id"] for m in d.get("messages", [])]
        if not ids:
            return "Keine passenden Mails."
        out = []
        for mid in ids:
            m = await self._req("GET", f"/gmail/v1/users/me/messages/{mid}", params={"format": "metadata",
                                                                                  "metadataHeaders": ["From", "Subject", "Date"]})
            h = {x["name"]: x["value"] for x in m.get("payload", {}).get("headers", [])}
            out.append(f"- [{mid}] von {h.get('From', '?')}: {h.get('Subject', '(ohne Betreff)')} – {m.get('snippet', '')[:120]}")
        return "Mails:\n" + "\n".join(out)

    async def a_mail_lesen(self, a):
        mid = a.get("id") or ""
        if not mid:
            return "Welche Mail? (id aus mails_suchen)"
        m = await self._req("GET", f"/gmail/v1/users/me/messages/{mid}", params={"format": "full"})
        h = {x["name"]: x["value"] for x in m.get("payload", {}).get("headers", [])}

        def body(p):
            if p.get("mimeType") == "text/plain" and p.get("body", {}).get("data"):
                return base64.urlsafe_b64decode(p["body"]["data"] + "==").decode("utf-8", "replace")
            for sub in p.get("parts", []) or []:
                t = body(sub)
                if t:
                    return t
            return ""
        text = body(m.get("payload", {})) or m.get("snippet", "")
        return f"Von: {h.get('From')}\nBetreff: {h.get('Subject')}\nDatum: {h.get('Date')}\n\n{text[:4000]}"

    def _raw(self, a):
        msg = MIMEText(a.get("text", ""), "plain", "utf-8")
        msg["To"] = a.get("an", "")
        msg["Subject"] = a.get("betreff", "")
        return base64.urlsafe_b64encode(msg.as_bytes()).decode()

    async def a_mail_entwurf(self, a):
        if not a.get("an"):
            return "An wen? (E-Mail-Adresse)"
        await self._req("POST", "/gmail/v1/users/me/drafts", json={"message": {"raw": self._raw(a)}})
        return f"Entwurf an {a['an']} liegt in Gmail bereit (Betreff: {a.get('betreff', '')})."

    async def a_mail_senden(self, a):
        if not re.search(r"@", a.get("an", "")):
            return "An welche E-Mail-Adresse? (ggf. erst mit kontakt_suchen nachsehen)"
        await self._req("POST", "/gmail/v1/users/me/messages/send", json={"raw": self._raw(a)})
        return f"Mail an {a['an']} gesendet (Betreff: {a.get('betreff', '')})."

    async def _tasklist(self):
        d = await self._req("GET", "/tasks/v1/users/@me/lists", params={"maxResults": 1})
        items = d.get("items", [])
        if not items:
            raise RuntimeError("Keine Aufgabenliste gefunden.")
        return items[0]["id"]

    async def a_aufgaben(self, a):
        tl = await self._tasklist()
        d = await self._req("GET", f"/tasks/v1/lists/{tl}/tasks", params={"showCompleted": "false", "maxResults": 30})
        items = d.get("items", [])
        if not items:
            return "Keine offenen Aufgaben."
        return "Offene Aufgaben:\n" + "\n".join(f"- {t.get('title')}" + (f" (fällig {t['due'][:10]})" if t.get("due") else "") for t in items)

    async def a_aufgabe_anlegen(self, a):
        tl = await self._tasklist()
        body = {"title": a.get("titel", "Aufgabe")}
        if a.get("notiz"):
            body["notes"] = a["notiz"]
        due = self._ts(a.get("faellig"))
        if due:
            body["due"] = datetime.fromtimestamp(due).strftime("%Y-%m-%dT00:00:00.000Z")
        t = await self._req("POST", f"/tasks/v1/lists/{tl}/tasks", json=body)
        return f"Aufgabe angelegt: {t.get('title')}."

    async def a_aufgabe_erledigt(self, a):
        tl = await self._tasklist()
        q = re.sub(r"\s+", " ", a.get("suche", "")).lower()
        d = await self._req("GET", f"/tasks/v1/lists/{tl}/tasks", params={"showCompleted": "false", "maxResults": 100})
        hit = next((t for t in d.get("items", []) if q and q in t.get("title", "").lower()), None)
        if not hit:
            return f"Keine offene Aufgabe zu '{q}' gefunden."
        await self._req("PATCH", f"/tasks/v1/lists/{tl}/tasks/{hit['id']}", json={"status": "completed"})
        return f"Erledigt: {hit.get('title')}."

    async def a_drive_suchen(self, a):
        q = a.get("suche", "").replace("'", " ")
        d = await self._req("GET", "/drive/v3/files", params={"q": f"fullText contains '{q}' or name contains '{q}'", "pageSize": 8,
                                                             "fields": "files(name,webViewLink,modifiedTime,mimeType)",
                                                             "orderBy": "modifiedTime desc"})
        files = d.get("files", [])
        if not files:
            return "Nichts in Google Drive gefunden."
        return "Google Drive:\n" + "\n".join(f"- {f['name']} (geändert {f['modifiedTime'][:10]}) {f.get('webViewLink', '')}" for f in files)

    async def a_kontakt_suchen(self, a):
        d = await self._req("GET", "https://people.googleapis.com/v1/people:searchContacts",
                            params={"query": a.get("name", ""), "readMask": "names,emailAddresses,phoneNumbers", "pageSize": 5})
        res = d.get("results", [])
        if not res:
            return "Keinen passenden Kontakt gefunden."
        out = []
        for r in res:
            p = r.get("person", {})
            name = (p.get("names") or [{}])[0].get("displayName", "?")
            mails = ", ".join(e["value"] for e in p.get("emailAddresses", []))
            tels = ", ".join(t["value"] for t in p.get("phoneNumbers", []))
            out.append(f"- {name}" + (f" | {mails}" if mails else "") + (f" | {tels}" if tels else ""))
        return "Kontakte:\n" + "\n".join(out)

    async def a_youtube_suchen(self, a):
        d = await self._req("GET", "https://www.googleapis.com/youtube/v3/search",
                            params={"part": "snippet", "q": a.get("suche", ""), "maxResults": 5, "type": "video", "relevanceLanguage": "de"})
        items = d.get("items", [])
        if not items:
            return "Keine Videos gefunden."
        return "YouTube:\n" + "\n".join(f"- {i['snippet']['title']} ({i['snippet']['channelTitle']}) https://youtu.be/{i['id']['videoId']}"
                                        for i in items)
