package de.nova.assistent;

import android.app.NotificationManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.util.Log;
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
            Rights.heal(ctx);                                  // mit ADB-Rechten: Bedienhilfe & Benachrichtigungen wieder an
            if (Intent.ACTION_BOOT_COMPLETED.equals(a) && Rights.adb(ctx) && p.getBoolean("adbBoot", true))
                Rights.adbWifi(ctx, true);                     // PC kann sich nach dem Neustart wieder per ADB verbinden
            if (p.getBoolean("enabled", false)) {
                try { ContextCompat.startForegroundService(ctx, new Intent(ctx, NovaCallService.class)); } catch (Exception ignored) {}
            }
            return;
        }
        if (NovaCallService.ACTION_DECLINE.equals(a)) {
            ctx.getSystemService(NotificationManager.class).cancel(NovaCallService.ID_CALL);
            String ringing = p.getString("ringing", "");
            p.edit().remove("ringing").apply();
            if (ringing.isEmpty()) { Log.w("NovaCall", "Ablehnen: kein klingelnder Anruf"); return; }
            final PendingResult pr = goAsync();
            new Thread(() -> {
                try {
                    JSONObject call = new JSONObject(ringing);
                    JSONObject msg = new JSONObject();
                    msg.put("t", "call_answer");
                    msg.put("rid", call.optString("id"));
                    msg.put("answered", false);
                    Exception last = null;
                    for (int i = 0; i < 3; i++) {             // Netz/Vermittlung kurz weg -> nochmal versuchen
                        try {
                            NovaCrypto.publish(p.getString("server", ""), p.getString("rid", ""), p.getString("key", ""), new JSONObject(msg.toString()));
                            Log.i("NovaCall", "Ablehnen gesendet");
                            last = null;
                            break;
                        } catch (Exception e) {
                            last = e;
                            Log.w("NovaCall", "Ablehnen senden fehlgeschlagen: " + e);
                            try { Thread.sleep(2000L * (i + 1)); } catch (InterruptedException ie) { break; }
                        }
                    }
                    if (last != null) Log.w("NovaCall", "Ablehnen endgültig fehlgeschlagen");
                } catch (Exception e) {
                    Log.w("NovaCall", "Ablehnen: " + e);
                } finally {
                    pr.finish();
                }
            }).start();
        }
    }
}
