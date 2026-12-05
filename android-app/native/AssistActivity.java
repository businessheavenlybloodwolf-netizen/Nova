package de.nova.assistent;

import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;

/**
 * Nova als Overlay: startet beim Assistenten-Knopf (Taste lang drücken / Headset). Durchsichtiges Fenster –
 * man sieht weiter die App dahinter, Nova zeigt nur Partikel, Eingabe und das Gespräch unten.
 */
public class AssistActivity extends MainActivity {

    @Override
    public void setTheme(int resid) {
        super.setTheme(R.style.NovaAssistTheme);       // Capacitor setzt sonst sein deckendes Design
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
        View wv = getBridge().getWebView();
        wv.setBackgroundColor(Color.TRANSPARENT);
        wv.setAlpha(0f);                              // erst zeigen, wenn die Seite auf Overlay umgestellt hat
        new Handler(Looper.getMainLooper()).postDelayed(this::reveal, 4000);
    }

    void reveal() {
        View wv = getBridge() != null ? getBridge().getWebView() : null;
        if (wv != null && wv.getAlpha() < 1f) wv.animate().alpha(1f).setDuration(160).start();
    }
}
