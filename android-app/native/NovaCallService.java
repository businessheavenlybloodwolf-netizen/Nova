package de.nova.assistent;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.IBinder;
import androidx.core.app.NotificationCompat;
import androidx.core.app.ServiceCompat;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/**
 * Wartet im Hintergrund (auch bei geschlossener App) auf Anrufe von Nova am PC und lässt das Handy klingeln.
 * Die Nachrichten kommen über die verschlüsselte Fernverbindung (ntfy).
 */
public class NovaCallService extends Service {
    static final String PREFS = "nova_call";
    static final String CH_RUN = "nova_bereit";
    static final String CH_ACTION = "nova_aktion";
    static final String CH_CALL = "nova_anruf_v2";       // v2: eigener Nova-Klingelton (Ton eines Kanals ist nachträglich nicht änderbar)
    static final int ID_RUN = 1;
    static final int ID_CALL = 2;
    static final String ACTION_RING = "de.nova.assistent.RING";
    static final String ACTION_ANSWER = "de.nova.assistent.ANSWER";
    static final String ACTION_DECLINE = "de.nova.assistent.DECLINE";

    private volatile boolean running = false;
    private Thread worker;

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static void createChannels(Context c) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        NotificationChannel run = new NotificationChannel(CH_RUN, "Nova ist erreichbar", NotificationManager.IMPORTANCE_MIN);
        run.setDescription("Zeigt an, dass Nova Sie anrufen kann");
        run.setShowBadge(false);
        nm.createNotificationChannel(run);
        nm.deleteNotificationChannel("nova_anruf_v1");
        NotificationChannel act = new NotificationChannel(CH_ACTION, "Aufträge von Nova", NotificationManager.IMPORTANCE_HIGH);
        act.setDescription("Wenn Nova vom PC aus etwas auf dem Handy öffnen möchte");
        nm.createNotificationChannel(act);
        NotificationChannel call = new NotificationChannel(CH_CALL, "Anrufe von Nova", NotificationManager.IMPORTANCE_HIGH);
        call.setDescription("Klingelt mit dem Nova-Klingelton, wenn Nova Sie anruft (änderbar in den Android-Einstellungen)");
        Uri tone = ringtone(c);
        call.setSound(tone, new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
        call.enableVibration(true);
        call.setVibrationPattern(new long[]{0, 800, 600, 800, 600, 800});
        call.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        call.setBypassDnd(false);
        nm.createNotificationChannel(call);
    }

    /** Eigener Nova-Klingelton (res/raw/nova_ring), sonst der Standard-Klingelton des Handys. */
    static Uri ringtone(Context c) {
        int id = c.getResources().getIdentifier("nova_ring", "raw", c.getPackageName());
        return id != 0 ? Uri.parse("android.resource://" + c.getPackageName() + "/" + id)
                       : RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        Rights.heal(this);
        createChannels(this);
        Intent open = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE);
        Notification n = new NotificationCompat.Builder(this, CH_RUN)
                .setSmallIcon(android.R.drawable.stat_sys_phone_call)
                .setContentTitle("Nova kann Sie anrufen")
                .setContentText("Wartet auf Anrufe von Nova am PC")
                .setPriority(NotificationCompat.PRIORITY_MIN)
                .setOngoing(true)
                .setContentIntent(pi)
                .build();
        int type = Build.VERSION.SDK_INT >= 34 ? ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE : 0;
        ServiceCompat.startForeground(this, ID_RUN, n, type);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (worker == null || !worker.isAlive()) {
            running = true;
            worker = new Thread(this::loop, "nova-call-listener");
            worker.start();
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        if (worker != null) worker.interrupt();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void loop() {
        long backoff = 3000;
        while (running) {
            SharedPreferences p = prefs(this);
            String server = p.getString("server", ""), rid = p.getString("rid", ""), key = p.getString("key", "");
            if (!p.getBoolean("enabled", false) || server.isEmpty() || rid.isEmpty() || key.isEmpty()) {
                stopSelf();
                return;
            }
            String topic = "nova-" + rid + "-ph";
            String since = p.getString("since", "");
            if (since.isEmpty()) since = String.valueOf(System.currentTimeMillis() / 1000 - 30);
            HttpURLConnection con = null;
            try {
                con = (HttpURLConnection) new URL(server + "/" + topic + "/json?since=" + since).openConnection();
                con.setConnectTimeout(20000);
                con.setReadTimeout(120000);           // ntfy schickt regelmäßig "keepalive"
                BufferedReader in = new BufferedReader(new InputStreamReader(con.getInputStream(), StandardCharsets.UTF_8));
                backoff = 3000;
                String line;
                while (running && (line = in.readLine()) != null) {
                    if (line.trim().isEmpty()) continue;
                    JSONObject ev;
                    try { ev = new JSONObject(line); } catch (Exception e) { continue; }
                    if (!"message".equals(ev.optString("event"))) continue;
                    p.edit().putString("since", ev.optString("id", since)).apply();
                    JSONObject obj;
                    try { obj = NovaCrypto.open(ev.optString("message"), key, topic); } catch (Exception e) { continue; }
                    if (!"pc".equals(obj.optString("from"))) continue;
                    if (Math.abs(System.currentTimeMillis() - obj.optLong("ts", 0)) > 120000) continue;   // alte Nachricht
                    String t = obj.optString("t");
                    if ("call".equals(t)) {
                        android.util.Log.i("NovaCall", "Anruf empfangen");
                        showCall(this, obj);
                    } else if ("phone_cmd".equals(t)) {          // Nova am PC steuert das Handy
                        handleCommand(obj, server, rid, key);
                    } else if ("reminder".equals(t)) {           // Erinnerung/Termin von Nova am PC
                        showReminder(this, obj.optString("text"));
                    }
                }
            } catch (Exception e) {
                try { Thread.sleep(backoff); } catch (InterruptedException ie) { return; }
                backoff = Math.min(backoff * 2, 60000);
            } finally {
                if (con != null) con.disconnect();
            }
        }
    }

    private void handleCommand(JSONObject obj, String server, String rid, String key) {
        new Thread(() -> {
            JSONObject args = obj.optJSONObject("args");
            JSONObject res = PhoneActions.run(this, obj.optString("action"), args != null ? args : new JSONObject(), true);
            try {
                JSONObject msg = new JSONObject();
                msg.put("t", "phone_result");
                msg.put("rid", obj.optString("id"));
                msg.put("ok", res.optBoolean("ok"));
                String text = res.optString("text");
                msg.put("text", text);
                while (msg.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8).length > 2700 && text.length() > 50) {
                    text = text.substring(0, (int) (text.length() * 0.85)) + " …";   // ntfy-Grenze (4 KB nach Verschlüsselung)
                    msg.put("text", text);
                }
                for (int i = 0; i < 3; i++) {
                    try { NovaCrypto.publish(server, rid, key, new JSONObject(msg.toString())); break; }
                    catch (Exception e) { Thread.sleep(1500L * (i + 1)); }
                }
            } catch (Exception ignored) {}
        }).start();
    }

