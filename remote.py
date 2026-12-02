"""
Handy-Zugriff auf Nova – auch unterwegs.

- Tailscale (kostenlos, tailscale.com) verbindet PC und Handy über ein privates, verschlüsseltes Netz.
  "tailscale serve" stellt Nova darin unter https://<pc-name>.<netz>.ts.net bereit – mit echtem
  Zertifikat (nötig fürs Mikrofon im Handy-Browser) und nur für die eigenen Geräte erreichbar.
- Zusätzlich schützt eine PIN: Jedes Gerät muss sich einmal anmelden und bekommt dann ein Sitzungs-
  Cookie. Falsche PINs werden ausgebremst.
"""
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

IS_WIN = platform.system() == "Windows"
NO_WINDOW = 0x08000000 if IS_WIN else 0


# --------------------------------------------------------------------------
# Tailscale
# --------------------------------------------------------------------------
def tailscale_exe():
    if IS_WIN:
        for p in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe",
                  Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Tailscale" / "tailscale.exe"):
            if p.exists():
                return str(p)
    return shutil.which("tailscale")


def _ts(*args, timeout=20):
    exe = tailscale_exe()
    if not exe:
        return -1, "Tailscale ist nicht installiert."
    try:
        p = subprocess.run([exe, *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout,
                           creationflags=NO_WINDOW)
        return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace").strip()
    except subprocess.TimeoutExpired as e:
        out = ((e.stdout or b"") + (e.stderr or b"")).decode("utf-8", "replace").strip()
        return -2, out or "Zeitüberschreitung"
    except Exception as e:
        return -1, f"{type(e).__name__}: {e}"


def tailscale_status():
    """{installed, running, dns, url, error}"""
    st = {"installed": bool(tailscale_exe()), "running": False, "dns": "", "url": "", "error": ""}
    if not st["installed"]:
        st["error"] = "Tailscale ist auf diesem PC nicht installiert."
        return st
    code, out = _ts("status", "--json", timeout=10)
    try:
        data = json.loads(out)
    except Exception:
        st["error"] = out[:300] or "Tailscale antwortet nicht."
        return st
    st["running"] = data.get("BackendState") == "Running"
    dns = ((data.get("Self") or {}).get("DNSName") or "").rstrip(".")
    st["dns"] = dns
    if dns:
        st["url"] = f"https://{dns}"
    if not st["running"]:
        st["error"] = "Tailscale ist nicht angemeldet – bitte die Tailscale-App öffnen und anmelden."
    return st


def serve_on(port):
    """Nova im Tailscale-Netz per HTTPS freigeben. -> (ok, url_oder_hinweis, link_zum_freischalten)"""
    st = tailscale_status()
    if not st["installed"] or not st["running"]:
        return False, st["error"], ""
    code, out = _ts("serve", "--bg", "--yes", f"http://127.0.0.1:{port}", timeout=25)
    if code != 0 and "unknown flag" in out.lower():                    # ältere Tailscale-Versionen ohne --yes
        code, out = _ts("serve", "--bg", f"http://127.0.0.1:{port}", timeout=25)
    link = ""
    m = re.search(r"https://login\.tailscale\.com/\S+", out)
    if m:
        link = m.group(0).rstrip(".")
    if code == 0:
        return True, st["url"], ""
    if link:
        return False, ("Einmalig nötig: In Tailscale müssen HTTPS-Zertifikate eingeschaltet werden. "
                       "Öffnen Sie den Link, bestätigen Sie, und klicken Sie dann erneut auf „Aktivieren“."), link
    return False, f"Tailscale-Freigabe fehlgeschlagen: {out[:300]}", ""


def serve_off():
    code, out = _ts("serve", "--https=443", "off", timeout=15)
    if code != 0:
        code, out = _ts("serve", "reset", timeout=15)
    return code == 0, out


# --------------------------------------------------------------------------
# PIN-Anmeldung
# --------------------------------------------------------------------------
class Sessions:
    """Angemeldete Geräte (Token im Cookie), dauerhaft in einer Datei."""
    COOKIE = "nova_session"

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.fails = []                     # Zeitpunkte falscher PINs (Bremse gegen Durchprobieren)
        try:
            self.tokens = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.tokens = {}

    def _save(self):
        try:
            self.path.write_text(json.dumps(self.tokens), encoding="utf-8")
        except OSError:
            pass

    def valid(self, token):
        return bool(token) and token in self.tokens

    def blocked_for(self):
        now = time.time()
        self.fails = [t for t in self.fails if now - t < 300]
        if len(self.fails) >= 5:
            return int(300 - (now - self.fails[-5])) + 1
        return 0

    def login(self, pin, expected, device=""):
        """-> (token oder None, fehlertext)"""
        with self.lock:
            wait = self.blocked_for()
            if wait:
                return None, f"Zu viele falsche Versuche. Bitte in {wait} Sekunden erneut."
            if not expected or not secrets.compare_digest(str(pin).strip(), str(expected)):
                self.fails.append(time.time())
                return None, "Falsche PIN."
            token = secrets.token_urlsafe(32)
            self.tokens[token] = {"since": int(time.time()), "device": device[:120]}
            self._save()
            return token, ""

    def logout_all(self):
        with self.lock:
            self.tokens = {}
            self._save()


def new_pin():
    return f"{secrets.randbelow(10**6):06d}"


LOOPBACK = ("127.0.0.1", "localhost", "::1", "")


def is_remote(host, headers, client=None):
    """Kommt die Anfrage nicht vom PC selbst? (über Tailscale, aus dem Heimnetz oder sonst von außen)"""
    h = {k.lower(): v for k, v in headers.items()}
    if "tailscale-user-login" in h or "x-forwarded-for" in h or "x-forwarded-host" in h:
        return True
    if client is not None and str(client).lower() not in LOOPBACK and not str(client).startswith("127."):
        return True                                  # Absender-IP ist nicht der PC selbst
    host = (host or "").split(":")[0].strip("[]").lower()
    return host not in LOOPBACK


def lan_ip():
    """IP-Adresse des PCs im Heimnetz (es wird dabei nichts verschickt)."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.254.254.254", 1))
        ip = s.getsockname()[0]
    except OSError:
        ip = ""
    finally:
        s.close()
    if not ip or ip.startswith("127."):
        try:
            ip = next((a for a in socket.gethostbyname_ex(socket.gethostname())[2] if not a.startswith("127.")), "")
        except OSError:
            ip = ""
    return ip


def new_token():
    return secrets.token_urlsafe(24)
