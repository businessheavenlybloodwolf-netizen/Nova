package de.nova.assistent;

import android.content.Context;
import android.net.Uri;
import com.google.android.gms.wearable.ChannelClient;
import com.google.android.gms.wearable.MessageEvent;
import com.google.android.gms.wearable.Wearable;
import com.google.android.gms.wearable.WearableListenerService;
import java.io.File;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Läuft auch, wenn die Uhr-App zu ist: Versionsabfrage vom Handy und Empfang eines Updates (NovaWatch.apk). */
public class WatchListener extends WearableListenerService {

    @Override
    public void onMessageReceived(MessageEvent ev) {
        if (!WatchUpdate.VERSION.equals(ev.getPath())) return;
        try {
            byte[] b = new JSONObject().put("version", WatchUpdate.version(this)).put("pending", WatchUpdate.pending(this))
                    .toString().getBytes(StandardCharsets.UTF_8);
            Wearable.getMessageClient(this).sendMessage(ev.getSourceNodeId(), WatchUpdate.VERSION_REPLY, b);
        } catch (Exception ignored) {}
    }

    @Override
    public void onChannelOpened(ChannelClient.Channel ch) {
        if (!WatchUpdate.APK_PATH.equals(ch.getPath())) return;
        getSharedPreferences("nova_watch", Context.MODE_PRIVATE).edit().putString("updateFrom", ch.getNodeId()).apply();
        File tmp = new File(getFilesDir(), "update.part");
        tmp.delete();
        WatchUpdate.report(this, "receiving", "Uhr empfängt das Update …");
        Wearable.getChannelClient(this).receiveFile(ch, Uri.fromFile(tmp), false);
    }

    @Override
    public void onInputClosed(ChannelClient.Channel ch, int reason, int appError) {
        if (!WatchUpdate.APK_PATH.equals(ch.getPath())) return;
        File tmp = new File(getFilesDir(), "update.part"), dst = WatchUpdate.file(this);
        if (reason != ChannelClient.ChannelCallback.CLOSE_REASON_NORMAL || tmp.length() < 1024 * 1024) {
            tmp.delete();
            WatchUpdate.report(this, "error", "Übertragung zur Uhr abgebrochen – nochmal versuchen (Uhr nah ans Handy).");
            return;
        }
        dst.delete();
        if (!tmp.renameTo(dst)) {
            WatchUpdate.report(this, "error", "Update ließ sich auf der Uhr nicht speichern.");
            return;
        }
        WatchUpdate.notifyReady(this);
        WatchUpdate.report(this, "ready", "Update ist auf der Uhr – dort auf die Meldung „Nova-Update bereit“ tippen.");
        Wearable.getChannelClient(this).close(ch);
    }
}
