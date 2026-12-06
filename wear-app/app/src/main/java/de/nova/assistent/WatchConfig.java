package de.nova.assistent;

import android.content.Context;
import android.content.SharedPreferences;
import org.json.JSONObject;

/** Einstellungen der Uhr: kommen automatisch vom Handy (Key, Name, Persönlichkeit, Gedächtnis), Key notfalls von Hand. */
final class WatchConfig {
    static final String DEFAULT_MODEL = "claude-haiku-5-5";
    static final String DEFAULT_PERSONALITY = "Du bist {name}, ein persönlicher Assistent im Stil eines höflichen britischen Butlers. "
            + "Du siezt den Nutzer und nennst ihn \"Sir\". Antworte knapp, präzise und mit trockenem Humor.";

    private final SharedPreferences p;

    WatchConfig(Context c) {
        p = c.getSharedPreferences("nova_watch", Context.MODE_PRIVATE);
    }

    private JSONObject phone() {
        try { return new JSONObject(p.getString("phone", "{}")); } catch (Exception e) { return new JSONObject(); }
    }

    /** Einstellungen vom Handy übernehmen (nur wenn neuer als die gespeicherten). */
    void savePhone(String json) {
        try {
            JSONObject n = new JSONObject(json);
            if (n.optLong("ts") >= phone().optLong("ts")) p.edit().putString("phone", json).apply();
        } catch (Exception ignored) {}
    }

    boolean hasPhoneConfig() { return phone().length() > 0; }

    String key() {
        String k = phone().optString("key", "").trim();
        return k.isEmpty() ? ownKey() : k;
    }

    String keySource() {
        if (!phone().optString("key", "").trim().isEmpty()) return "vom Handy";
        return ownKey().isEmpty() ? "fehlt" : "selbst eingegeben";
    }

    String ownKey() { return p.getString("ownKey", "").trim(); }

    void setOwnKey(String k) { p.edit().putString("ownKey", k == null ? "" : k.trim()).apply(); }

    String name() {
        String n = phone().optString("name", "").trim();
        return n.isEmpty() ? "Nova" : n;
    }

    String model() {
        String m = phone().optString("fast", "").trim();
        return m.isEmpty() ? DEFAULT_MODEL : m;
    }

    String city() { return phone().optString("city", "").trim(); }

    String memory() { return phone().optString("memory", "").trim(); }

    /** Anrede vom Handy (Sir / Miss / Madam); feste Sätze werden passend umgeschrieben. */
    String anrede() {
        String a = phone().optString("anrede", "Sir");
        return "Miss".equals(a) || "Madam".equals(a) ? a : "Sir";
    }

    String addr(String t) {
        String a = anrede();
        return t == null || "Sir".equals(a) ? t : t.replaceAll("(?<![\\w/+=])Sir(?![\\w/+=])", a);
    }

    String personality() {
        String s = phone().optString("personality", "").trim();
        return (s.isEmpty() ? DEFAULT_PERSONALITY : s).replace("{name}", name());
    }
}
