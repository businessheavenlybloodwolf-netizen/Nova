package de.nova.assistent;

import android.content.Context;
import com.google.android.gms.tasks.Tasks;
import com.google.android.gms.wearable.CapabilityClient;
import com.google.android.gms.wearable.CapabilityInfo;
import com.google.android.gms.wearable.MessageClient;
import com.google.android.gms.wearable.MessageEvent;
import com.google.android.gms.wearable.Node;
import com.google.android.gms.wearable.Wearable;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Das Gehirn der Uhr:
 * 1. Ist das Handy mit Nova erreichbar, beantwortet die Handy-App die Frage (mit PC, Gedächtnis, Handy-Steuerung …).
 * 2. Sonst fragt die Uhr Claude direkt (über WLAN/LTE der Uhr oder das Internet des Handys per Bluetooth).
 */
final class NovaBrain implements MessageClient.OnMessageReceivedListener {

    interface Status { void on(String label); }

    static final class Answer {
        final String text, via;
        final boolean error, cancelled;
        Answer(String text, String via, boolean error, boolean cancelled) {
            this.text = text; this.via = via; this.error = error; this.cancelled = cancelled;
        }
    }

    private static final String ASK = "/nova/ask", ACK = "/nova/ack", REPLY = "/nova/reply", OFFLINE = "/nova/offline";
    private static final String CAPABILITY = "nova_phone";

    private static final class Pending {
        final CountDownLatch ack = new CountDownLatch(1), done = new CountDownLatch(1);
        volatile boolean offline, error;
        volatile String text;
    }

    private final Context ctx;
    private final WatchConfig cfg;
    private final Map<String, Pending> pending = new ConcurrentHashMap<>();
    private final List<String[]> history = new ArrayList<>();      // {role, text}
    private volatile boolean cancelled;
    private volatile HttpURLConnection conn;

    NovaBrain(Context ctx, WatchConfig cfg) {
        this.ctx = ctx.getApplicationContext();
        this.cfg = cfg;
    }

    /** Antworten vom Handy. */
    @Override
    public void onMessageReceived(MessageEvent ev) {
        try {
            JSONObject o = new JSONObject(new String(ev.getData(), StandardCharsets.UTF_8));
            Pending p = pending.get(o.optString("id"));
            if (p == null) return;
            switch (ev.getPath()) {
                case ACK: p.ack.countDown(); break;
                case OFFLINE: p.offline = true; p.ack.countDown(); p.done.countDown(); break;
                case REPLY:
                    p.text = o.optString("text", ""); p.error = o.optBoolean("error", false);
                    p.ack.countDown(); p.done.countDown(); break;
                default: break;
            }
        } catch (Exception ignored) {}
    }

    void cancel() {
        cancelled = true;
        HttpURLConnection c = conn;
        if (c != null) try { c.disconnect(); } catch (Exception ignored) {}
    }

    void clearHistory() {
        synchronized (history) { history.clear(); }
    }

    /** Läuft im Hintergrund-Thread. */
    Answer ask(String text, Status st) {
        cancelled = false;
        Answer a = askPhone(text, st);
        if (a == null && !cancelled) a = askClaude(text, st);
        if (a == null || cancelled) return new Answer("", "", false, true);
        if (!a.error && !a.text.isEmpty()) {
            synchronized (history) {
                history.add(new String[]{"user", text});
                history.add(new String[]{"assistant", a.text});
                while (history.size() > 12) history.remove(0);
            }
        }
        return a;
    }

    /** Ist ein Handy mit Nova in Reichweite? (für die Anzeige) */
    String phoneName() {
        Node n = phoneNode();
        return n == null ? null : n.getDisplayName();
    }

    private Node phoneNode() {
        try {
            CapabilityInfo info = Tasks.await(Wearable.getCapabilityClient(ctx).getCapability(CAPABILITY, CapabilityClient.FILTER_REACHABLE), 3, TimeUnit.SECONDS);
            Set<Node> nodes = info.getNodes();
            Node best = null;
            for (Node n : nodes) if (best == null || n.isNearby()) best = n;
            return best;
        } catch (Exception e) {
            return null;
        }
    }

