"""
Text für die Sprachausgabe vorbereiten und satzweise aufteilen.

- clean_for_speech(): entfernt Markdown, Emojis und URLs und macht Zahlen/Einheiten sprechbar
  ("8 °C" -> "8 Grad", "3.5" -> "3,5", "14:30 Uhr" -> "14 Uhr 30", "20 km/h" -> "20 Kilometer pro Stunde").
- SentenceSplitter: bekommt Text stückweise (Streaming) und gibt fertige Sätze heraus, damit die
  Sprachausgabe schon beim ersten Satz starten kann.
"""
import random
import re

UNITS = [
    (r"°\s?C\b", " Grad"), (r"°\s?F\b", " Grad Fahrenheit"), (r"°", " Grad"),
    (r"\bkm/h\b", " Kilometer pro Stunde"), (r"\bm/s\b", " Meter pro Sekunde"),
    (r"\bkWh\b", " Kilowattstunden"), (r"\bkW\b", " Kilowatt"), (r"\bkm\b", " Kilometer"),
    (r"\bcm\b", " Zentimeter"), (r"\bmm\b", " Millimeter"), (r"\bkg\b", " Kilo"), (r"\bmg\b", " Milligramm"),
    (r"\bGB\b", " Gigabyte"), (r"\bMB\b", " Megabyte"), (r"\bTB\b", " Terabyte"), (r"\bGHz\b", " Gigahertz"),
    (r"\bMHz\b", " Megahertz"), (r"\bfps\b", " FPS"), (r"\bml\b", " Milliliter"), (r"\bhPa\b", " Hektopascal"),
    (r"%", " Prozent"), (r"‰", " Promille"),
]
ABBREV = [
    (r"\bz\.\s?B\.", "zum Beispiel"), (r"\bd\.\s?h\.", "das heißt"), (r"\bu\.\s?a\.", "unter anderem"),
    (r"\bca\.", "circa"), (r"\bbzw\.", "beziehungsweise"), (r"\busw\.", "und so weiter"), (r"\bggf\.", "gegebenenfalls"),
    (r"\bevtl\.", "eventuell"), (r"\binkl\.", "inklusive"), (r"\bNr\.", "Nummer"), (r"\bmax\.", "maximal"),
    (r"\bmin\.", "mindestens"), (r"\bStd\.", "Stunden"), (r"\bMio\.", "Millionen"), (r"\bMrd\.", "Milliarden"),
]
EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF⬀-⯿️‍]+")


def clean_for_speech(text):
    t = text or ""
    t = re.sub(r"```.*?```", " ", t, flags=re.S)                       # Code-Blöcke
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)                          # Bilder
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)                       # [Text](Link) -> Text
    t = re.sub(r"https?://\S+|www\.\S+", "", t)                          # URLs nicht vorlesen
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)                  # Überschriften
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.M)                       # Aufzählungspunkte
    t = re.sub(r"^\s*\d+\.\s+(?=\D)", "", t, flags=re.M)                 # nummerierte Listen
    # Zeilen ohne Satzzeichen (Listen, Überschriften) bekommen eine Sprechpause
    t = re.sub(r"(?<![.!?:,;])\n+(?=\s*\S)", ". ", t.strip())
    t = re.sub(r"[*_#>|~]", "", t)
    t = EMOJI.sub("", t)
    for pat, rep in ABBREV:
        t = re.sub(pat, rep, t)
    t = re.sub(r"(\d{1,2}):(\d{2})\s*Uhr", lambda m: f"{int(m.group(1))} Uhr {int(m.group(2)) or ''}".strip(), t)
    t = re.sub(r"(\d)\.(\d)", r"\1,\2", t)                               # 3.5 -> 3,5 (deutsch)
    t = re.sub(r"(\d)\s*[-–]\s*(\d)", r"\1 bis \2", t)                    # 2-3 -> 2 bis 3
    t = re.sub(r"(\d[\d.,]*)\s?(Mio|Mrd)\b\.?", lambda m: f"{m.group(1)} {'Millionen' if m.group(2) == 'Mio' else 'Milliarden'}", t)
    t = re.sub(r"(?<!\w)([$€£])\s?(\d[\d.,]*)", lambda m: f"{m.group(2)} {CURRENCY[m.group(1)]}", t)
    t = re.sub(r"(\d[\d.,]*)\s?([€$£])", lambda m: f"{m.group(1)} {CURRENCY[m.group(2)]}", t)
    t = re.sub(r"\s?([€$£])", lambda m: " " + CURRENCY[m.group(1)], t)
    for pat, rep in UNITS:
        t = re.sub(pat, rep, t)
    t = re.sub(r"\(\s*\)", "", t)
    t = re.sub(r"\b(Quellen?|Links?)\s*:\s*$", "", t.strip())
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


CURRENCY = {"$": "Dollar", "€": "Euro", "£": "Pfund"}

# Satzende: . ! ? … gefolgt von Leerzeichen/Zeilenende – aber nicht nach Zahlen wie "3." in "am 3. Mai"
# oder Abkürzungen wie "z. B."
_NO_SPLIT = re.compile(r"(\b(z|d|u|bzw|ca|usw|ggf|evtl|inkl|Nr|max|min|Std|Mio|Mrd|Dr|Hr|Fr|St|vs|bspw|ebd|o|a)\.|\b\d{1,2}\.)$",
                       re.I)


class SentenceSplitter:
    def __init__(self, min_len=12):
        self.buf = ""
        self.min_len = min_len

    def feed(self, text):
        """Fügt Text hinzu und gibt alle jetzt fertigen Sätze zurück."""
        self.buf += text or ""
        out = []
        start = 0
        for m in re.finditer(r"[.!?…]+[\"'»“)]*(?=\s)|\n{2,}", self.buf):
            end = m.end()
            piece = self.buf[start:end].strip()
            if not piece:
                start = end
                continue
            if _NO_SPLIT.search(piece) or re.search(r"(^|\s)\w\.$", piece) or len(piece) < self.min_len:
                continue                       # zu kurz / Abkürzung -> mit dem nächsten Satz zusammen
            out.append(piece)
            start = end
        self.buf = self.buf[start:]
        return out

    def flush(self):
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []


FILLERS = {
    "web": ["Einen Moment, Sir, ich sehe nach.", "Ich prüfe das sofort, Sir.", "Sehr wohl, ich konsultiere das Netz.",
            "Einen Augenblick bitte, ich recherchiere.", "Ich sehe nach, Sir."],
    "files": ["Einen Moment, Sir, ich durchsuche Ihre Ordner.", "Ich sehe auf Ihrem Rechner nach, Sir.",
              "Sehr wohl, ich suche die Datei."],
    "slow": ["Einen Moment, Sir.", "Sofort.", "Einen Augenblick."],
}


def filler(kind):
    return random.choice(FILLERS.get(kind, FILLERS["slow"]))
