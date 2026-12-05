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