    /** null = Handy nicht erreichbar oder Nova-App läuft dort nicht -> Claude direkt. */
    private Answer askPhone(String text, Status st) {
        st.on("verbinde mit Handy");
        Node node = phoneNode();
        if (node == null || cancelled) return null;
        String id = UUID.randomUUID().toString();
        Pending p = new Pending();
        pending.put(id, p);
        try {
            byte[] body = new JSONObject().put("id", id).put("text", text).toString().getBytes(StandardCharsets.UTF_8);
            Tasks.await(Wearable.getMessageClient(ctx).sendMessage(node.getId(), ASK, body), 5, TimeUnit.SECONDS);
            if (!p.ack.await(6, TimeUnit.SECONDS) || p.offline) return null;
            st.on("Handy denkt nach");
            long end = System.currentTimeMillis() + 150_000;      // PC-Aufträge können dauern
            while (!p.done.await(400, TimeUnit.MILLISECONDS)) {
                if (cancelled) return null;
                if (System.currentTimeMillis() > end) { st.on("Handy antwortet nicht"); return null; }
            }
            if (p.offline) return null;
            String t = p.text == null ? "" : p.text.trim();
            return new Answer(t, "Handy", p.error, false);
        } catch (Exception e) {
            return null;
        } finally {
            pending.remove(id);
        }
    }

    private String systemPrompt() {
        StringBuilder s = new StringBuilder(cfg.personality());
        s.append("\n\nDu läufst gerade als App auf der Smartwatch des Nutzers; das Handy ist nicht erreichbar. ")
         .append("Die Eingaben kommen aus einer Spracherkennung und können Hörfehler enthalten – interpretiere sie sinnvoll. ")
         .append("Antworte sehr knapp in 1-3 kurzen Sätzen, ohne Markdown, Listen oder Emojis – alles wird auf der Uhr vorgelesen. ")
         .append("Handy und PC kannst du von hier aus nicht steuern; sag das kurz, falls der Nutzer danach fragt. ")
         .append("Für aktuelle Infos (Wetter, Nachrichten, Öffnungszeiten, Ergebnisse) suchst du im Web und fasst in eigenen Worten zusammen.");
        s.append("\n\nAktuelle Zeit: ").append(new SimpleDateFormat("EEEE, d. MMMM yyyy, HH:mm", Locale.GERMANY).format(new Date())).append(" Uhr.");
        if (!cfg.city().isEmpty()) s.append("\nDer Nutzer wohnt in/bei ").append(cfg.city()).append('.');
        if (!cfg.memory().isEmpty()) s.append('\n').append(cfg.memory());
        return s.toString();
    }

