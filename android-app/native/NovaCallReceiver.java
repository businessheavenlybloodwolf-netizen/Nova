package de.nova.assistent;

import android.app.NotificationManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import androidx.core.content.ContextCompat;
import org.json.JSONObject;

/** "Ablehnen" aus der Anruf-Benachrichtigung und Neustart des Dienstes nach dem Einschalten des Handys. */
public class NovaCallReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context ctx, Intent intent) {
        String a = intent.getAction();
        SharedPreferences p = NovaCallService.prefs(ctx);
        if (Intent.ACTION_BOOT_COMPLETED.equals(a) || "android.intent.action.MY_PACKAGE_REPLACED".equals(a)
                || "de.nova.assistent.START".equals(a)) {
            if (p.getBoolean("enabled", false)) {
                try { ContextCompat.startForegroundService(ctx, new Intent(ctx, NovaCallService.class)); } catch (Exception ignored) {}
            }
            return;
        }
        if (NovaCallService.ACTION_DECLINE.equals(a)) {
            ctx.getSystemService(NotificationManager.class).cancel(NovaCallService.ID_CALL);
            String ringing = p.getString("ringing", "");
            p.edit().remove("ringing").apply();
            if (ringing.isEmpty()) return;
            final PendingResult pr = goAsync();
            new Thread(() -> {
                try {
                    JSONObject call = new JSONObject(ringing);
                    JSONObject msg = new JSONObject();
                    msg.put("t", "call_answer");
                    msg.put("rid", call.optString("id"));
                    msg.put("answered", false);
                    NovaCrypto.publish(p.getString("server", ""), p.getString("rid", ""), p.getString("key", ""), msg);
                } catch (Exception ignored) {
                } finally {
                    pr.finish();
                }
            }).start();
        }
    }
}
