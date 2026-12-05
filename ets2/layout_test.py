"""Vergleicht die Byte-Positionen aus layout_check.exe (echter Plugin-Header) mit ets2.FIELDS."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ets2

got = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
bad = [f"{k}: Nova {ets2.FIELDS[k][0]}, Plugin {got[k]}" for k in ets2.FIELDS if got.get(k) != ets2.FIELDS[k][0]]
if got["__revision"] != ets2.PLUGIN_REVISION:
    bad.append(f"Revision: Nova {ets2.PLUGIN_REVISION}, Plugin {got['__revision']}")
if got["__size"] > 32 * 1024 or ets2.READ_SIZE > got["__size"]:
    bad.append(f"Größe {got['__size']} passt nicht")
print(f"Plugin-Revision {got['__revision']}, Struktur {got['__size']} Bytes, {len(ets2.FIELDS)} Felder geprüft")
if bad:
    print("ABWEICHUNGEN:\n  " + "\n  ".join(bad))
    sys.exit(1)
print("Alle Positionen stimmen.")
