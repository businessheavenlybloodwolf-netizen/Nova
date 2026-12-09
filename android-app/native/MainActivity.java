package de.nova.assistent;

import android.app.KeyguardManager;
import android.app.NotificationManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.Bundle;
import android.view.WindowManager;
import androidx.activity.EdgeToEdge;
import androidx.core.content.ContextCompat;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(NovaUpdaterPlugin.class);
        registerPlugin(NovaCallPlugin.class);
        registerPlugin(NovaPhonePlugin.class);
        registerPlugin(NovaWearPlugin.class);
        registerPlugin(NovaAdbPlugin.class);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        handleCall(getIntent());
        // Anruf-Dienst sicherstellen (Android erlaubt den Start nur, solange die App im Vordergrund ist)
        if (NovaCallService.prefs(this).getBoolean("enabled", false)) {
            try { ContextCompat.startForegroundService(this, new Intent(this, NovaCallService.class)); } catch (Exception ignored) {}
        }
    }

    @Override
    public void onResume() {
        super.onResume();
        Rights.heal(this);                 // mit ADB-Rechten: Bedienhilfe & Benachrichtigungszugriff wieder an
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handleCall(intent);
    }

    /** Anruf von Nova: über dem Sperrbildschirm anzeigen; "Annehmen" merken, damit die App das Gespräch startet. */
    private void handleCall(Intent intent) {
        if (intent == null || intent.getAction() == null) return;
        String a = intent.getAction();
        // Als Standard-Assistent gestartet (Taste lang drücken / Headset): auch über dem Sperrbildschirm, sofort zuhören
        if (Intent.ACTION_ASSIST.equals(a) || Intent.ACTION_VOICE_COMMAND.equals(a) || "android.intent.action.SEARCH_LONG_PRESS".equals(a)) {
            if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(true); setTurnScreenOn(true); }
            NovaCallService.prefs(this).edit().putLong("assistAt", System.currentTimeMillis()).apply();
            return;
        }
        if (!NovaCallService.ACTION_RING.equals(a) && !NovaCallService.ACTION_ANSWER.equals(a)) return;
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        }
        if (NovaCallService.ACTION_ANSWER.equals(a)) {
            getSystemService(NotificationManager.class).cancel(NovaCallService.ID_CALL);
            SharedPreferences p = NovaCallService.prefs(this);
            String ringing = p.getString("ringing", "");
            if (!ringing.isEmpty()) p.edit().putString("answered", ringing).remove("ringing").apply();
        }
    }
}
