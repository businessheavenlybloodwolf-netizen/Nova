package de.nova.assistent;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.view.View;

/** Leuchtende Nova-Kugel; Farbe und Bewegung zeigen, was Nova gerade tut (wie auf Handy und PC). */
final class OrbView extends View {

    enum State { IDLE, LISTENING, THINKING, SPEAKING, ERROR }

    private static final int[][] COLORS = {
            {58, 168, 255},   // bereit
            {61, 255, 168},   // hört zu
            {179, 107, 255},  // denkt nach
            {255, 154, 61},   // spricht
            {255, 61, 90}};   // Fehler

    private final Paint glow = new Paint(Paint.ANTI_ALIAS_FLAG), core = new Paint(Paint.ANTI_ALIAS_FLAG), dot = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float[] col = {58, 168, 255};
    private State state = State.IDLE;
    private boolean running;
    private final long t0 = System.currentTimeMillis();

    OrbView(Context c) {
        super(c);
    }

    void setState(State s) {
        state = s;
        invalidate();
    }

    void setRunning(boolean r) {
        running = r;
        if (r) postInvalidateOnAnimation();
    }

    @Override
    protected void onDraw(Canvas cv) {
        float t = (System.currentTimeMillis() - t0) / 1000f;
        int[] target = COLORS[state.ordinal()];
        for (int i = 0; i < 3; i++) col[i] += (target[i] - col[i]) * 0.12f;
        int c = Color.rgb((int) col[0], (int) col[1], (int) col[2]);

        float cx = getWidth() / 2f, cy = getHeight() / 2f;
        float base = Math.min(getWidth(), getHeight()) * 0.30f;
        float speed = state == State.IDLE ? 1.2f : state == State.LISTENING ? 5f : state == State.SPEAKING ? 7f : 3f;
        float amp = state == State.IDLE ? 0.04f : state == State.LISTENING ? 0.10f : 0.07f;
        float r = base * (1 + amp * (float) Math.sin(t * speed));

        glow.setShader(new RadialGradient(cx, cy, r * 1.6f,
                new int[]{Color.argb(170, Color.red(c), Color.green(c), Color.blue(c)), Color.argb(60, Color.red(c), Color.green(c), Color.blue(c)), Color.TRANSPARENT},
                new float[]{0f, 0.5f, 1f}, Shader.TileMode.CLAMP));
        cv.drawCircle(cx, cy, r * 1.6f, glow);
        core.setShader(new RadialGradient(cx - r * 0.25f, cy - r * 0.25f, r,
                new int[]{Color.WHITE, c, Color.argb(255, Color.red(c) / 3, Color.green(c) / 3, Color.blue(c) / 3)},
                new float[]{0f, 0.45f, 1f}, Shader.TileMode.CLAMP));
        cv.drawCircle(cx, cy, r * 0.62f, core);

        if (state == State.THINKING) {                 // kreisende Punkte beim Nachdenken
            dot.setColor(c);
            for (int i = 0; i < 12; i++) {
                double a = t * 2.4 + i * Math.PI / 6;
                dot.setAlpha(60 + i * 16);
                cv.drawCircle(cx + (float) Math.cos(a) * r * 0.95f, cy + (float) Math.sin(a) * r * 0.95f, base * 0.045f, dot);
            }
        }
        if (running) postInvalidateOnAnimation();
    }
}