    static void showReminder(Context ctx, String text) {
        createChannels(ctx);
        Intent open = new Intent(ctx, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pi = PendingIntent.getActivity(ctx, 7, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification n = new NotificationCompat.Builder(ctx, CH_ACTION)
                .setSmallIcon(android.R.drawable.ic_popup_reminder)
                .setContentTitle("Nova – Erinnerung")
                .setContentText(text)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(text))
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setCategory(NotificationCompat.CATEGORY_REMINDER)
                .setAutoCancel(true)
                .setContentIntent(pi)
                .build();
        ctx.getSystemService(NotificationManager.class).notify(500 + (int) (System.currentTimeMillis() % 400), n);
    }

    /** Klingeln lassen (vom Dienst bei Anrufen vom PC, oder als Test aus der App). */
    static void showCall(Context ctx, JSONObject call) {
        Context self = ctx;
        createChannels(ctx);
        SharedPreferences p = prefs(ctx);
        long ringMs = Math.max(15, Math.min(90, p.getInt("ring", 45))) * 1000L;
        p.edit().putString("ringing", call.toString()).putLong("ringingUntil", System.currentTimeMillis() + ringMs).apply();
        String name = call.optString("name", "Nova");
        String reason = call.optString("reason", "");
        Intent ringI = new Intent(self, MainActivity.class).setAction(ACTION_RING).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        Intent answerI = new Intent(self, MainActivity.class).setAction(ACTION_ANSWER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        Intent declineI = new Intent(self, NovaCallReceiver.class).setAction(ACTION_DECLINE);
        int f = PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT;
        PendingIntent ringP = PendingIntent.getActivity(self, 1, ringI, f);
        PendingIntent answerP = PendingIntent.getActivity(self, 2, answerI, f);
        PendingIntent declineP = PendingIntent.getBroadcast(self, 3, declineI, f);
        NotificationCompat.Builder b = new NotificationCompat.Builder(self, CH_CALL)
                .setSmallIcon(android.R.drawable.stat_sys_phone_call)
                .setContentTitle(name + " ruft an")
                .setContentText(reason.isEmpty() ? "Tippen zum Annehmen" : reason)
                .setPriority(NotificationCompat.PRIORITY_MAX)
                .setCategory(NotificationCompat.CATEGORY_CALL)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setFullScreenIntent(ringP, true)
                .setContentIntent(ringP)
                .setOngoing(true)
                .setAutoCancel(true)
                .setTimeoutAfter(ringMs)
                .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Ablehnen", declineP)
                .addAction(android.R.drawable.sym_action_call, "Annehmen", answerP);
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            b.setSound(ringtone(self)).setVibrate(new long[]{0, 800, 600, 800});
        }
        Notification n = b.build();
        n.flags |= Notification.FLAG_INSISTENT;        // Klingelton wiederholen, bis angenommen/abgelehnt
        self.getSystemService(NotificationManager.class).notify(ID_CALL, n);
    }
}
