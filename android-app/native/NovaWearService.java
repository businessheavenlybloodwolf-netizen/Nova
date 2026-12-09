package de.nova.assistent;

import com.google.android.gms.wearable.MessageEvent;
import com.google.android.gms.wearable.WearableListenerService;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Empfängt Fragen der Nova-Uhr. Läuft die App gerade nicht, sagt sie der Uhr sofort Bescheid (die fragt dann Claude direkt). */
public class NovaWearService extends WearableListenerService {

    @Override
    public void onMessageReceived(MessageEvent ev) {
        String path = ev.getPath();
        if (NovaWearPlugin.W_VERSION_REPLY.equals(path)) {          // Uhr meldet ihre Nova-Version
            NovaWearPlugin.onVersion(ev.getSourceNodeId(), new String(ev.getData(), StandardCharsets.UTF_8));
            return;
        }
        if (NovaWearPlugin.W_STATUS.equals(path)) {                 // Uhr meldet den Stand des Updates
            NovaWearPlugin.onWatchStatus(new String(ev.getData(), StandardCharsets.UTF_8));
            return;
        }
        if (!NovaWearPlugin.ASK.equals(path)) return;
        String json = new String(ev.getData(), StandardCharsets.UTF_8);
        if (NovaWearPlugin.deliver(ev.getSourceNodeId(), json)) return;
        try {
            String id = new JSONObject(json).optString("id");
            NovaWearPlugin.send(this, ev.getSourceNodeId(), NovaWearPlugin.OFFLINE, new JSONObject().put("id", id));
        } catch (Exception ignored) {}
    }
}
