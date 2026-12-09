package de.nova.assistent;

import android.content.Context;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.google.android.gms.tasks.Tasks;
import com.google.android.gms.wearable.Node;
import com.google.android.gms.wearable.PutDataMapRequest;
import com.google.android.gms.wearable.Wearable;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;
import android.net.Uri;
import com.google.android.gms.wearable.ChannelClient;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;

/**
 * Brücke zur Nova-Uhr-App (Wear OS). Die Uhr schickt eine Frage, die Handy-App beantwortet sie
 * mit ihrem normalen Gehirn (PC, Claude, Gemini) und schickt die Antwort zurück.
 * Außerdem bekommt die Uhr von hier Claude-Key, Name, Persönlichkeit und Gedächtnis, damit sie
 * auch ohne Handy direkt mit Claude sprechen kann.
 */
@CapacitorPlugin(name = "NovaWear")
public class NovaWearPlugin extends Plugin {

    /** Alle lebenden Ansichten (Hauptfenster und Overlay); die Uhr-Frage geht an eine, die zuhört. */
    private static final List<NovaWearPlugin> ALIVE = new CopyOnWriteArrayList<>();

    static final String ASK = "/nova/ask", ACK = "/nova/ack", REPLY = "/nova/reply", OFFLINE = "/nova/offline", CONFIG = "/nova/config";

    @Override
    public void load() {
        ALIVE.add(0, this);
    }

    @Override
    protected void handleOnDestroy() {
        ALIVE.remove(this);
    }

    /** Frage von der Uhr an die App weitergeben. false = keine App-Ansicht hört gerade zu. */
    static boolean deliver(String node, String json) {
        for (NovaWearPlugin p : ALIVE) {
            if (!p.hasListeners("ask")) continue;
            try {
                JSObject o = new JSObject(json);
                o.put("node", node);
                p.notifyListeners("ask", o);
                return true;
            } catch (Exception ignored) {}
        }
        return false;
    }

    static void send(Context c, String node, String path, JSONObject body) {
        Wearable.getMessageClient(c).sendMessage(node, path, body.toString().getBytes(StandardCharsets.UTF_8));
    }

    /** Die App hat die Frage angenommen (die Uhr wartet dann geduldig auf die Antwort). */
    @PluginMethod
    public void ack(PluginCall call) {
        try {
            send(getContext(), call.getString("node", ""), ACK, new JSONObject().put("id", call.getString("id", "")));
        } catch (Exception ignored) {}
        call.resolve();
    }

    /** Antwort an die Uhr. */
    @PluginMethod
    public void reply(PluginCall call) {
        try {
            JSONObject b = new JSONObject().put("id", call.getString("id", "")).put("text", call.getString("text", ""))
                    .put("error", call.getBoolean("error", false));
            send(getContext(), call.getString("node", ""), REPLY, b);
        } catch (Exception ignored) {}
        call.resolve();
    }

    /** Einstellungen für die Uhr bereitstellen (Key, Name, Persönlichkeit, Gedächtnis …) als JSON-Text. */
    @PluginMethod
    public void syncConfig(PluginCall call) {
        String json = call.getString("json", "{}");
        PutDataMapRequest r = PutDataMapRequest.create(CONFIG);
        r.getDataMap().putString("json", json);
        Wearable.getDataClient(getContext()).putDataItem(r.asPutDataRequest().setUrgent())
                .addOnSuccessListener(d -> call.resolve())
                .addOnFailureListener(e -> call.reject(e.getMessage()));
    }

    // ---------------- Uhr-App über das Handy aktualisieren (APK per Bluetooth an die Uhr) ----------------
    static final String W_VERSION = "/nova/version", W_VERSION_REPLY = "/nova/version_reply", W_APK = "/nova/apk", W_STATUS = "/nova/update";
    private static final Map<String, String[]> VERSIONS = new ConcurrentHashMap<>();     // Knoten -> {json}
    private static final Map<String, CountDownLatch> WAIT = new ConcurrentHashMap<>();

    /** Antwort der Uhr auf die Versionsabfrage (kommt über NovaWearService). */
    static void onVersion(String node, String json) {
        VERSIONS.put(node, new String[]{json});
        CountDownLatch l = WAIT.get(node);
        if (l != null) l.countDown();
    }

    /** Statusmeldung der Uhr während des Updates (empfangen, bereit, installiert, Fehler). */
    static void onWatchStatus(String json) {
        for (NovaWearPlugin p : ALIVE) {
            try { p.notifyListeners("watchUpdate", new JSObject(json)); } catch (Exception ignored) {}
        }
    }

    private void status(String state, String text) {
        JSObject o = new JSObject();
        o.put("state", state);
        o.put("text", text);
        notifyListeners("watchUpdate", o);
    }