    private Answer askClaude(String text, Status st) {
        String key = cfg.key();
        if (key.isEmpty()) {
            return new Answer("Ich erreiche das Handy nicht und habe keinen Claude-Key, Sir. Öffnen Sie Nova einmal auf dem Handy – "
                    + "dann bekomme ich den Key automatisch. Oder halten Sie die Kugel gedrückt und tragen ihn selbst ein.", "", true, false);
        }
        st.on("fragt Claude");
        try {
            JSONArray messages = new JSONArray();
            synchronized (history) {
                for (String[] h : history) messages.put(new JSONObject().put("role", h[0]).put("content", h[1]));
            }
            messages.put(new JSONObject().put("role", "user").put("content", text));
            JSONObject search = new JSONObject().put("type", "web_search_20250305").put("name", "web_search").put("max_uses", 2);
            if (!cfg.city().isEmpty()) {
                search.put("user_location", new JSONObject().put("type", "approximate").put("city", cfg.city())
                        .put("country", "DE").put("timezone", "Europe/Berlin"));
            }
            StringBuilder reply = new StringBuilder();
            for (int round = 0; round < 4 && !cancelled; round++) {
                JSONObject body = new JSONObject().put("model", cfg.model()).put("max_tokens", 700)
                        .put("system", systemPrompt()).put("tools", new JSONArray().put(search)).put("messages", messages);
                JSONObject res = post(key, body);
                JSONArray content = res.optJSONArray("content");
                if (content == null) content = new JSONArray();
                for (int i = 0; i < content.length(); i++) {
                    JSONObject b = content.getJSONObject(i);
                    if ("text".equals(b.optString("type"))) reply.append(b.optString("text"));
                    if ("server_tool_use".equals(b.optString("type"))) st.on("sucht im Netz");
                }
                messages.put(new JSONObject().put("role", "assistant").put("content", content));
                String stop = res.optString("stop_reason");
                if ("refusal".equals(stop) && reply.length() == 0) reply.append("Dabei kann ich leider nicht helfen, Sir.");
                if (!"pause_turn".equals(stop)) break;          // Websuche läuft sonst weiter
            }
            if (cancelled) return null;
            String t = reply.toString().trim();
            return new Answer(t.isEmpty() ? "Dazu habe ich gerade keine Antwort, Sir." : t, "Claude", false, false);
        } catch (ApiError e) {
            if (cancelled) return null;
            return new Answer(e.friendly(), "", true, false);
        } catch (IOException e) {
            if (cancelled) return null;
            return new Answer("Keine Internetverbindung, Sir. Weder das Handy noch Claude sind gerade erreichbar.", "", true, false);
        } catch (Exception e) {
            if (cancelled) return null;
            return new Answer("Da ist etwas schiefgegangen: " + e.getMessage(), "", true, false);
        }
    }

    private static final class ApiError extends Exception {
        final int status;
        ApiError(int status, String body) { super(body); this.status = status; }
        String friendly() {
            if (status == 401 || status == 403) return "Der Claude-Key wird abgelehnt, Sir. Bitte prüfen Sie ihn in der Handy-App.";
            if (status == 429) return "Claude meldet zu viele Anfragen, Sir. Bitte gleich nochmal versuchen.";
            if (status == 529 || status == 503 || status == 500) return "Claude ist gerade überlastet, Sir. Bitte gleich nochmal versuchen.";
            if (status == 400 && getMessage() != null && getMessage().contains("credit")) return "Das Claude-Guthaben ist aufgebraucht, Sir.";
            return "Claude meldet einen Fehler (" + status + "), Sir.";
        }
    }

    private JSONObject post(String key, JSONObject body) throws Exception {
        for (int attempt = 0; ; attempt++) {
            HttpURLConnection c = (HttpURLConnection) new URL("https://api.anthropic.com/v1/messages").openConnection();
            conn = c;
            try {
                c.setRequestMethod("POST");
                c.setConnectTimeout(15_000);
                c.setReadTimeout(90_000);
                c.setDoOutput(true);
                c.setRequestProperty("content-type", "application/json");
                c.setRequestProperty("x-api-key", key);
                c.setRequestProperty("anthropic-version", "2023-06-01");
                try (OutputStream os = c.getOutputStream()) { os.write(body.toString().getBytes(StandardCharsets.UTF_8)); }
                int code = c.getResponseCode();
                String txt = read(code < 400 ? c.getInputStream() : c.getErrorStream());
                if (code < 400) return new JSONObject(txt);
                if ((code == 529 || code == 503) && attempt < 2 && !cancelled) { Thread.sleep(1500L * (attempt + 1)); continue; }
                throw new ApiError(code, txt);
            } finally {
                conn = null;
                c.disconnect();
            }
        }
    }

    private static String read(InputStream in) throws IOException {
        if (in == null) return "";
        try (InputStream i = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            for (int n; (n = i.read(buf)) > 0; ) out.write(buf, 0, n);
            return out.toString("UTF-8");
        }
    }
}