    /** Verbundene Uhr und ihre Nova-Version. version leer = Uhr-App zu alt (kann noch nicht übers Handy aktualisiert werden). */
    @PluginMethod
    public void watchInfo(PluginCall call) {
        new Thread(() -> {
            JSObject r = new JSObject();
            try {
                List<Node> nodes = Tasks.await(Wearable.getNodeClient(getContext()).getConnectedNodes(), 5, TimeUnit.SECONDS);
                r.put("count", nodes.size());
                if (!nodes.isEmpty()) {
                    Node n = nodes.get(0);
                    r.put("name", n.getDisplayName());
                    CountDownLatch l = new CountDownLatch(1);
                    WAIT.put(n.getId(), l);
                    VERSIONS.remove(n.getId());
                    Tasks.await(Wearable.getMessageClient(getContext()).sendMessage(n.getId(), W_VERSION, new byte[0]), 5, TimeUnit.SECONDS);
                    l.await(5, TimeUnit.SECONDS);
                    WAIT.remove(n.getId());
                    String[] v = VERSIONS.get(n.getId());
                    r.put("version", v == null ? "" : new JSONObject(v[0]).optString("version", ""));
                }
            } catch (Exception e) {
                r.put("count", 0);
            }
            call.resolve(r);
        }).start();
    }

    /** Neueste NovaWatch.apk laden und per Bluetooth an die Uhr schicken; die Uhr installiert nach einem Tipp. */
    @PluginMethod
    public void updateWatch(PluginCall call) {
        final String url = call.getString("url");
        if (url == null || !url.startsWith("https://")) { call.reject("Ungültige Adresse"); return; }
        new Thread(() -> {
            HttpURLConnection con = null;
            try {
                List<Node> nodes = Tasks.await(Wearable.getNodeClient(getContext()).getConnectedNodes(), 5, TimeUnit.SECONDS);
                if (nodes.isEmpty()) { call.reject("Keine Uhr verbunden."); return; }
                File dir = new File(getContext().getCacheDir(), "updates");
                if (!dir.exists() && !dir.mkdirs()) throw new Exception("Ordner fehlt");
                File out = new File(dir, "NovaWatch.apk");
                String current = url;
                boolean ok = false;
                for (int hop = 0; hop < 6; hop++) {
                    con = (HttpURLConnection) new URL(current).openConnection();
                    con.setInstanceFollowRedirects(false);
                    con.setConnectTimeout(20000);
                    con.setReadTimeout(30000);
                    con.setRequestProperty("User-Agent", "Nova-App");
                    int code = con.getResponseCode();
                    if (code >= 300 && code < 400) {
                        String loc = con.getHeaderField("Location");
                        con.disconnect();
                        if (loc == null || !loc.startsWith("https://")) throw new Exception("Weiterleitung ungültig");
                        current = loc;
                        continue;
                    }
                    if (code != 200) throw new Exception("HTTP " + code);
                    ok = true;
                    break;
                }
                if (!ok) throw new Exception("Zu viele Weiterleitungen");
                long total = con.getContentLengthLong(), done = 0;
                int last = -1;
                try (InputStream in = con.getInputStream(); OutputStream fo = new FileOutputStream(out)) {
                    byte[] buf = new byte[64 * 1024];
                    for (int n; (n = in.read(buf)) > 0; ) {
                        fo.write(buf, 0, n);
                        done += n;
                        int pct = total > 0 ? (int) (done * 100 / total) : -1;
                        if (pct != last && pct >= 0) { last = pct; status("download", "Lade Uhr-App … " + pct + " %"); }
                    }
                }
                if (done < 1024 * 1024 || (total > 0 && done != total)) throw new Exception("Datei unvollständig");
                Node n = nodes.get(0);
                status("sending", "Schicke Update an " + n.getDisplayName() + " … (Uhr nah am Handy lassen)");
                ChannelClient cc = Wearable.getChannelClient(getContext());
                ChannelClient.Channel ch = Tasks.await(cc.openChannel(n.getId(), W_APK), 15, TimeUnit.SECONDS);
                Tasks.await(cc.sendFile(ch, Uri.fromFile(out)), 30, TimeUnit.SECONDS);
                JSObject r = new JSObject();
                r.put("watch", n.getDisplayName());
                call.resolve(r);
            } catch (Exception e) {
                call.reject("Uhr-Update fehlgeschlagen: " + e.getMessage());
            } finally {
                if (con != null) con.disconnect();
            }
        }).start();
    }

    /** Wie viele Uhren sind gerade verbunden? */
    @PluginMethod
    public void watches(PluginCall call) {
        new Thread(() -> {
            JSObject r = new JSObject();
            try {
                List<Node> nodes = Tasks.await(Wearable.getNodeClient(getContext()).getConnectedNodes(), 5, TimeUnit.SECONDS);
                r.put("count", nodes.size());
                if (!nodes.isEmpty()) r.put("name", nodes.get(0).getDisplayName());
            } catch (Exception e) {
                r.put("count", 0);                       // keine Google-Play-Dienste / keine Uhr
            }
            call.resolve(r);
        }).start();
    }
}
