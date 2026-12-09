/*
 * Nova – Handy-App
 * Unterwegs: denkt selbst mit Claude (direkt vom Handy, eigener API-Key).
 * Im Heimnetz: verbindet sich mit Nova auf dem PC (PC-Steuerung, Gedächtnis, PC-Stimme).
 */
const $ = id => document.getElementById(id);
const APP_VERSION = '1.1';
// Läuft die App als installierte Android-App (APK)? Dann native Spracherkennung, Sprachausgabe und QR-Scanner.
const CAP = window.Capacitor;
const NATIVE = !!(CAP && CAP.isNativePlatform && CAP.isNativePlatform());
const plugin = name => (NATIVE && CAP.registerPlugin ? CAP.registerPlugin(name) : null);
const SpeechRec = plugin('SpeechRecognition'), NativeTTS = plugin('TextToSpeech'), Scanner = plugin('BarcodeScanner');
const NovaPhone = plugin('NovaPhone'), NovaWear = plugin('NovaWear');
let wearCap = null, wearQ = Promise.resolve(), wearTimer = null;   // Nova-Uhr (siehe unten)
let APP_BUILD = '', relayKey = null;
// Overlay-Modus: als Standard-Assistent per Knopf gestartet (durchsichtig über der aktuellen App)
let ASSIST = false, assistLast = 0;
const assistP = NovaPhone ? NovaPhone.isAssist().then(r => !!(r && r.assist)).catch(() => false) : Promise.resolve(false);

/* ================= Speicher ================= */
const store = {
  get(k, d) { try { const v = localStorage.getItem('nova.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('nova.' + k, JSON.stringify(v)); } catch {} },
};
const DEFAULTS = {
  key: '', gemKey: '', brain: 'auto', pcProvider: '', gemModel: 'auto', name: 'Nova', anrede: 'Sir', city: '', limit: '', voice: '', convo: true, usePc: true, personality: '', pcPersonality: '',
  memory: '', fast: 'claude-haiku-5-5', strong: 'claude-sonnet-5-5',
  price_fast: '0.10/0.50/0.01/0.125', price_strong: '2.00/10.00/0.10/2.50',
};
let cfg = { ...DEFAULTS, ...store.get('settings', {}) };
let pc = store.get('pc', null);                  // { u: 'http://192.168.x.x:8770', t: token, n: name }
const saveCfg = () => { store.set('settings', cfg); wearSyncSoon(); };
// Anrede (Sir / Miss / Madam): feste Sätze passend ausgeben
const anrede = () => (['Sir', 'Miss', 'Madam'].includes(cfg.anrede) ? cfg.anrede : 'Sir');
const addr = t => (typeof t === 'string' && anrede() !== 'Sir' ? t.replace(/(?<![\w/+=])Sir(?![\w/+=])/g, anrede()) : t);

/* ================= Kopplung per QR-Link (#pair=…) ================= */
function readPairing(text) {
  const m = (text ?? location.hash).match(/pair=([A-Za-z0-9_-]+)/);
  if (!m) return false;
  let ok = false;
  try {
    const b64 = m[1].replace(/-/g, '+').replace(/_/g, '/');
    const json = new TextDecoder().decode(Uint8Array.from(atob(b64 + '==='.slice((b64.length + 3) % 4)), c => c.charCodeAt(0)));
    const p = JSON.parse(json);
    if (p.u && p.t) {
      pc = { u: p.u.replace(/\/$/, ''), t: p.t, n: p.n || 'Nova' };
      if (p.r && p.k) Object.assign(pc, { r: p.r, k: p.k, s: (p.s || 'https://ntfy.sh').replace(/\/$/, '') });
      store.set('pc', pc); ok = true;
    }
  } catch (e) { console.warn('Kopplung unlesbar', e); }
  if (text === undefined) history.replaceState(null, '', location.pathname + location.search);
  relayKey = null;
  return ok;
}
const justPaired = readPairing();
const SERVED_BY_PC = !!pc && location.origin === pc.u;           // App kommt direkt vom PC (Ausweichweg)

/* ================= Oberfläche ================= */
let state = 'idle';
const COLORS = { idle: [58, 168, 255], listening: [61, 255, 168], thinking: [179, 107, 255], speaking: [255, 154, 61], error: [255, 61, 90] };
const LABELS = { idle: '', listening: 'hört zu', thinking: 'denkt nach', speaking: 'spricht', error: 'Fehler' };
function setState(s, label) {
  state = s;
  $('status').textContent = label ?? LABELS[s] ?? '';
  $('mic').classList.toggle('on', s === 'listening');
  $('mic').classList.toggle('stop', s === 'thinking' || s === 'speaking');
  $('mic').textContent = (s === 'thinking' || s === 'speaking') ? '■' : '🎙';
}
function addMsg(kind, text, sources) {
  const d = document.createElement('div');
  d.className = 'msg ' + kind; d.textContent = addr(text);
  if (sources && sources.length) {
    const s = document.createElement('span'); s.className = 'src'; s.append('Quellen: ');
    for (const q of sources.slice(0, 5)) {
      const a = document.createElement('a'); a.href = q.url; a.target = '_blank'; a.rel = 'noopener';
      if (q.label) a.textContent = q.label; else try { a.textContent = new URL(q.url).hostname.replace(/^www\./, ''); } catch { a.textContent = q.url; }
      s.append(a);
    }
    d.append(s);
  }
  $('log').append(d);
  if (wearCap && (kind === 'bot' || kind === 'err')) wearCap.push(d);
  while ($('log').children.length > 60) $('log').firstChild.remove();
  $('log').scrollTop = 1e9;
  return d;
}
const hint = t => { $('hint').textContent = t || ''; };

/* ================= Partikel-Kugel (2D, sparsam) ================= */
const cv = $('orb'), ctx = cv.getContext('2d');
const N = 900, pts = [];
for (let i = 0; i < N; i++) {
  const y = 1 - (i + 0.5) / N * 2, r = Math.sqrt(1 - y * y), th = i * 2.399963229728653;
  pts.push([Math.cos(th) * r, y, Math.sin(th) * r, 0.82 + Math.random() ** 2 * 0.45, 0.4 + Math.random() * 0.6]);
}
let col = [...COLORS.idle], t0 = performance.now(), level = 0, lastFrame = 0;
function resize() { const dpr = Math.min(devicePixelRatio || 1, 2), b = cv.getBoundingClientRect();
  cv.width = (b.width || innerWidth) * dpr; cv.height = (b.height || innerHeight) * dpr; }
addEventListener('resize', resize); resize();
function draw(now) {
  requestAnimationFrame(draw);
  if (document.hidden || now - lastFrame < 1000 / 40) return;      // max. 40 Bilder/s – schont den Akku
  lastFrame = now;
  const t = (now - t0) / 1000, W = cv.width, H = cv.height;
  const target = COLORS[state] || COLORS.idle;
  for (let k = 0; k < 3; k++) col[k] += (target[k] - col[k]) * 0.08;
  const want = state === 'speaking' ? 0.35 + 0.25 * Math.abs(Math.sin(t * 9)) : state === 'listening' ? 0.18 : 0;
  level += (want - level) * 0.15;
  ctx.clearRect(0, 0, W, H);
  ctx.globalCompositeOperation = 'lighter';
  const R = Math.min(W, H * 0.62) * (ASSIST ? 0.2 : 0.27), cx = W / 2, cy = H * (ASSIST ? 0.17 : 0.29);
  const spin = 0.15 + (state === 'thinking' ? 1.2 : 0) + level * 0.6, a = t * spin, cs = Math.cos(a), sn = Math.sin(a);
  const pulse = state === 'thinking' ? 0.06 * Math.sin(t * 7) : state === 'listening' ? 0.03 * Math.sin(t * 3) : 0;
  const [r, g, b] = col.map(Math.round), dot = Math.max(1.6, R / 60);
  const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.35);          // weicher Leuchtschein
  glow.addColorStop(0, `rgba(${r},${g},${b},${(0.16 + level * 0.25).toFixed(2)})`); glow.addColorStop(1, `rgba(${r},${g},${b},0)`);
  ctx.fillStyle = glow; ctx.fillRect(cx - R * 1.4, cy - R * 1.4, R * 2.8, R * 2.8);
  for (const [dx, dy, dz, sh, br] of pts) {
    const x = dx * cs - dz * sn, z = dx * sn + dz * cs;
    const wob = 1 + pulse + level * Math.sin(dx * 5 + t * 5) * Math.cos(dy * 4 - t * 4) + 0.03 * Math.sin(dz * 9 + t * 2);
    const rr = R * sh * wob, p = 1 / (1 - z * 0.18);
    const alpha = Math.min(1, br * (0.5 + 0.5 * (z + 1) / 2));
    ctx.fillStyle = `rgba(${r},${g},${b},${alpha.toFixed(2)})`;
    ctx.fillRect(cx + x * rr * p - dot / 2, cy - dy * rr * p - dot / 2, dot, dot);
  }
  ctx.globalCompositeOperation = 'source-over';
}
requestAnimationFrame(draw);

/* ================= Sprachausgabe ================= */
const synth = window.speechSynthesis;
let voices = [];
let nativeVoices = [];
async function loadNativeVoices() {
  try {
    const all = (await NativeTTS.getSupportedVoices()).voices || [];
    nativeVoices = all.map((v, i) => ({ ...v, index: i })).filter(v => (v.lang || '').toLowerCase().startsWith('de'));
  } catch { nativeVoices = []; }
  const sel = $('sVoice'); sel.innerHTML = '';
  const o = document.createElement('option'); o.value = ''; o.textContent = 'Standard (deutsche Android-Stimme)'; sel.append(o);
  let n = 0;
  for (const v of nativeVoices) {
    const x = document.createElement('option'); x.value = String(v.index); n++;
    x.textContent = `Stimme ${n}` + (/network/.test(v.voiceURI || '') ? ' (online, natürlicher)' : ' (offline)') + (v.voiceURI ? ` · ${v.voiceURI}` : '');
    sel.append(x);
  }
  sel.value = cfg.voice || '';
}
function loadVoices() {
  if (NATIVE) return loadNativeVoices();
  voices = (synth ? synth.getVoices() : []).filter(v => v.lang && v.lang.toLowerCase().startsWith('de'));
  const sel = $('sVoice'); sel.innerHTML = '';
  const o = document.createElement('option'); o.value = ''; o.textContent = 'Automatisch (beste deutsche Stimme)'; sel.append(o);
  for (const v of voices) { const x = document.createElement('option'); x.value = v.name; x.textContent = v.name; sel.append(x); }
  sel.value = cfg.voice || '';
}
if (NATIVE) loadVoices();
else if (synth) { loadVoices(); synth.onvoiceschanged = loadVoices; }
function bestVoice() {
  if (cfg.voice) { const v = voices.find(x => x.name === cfg.voice); if (v) return v; }
  const rank = v => (/neural|natural|online/i.test(v.name) ? 0 : /google/i.test(v.name) ? 1 : 2) + (/male|männ|conrad|stefan|klaus/i.test(v.name) ? -0.5 : 0);
  return [...voices].sort((a, b) => rank(a) - rank(b))[0] || null;
}
function cleanForSpeech(t) {
  return (t || '').replace(/```[\s\S]*?```/g, ' ').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/https?:\/\/\S+/g, '')
    .replace(/[*_#>`|~]/g, '').replace(/\p{Extended_Pictographic}/gu, '')
    .replace(/(\d)\.(\d)/g, '$1,$2').replace(/°\s?C\b/g, ' Grad').replace(/°/g, ' Grad').replace(/%/g, ' Prozent')
    .replace(/\bz\.\s?B\./g, 'zum Beispiel').replace(/\bca\./g, 'circa').replace(/\s+/g, ' ').trim();
}
// Warteschlange: Sätze (Handy-Stimme) oder MP3-Teile (Stimme vom PC) nacheinander abspielen
const speakQ = [];
let speaking = false, speechGen = 0, currentAudio = null, onSpeechDone = null;
function enqueueSpeech(item) { if (item.text) item = { ...item, text: addr(item.text) }; speakQ.push({ ...item, gen: speechGen }); if (!speaking) nextSpeech(); }
function sayText(t) { const c = cleanForSpeech(t); if (/\w/.test(c)) enqueueSpeech({ text: c }); }
function nextSpeech() {
  const it = speakQ.shift();
  if (!it) { speaking = false; if (onSpeechDone) { const f = onSpeechDone; onSpeechDone = null; f(); } return; }
  if (it.gen !== speechGen) return nextSpeech();
  speaking = true;
  if (it.pending) {                                  // PC-Stimme kommt über die Fernverbindung
    const p = it.pending; delete it.pending;
    p.then(url => {
      if (it.gen !== speechGen) return;
      if (url) { it.url = url; } else { pcVoiceDownUntil = Date.now() + 10 * 60000; }   // PC aus -> eine Weile Handy-Stimme
      speakQ.unshift(it); speaking = false; nextSpeech();
    });
    return;
  }
  if (state !== 'speaking') setState('speaking');
  if (it.url) {
    const a = new Audio(it.url); currentAudio = a;
    a.onended = a.onerror = () => { currentAudio = null; URL.revokeObjectURL(it.url); nextSpeech(); };
    a.play().catch(() => { currentAudio = null; nextSpeech(); });
    return;
  }
  if (it.mp3) {
    const a = new Audio('data:audio/mpeg;base64,' + it.mp3); currentAudio = a;
    a.onended = a.onerror = () => { currentAudio = null; nextSpeech(); };
    a.play().catch(() => { currentAudio = null; nextSpeech(); });
    return;
  }
  if (NATIVE) {                                     // Android-Sprachausgabe
    const opts = { text: it.text, lang: 'de-DE', rate: 1.0, pitch: 0.95, volume: 1.0, category: 'playback' };
    if (cfg.voice !== '' && cfg.voice != null && !isNaN(+cfg.voice)) opts.voice = +cfg.voice;
    NativeTTS.speak(opts).catch(() => {}).then(() => { if (it.gen === speechGen) nextSpeech(); });
    return;
  }
  if (!synth) return nextSpeech();
  const u = new SpeechSynthesisUtterance(it.text);
  const v = bestVoice(); if (v) u.voice = v;
  u.lang = 'de-DE'; u.rate = 1.03;
  u.onend = u.onerror = () => nextSpeech();
  synth.speak(u);
}
function stopSpeech() {
  speechGen++; speakQ.length = 0; onSpeechDone = null;
  try { synth && synth.cancel(); } catch {}
  if (NATIVE) NativeTTS.stop().catch(() => {});
  if (currentAudio) { try { currentAudio.pause(); } catch {} currentAudio = null; }
  speaking = false;
}
const whenSpoken = () => new Promise(res => { if (!speaking && !speakQ.length) res(); else onSpeechDone = res; });

// Satzweise teilen (Streaming): Sprechen beginnt schon beim ersten Satz
class Splitter {
  constructor() { this.buf = ''; }
  feed(t) {
    this.buf += t; const out = []; let m;
    const re = /[.!?…]+["'»“)]*(?=\s)|\n{2,}/g; let start = 0;
    while ((m = re.exec(this.buf))) {
      const piece = this.buf.slice(start, m.index + m[0].length).trim();
      if (piece.length < 12 || /(\b(z|d|u|bzw|ca|usw|ggf|evtl|inkl|Nr|Dr|St)\.|\b\d{1,2}\.)$/i.test(piece)) continue;
      out.push(piece); start = m.index + m[0].length;
    }
    this.buf = this.buf.slice(start); return out;
  }
  flush() { const r = this.buf.trim(); this.buf = ''; return r ? [r] : []; }
}

/* ================= Spracherkennung ================= */
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
let rec = null, listening = false, convoUntil = 0;
async function listenNative(auto) {
  if (listening) { try { await SpeechRec.stop(); } catch {} return; }
  stopSpeech();
  try {
    const p = await SpeechRec.requestPermissions();
    if (p && p.speechRecognition && p.speechRecognition !== 'granted') {
      hint('Bitte das Mikrofon für Nova erlauben (Android-Einstellungen → Apps → Nova → Berechtigungen).'); return;
    }
  } catch {}
  listening = true; setState('listening'); hint(auto ? 'Ich höre weiter zu …' : 'Ich höre …');
  let text = '';
  try {
    const r = await SpeechRec.start({ language: 'de-DE', maxResults: 1, partialResults: false, popup: false });
    text = ((r && r.matches && r.matches[0]) || '').trim();
  } catch (e) {
    const m = String((e && e.message) || e);
    if (!/no match|not understand|no speech|timeout|didn.t|^\d+$|client/i.test(m)) hint('Spracherkennung: ' + m);
  }
  listening = false;
  if (text) { hint(''); submit(text, true); } else { setState('idle'); hint(''); noSpeech(); }
}
function stopListening() {
  if (!listening) return;
  if (NATIVE) SpeechRec.stop().catch(() => {}); else try { rec.abort(); } catch {}
}
function listen(auto = false) {
  if (NATIVE) return listenNative(auto);
  if (!SR) { hint('Spracherkennung fehlt – bitte das Mikrofon der Tastatur benutzen.'); $('text').focus(); return; }
  if (!window.isSecureContext) { hint('Mikrofon nur über die Nova-App-Adresse (https) – hier bitte das Mikrofon der Tastatur nutzen.'); $('text').focus(); return; }
  if (listening) { try { rec.stop(); } catch {} return; }
  stopSpeech();
  rec = new SR(); rec.lang = 'de-DE'; rec.interimResults = true; rec.continuous = false; rec.maxAlternatives = 1;
  let final = '', got = false;
  rec.onstart = () => { listening = true; setState('listening'); hint(auto ? 'Ich höre weiter zu …' : ''); };
  rec.onresult = e => {
    let interim = '';
    for (let i = e.resultIndex; i < e.results.length; i++) {
      if (e.results[i].isFinal) final += e.results[i][0].transcript; else interim += e.results[i][0].transcript;
    }
    got = true; $('text').value = (final + interim).trim();
  };
  rec.onerror = e => {
    if (e.error === 'not-allowed' || e.error === 'service-not-allowed') hint('Mikrofon nicht erlaubt – bitte in den Browser-Einstellungen zulassen.');
    else if (e.error === 'network') hint('Spracherkennung braucht Internet.');
    else if (e.error !== 'no-speech' && e.error !== 'aborted') hint('Spracherkennung: ' + e.error);
  };
  rec.onend = () => {
    listening = false;
    const text = (final || (got ? $('text').value : '')).trim();
    $('text').value = '';
    if (text) { hint(''); submit(text, true); }
    else { setState('idle'); if (auto) hint(''); noSpeech(); }
  };
  try { rec.start(); } catch (e) { listening = false; hint('Mikrofon startet nicht: ' + e.message); }
}
const ENDINGS = /^(danke|danke schön|vielen dank|tschüss|ciao|bis später|das war'?s|nichts|nein danke|ok danke|gute nacht)[.! ]*$/i;
async function afterAnswer(voice, userText) {
  await whenSpoken();
  if (state !== 'listening') setState('idle');
  // Gespräch: nach einer gesprochenen Antwort einmal automatisch weiter zuhören
  if (inCall) {                                       // im Anruf: immer weiter zuhören, bis aufgelegt wird
    if (ENDINGS.test(userText.trim())) { endCall('Auf Wiederhören, Sir.'); return; }
    setTimeout(() => { if (inCall && !listening && !speaking) listen(true); }, 350);
    return;
  }
  if (voice && cfg.convo && !ENDINGS.test(userText.trim()) && !document.hidden) setTimeout(() => { if (state === 'idle' && !listening) listen(true); }, 350);
}

/* ================= Kosten ================= */
function priceOf(model) {
  const p = (model === cfg.strong ? cfg.price_strong : cfg.price_fast).split('/').map(Number);
  return { in: p[0] || 0, out: p[1] || 0, cr: p[2] || 0, cw: p[3] || 0 };
}
function monthKey() { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`; }
function usage() { const u = store.get('usage', {}); return u.month === monthKey() ? u : { month: monthKey(), usd: 0, calls: 0 }; }
function addUsage(model, u) {
  if (!u) return;
  const p = priceOf(model);
  const w1h = Math.min((u.cache_creation && u.cache_creation.ephemeral_1h_input_tokens) || 0, u.cache_creation_input_tokens || 0);
  const usd = ((u.input_tokens || 0) * p.in + (u.output_tokens || 0) * p.out + (u.cache_read_input_tokens || 0) * p.cr
    + ((u.cache_creation_input_tokens || 0) - w1h) * p.cw + w1h * 2 * p.in) / 1e6 + ((u.server_tool_use && u.server_tool_use.web_search_requests) || 0) * 0.01;
  const cur = usage(); cur.usd += usd; cur.calls += 1; store.set('usage', cur); showCost();
}
function showCost() { const u = usage(); $('cost').textContent = u.usd ? `$${u.usd.toFixed(u.usd < 1 ? 3 : 2)}` : ''; }
showCost();

/* ================= Gedächtnis, Termine, Protokoll (mit Nova am PC abgeglichen) ================= */
const nowS = () => Date.now() / 1000;
const rnd = () => Math.random().toString(36).slice(2, 12);
const normTxt = t => String(t || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9 ]/g, ' ').replace(/\s+/g, ' ').trim();
function SY() { return { memory: [], reminders: [], tomb: {}, log: [], since: 0, lastPush: 0, ...store.get('sync', {}) }; }
function sySave(d) { d.log = d.log.slice(-200); store.set('sync', d); }
(function migrateNotes() {                                   // ältere Version: einfache Liste -> Einträge mit Kennung
  const old = store.get('notes', null);
  if (!old || !old.length) return;
  const d = SY(), t = nowS();
  for (const f of old) if (!d.memory.some(m => normTxt(m.fact) === normTxt(f))) d.memory.push({ id: 'h' + rnd(), fact: f, mt: t });
  sySave(d); store.set('notes', []);
})();
let dirtyTimer = null;
function markDirty() { clearTimeout(dirtyTimer); dirtyTimer = setTimeout(() => syncNow().catch(() => {}), 2000); }
function addMemory(fact) {
  const d = SY(); fact = String(fact || '').replace(/\s+/g, ' ').trim().slice(0, 300);
  if (!fact || d.memory.some(m => normTxt(m.fact) === normTxt(fact))) return false;
  d.memory.push({ id: 'h' + rnd(), fact, mt: nowS() }); sySave(d); markDirty(); return true;
}
function forgetMemory(pred) {
  const d = SY(), t = nowS(), gone = d.memory.filter(pred);
  for (const m of gone) d.tomb['mem:' + m.id] = t;
  d.memory = d.memory.filter(m => !pred(m)); sySave(d); if (gone.length) markDirty(); return gone;
}
function phoneLog(text) {
  const d = SY(); d.log.push({ id: rnd(), ts: nowS(), origin: 'handy', text: String(text).replace(/\s+/g, ' ').slice(0, 180) }); sySave(d); markDirty();
}
// "15:30" | "morgen 9:00" | "übermorgen 8" | "24.12. 18:00" | "2026-12-24 18:00" -> Sekunden
function parseWhen(at) {
  const now = new Date(); let a = String(at || '').toLowerCase().trim(), day = new Date(now), explicit = false, m;
  if ((m = a.match(/(\d{4})-(\d{1,2})-(\d{1,2})/))) { day = new Date(+m[1], +m[2] - 1, +m[3]); explicit = true; a = a.replace(m[0], ' '); }
  else if ((m = a.match(/(\d{1,2})\.(\d{1,2})\.(\d{2,4})?/))) {
    let y = m[3] ? +m[3] : now.getFullYear(); if (y < 100) y += 2000;
    day = new Date(y, +m[2] - 1, +m[1]); explicit = true; a = a.replace(m[0], ' ');
    if (!m[3] && day < new Date(now.getFullYear(), now.getMonth(), now.getDate())) day.setFullYear(y + 1);
  } else if (/übermorgen|uebermorgen/.test(a)) { day.setDate(day.getDate() + 2); explicit = true; }
  else if (/morgen/.test(a)) { day.setDate(day.getDate() + 1); explicit = true; }
  const t = a.match(/(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?/);
  if (!t && !explicit) return null;
  const d = new Date(day.getFullYear(), day.getMonth(), day.getDate(), t ? +t[1] % 24 : 9, t ? +(t[2] || 0) : 0);
  let ts = d.getTime() / 1000;
  if (!explicit && ts <= nowS()) ts += 86400;
  return ts;
}
const whenTxt = ts => { const d = new Date(ts * 1000), n = new Date(); const diff = Math.round((new Date(d.toDateString()) - new Date(n.toDateString())) / 864e5);
  return (diff === 0 ? 'heute' : diff === 1 ? 'morgen' : d.toLocaleDateString('de-DE', { day: 'numeric', month: 'numeric' })) + ' um ' + d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }) + ' Uhr'; };
function addReminder(text, due, call) {
  const d = SY(); const r = { id: 'h' + rnd(), text: String(text || 'Erinnerung').slice(0, 200), due, mt: nowS(), origin: 'handy' };
  if (call) r.call = true;
  d.reminders.push(r); sySave(d); scheduleLocalReminders(); markDirty(); return r;
}
// Solange der PC eine Erinnerung noch nicht kennt, erinnert die App selbst (wenn sie offen ist)
const localTimers = {};
function scheduleLocalReminders() {
  const d = SY();
  for (const r of d.reminders) {
    if (r.pcAck || localTimers[r.id] || r.due * 1000 - Date.now() > 864e5) continue;
    localTimers[r.id] = setTimeout(() => {
      const cur = SY(); const still = cur.reminders.find(x => x.id === r.id);
      if (!still || still.pcAck) return;
      addMsg('bot', '⏰ ' + r.text); sayText('Sir, Ihre Erinnerung: ' + r.text);
      try { if (window.Notification && Notification.permission === 'granted') new Notification('Nova', { body: r.text, icon: 'icon-192.png' }); } catch {}
      cur.reminders = cur.reminders.filter(x => x.id !== r.id); cur.tomb['rem:' + r.id] = nowS(); sySave(cur); markDirty();
    }, Math.max(0, r.due * 1000 - Date.now()));
  }
}
function mergeIncoming(d, res) {
  for (const [k, v] of Object.entries(res.tomb || {})) if (v > (d.tomb[k] || 0)) d.tomb[k] = v;
  const dead = (k, mt) => (d.tomb[k] || 0) >= (mt || 0);
  for (const m of res.memory || []) {
    if (dead('mem:' + m.id, m.mt)) continue;
    const ex = d.memory.find(x => x.id === m.id);
    if (ex) { if ((m.mt || 0) > (ex.mt || 0)) Object.assign(ex, m); }
    else if (!d.memory.some(x => normTxt(x.fact) === normTxt(m.fact))) d.memory.push(m);
  }
  d.memory = d.memory.filter(m => !dead('mem:' + m.id, m.mt));
  for (const r of res.reminders || []) {
    if (dead('rem:' + r.id, r.mt)) continue;
    const ex = d.reminders.find(x => x.id === r.id);
    if (ex) { if ((r.mt || 0) >= (ex.mt || 0)) Object.assign(ex, r); ex.pcAck = true; }
    else d.reminders.push({ ...r, pcAck: true });
  }
  d.reminders = d.reminders.filter(r => !dead('rem:' + r.id, r.mt) && r.due > nowS() - 3600);
  const have = new Set(d.log.map(e => e.id));
  for (const e of res.log || []) if (!have.has(e.id)) d.log.push(e);
  d.log.sort((a, b) => a.ts - b.ts);
}
let syncing = false;
async function syncNow() {
  if (!pc || syncing) return false;
  syncing = true;
  try {
    const d = SY(), pushAt = nowS(), lp = d.lastPush || 0;
    const data = { memory: d.memory.filter(m => (m.mt || 0) > lp), reminders: d.reminders.filter(r => (r.mt || 0) > lp).map(({ pcAck, ...r }) => r),
      tomb: Object.fromEntries(Object.entries(d.tomb).filter(([, v]) => v > lp)), log: d.log.filter(e => e.origin === 'handy' && e.ts > lp) };
    let res = null;
    if (pcOnline) {
      const r = await pcFetch('/phone/sync2', { method: 'POST', body: JSON.stringify({ since: d.since || 0, data }) }, 15000);
      if (r.ok) res = await r.json();
    } else if (hasRelay()) res = await relaySync2(d.since || 0, data);
    if (!res) return false;
    const cur = SY();                                  // inzwischen Neues? auf dem neuesten Stand zusammenführen
    for (const r of cur.reminders) if ((r.mt || 0) <= pushAt) r.pcAck = true;
    mergeIncoming(cur, res);
    cur.since = res.now; cur.lastPush = pushAt; sySave(cur);
    scheduleLocalReminders();
    if ($('settings').style.display === 'block') renderNotes();
    return true;
  } catch (e) { console.warn('Abgleich', e); return false; }
  finally { syncing = false; }
}
function renderNotes() {
  const d = SY(), box = $('notes'); box.innerHTML = '';
  const head = t => { const h = document.createElement('div'); h.style.cssText = 'margin:8px 0 2px;opacity:.85;font-weight:600'; h.textContent = t; box.append(h); };
  const row = (txt, onDel) => {
    const r = document.createElement('div'); r.style.margin = '4px 0';
    const x = document.createElement('button'); x.className = 'btn sec'; x.style.cssText = 'padding:2px 8px;margin:0 6px 0 0'; x.textContent = '✕'; x.onclick = onDel;
    r.append(x, txt); box.append(r);
  };
  const sync = document.createElement('div');
  sync.textContent = pc ? (d.since ? `Mit Nova am PC abgeglichen: ${new Date(d.since * 1000).toLocaleString('de-DE', { day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' })}` : 'Noch nicht mit dem PC abgeglichen.') : 'Nicht mit einem PC gekoppelt.';
  box.append(sync);
  if (pc) { const b = document.createElement('button'); b.className = 'btn sec'; b.textContent = '↻ Jetzt abgleichen'; b.onclick = async () => { b.textContent = 'Gleiche ab …'; const ok = await syncNow(); b.textContent = ok ? '✓ Abgeglichen' : '✗ PC nicht erreichbar'; }; box.append(b); }
  const up = d.reminders.filter(r => r.due > nowS()).sort((a, b) => a.due - b.due);
  head(`Termine & Erinnerungen (${up.length})`);
  if (!up.length) box.append('Keine.');
  for (const r of up) row(`${whenTxt(r.due)}: ${r.text}${r.call ? ' 📞' : ''}`, () => {
    const c = SY(); c.reminders = c.reminders.filter(x => x.id !== r.id); c.tomb['rem:' + r.id] = nowS(); sySave(c); markDirty(); renderNotes(); });
  head(`Gedächtnis (${d.memory.length})`);
  if (!d.memory.length && !cfg.memory) box.append('Noch nichts gemerkt. Sagen Sie z. B. „Merk dir, dass …“.');
  for (const m of d.memory) row(m.fact, () => { forgetMemory(x => x.id === m.id); renderNotes(); });
  const recent = d.log.slice(-8).reverse();
  if (recent.length) {
    head('Zuletzt erledigt (PC und Handy)');
    for (const e of recent) { const r = document.createElement('div'); r.style.cssText = 'margin:2px 0;opacity:.8'; r.textContent = `${e.origin === 'handy' ? '📱' : '🖥'} ${new Date(e.ts * 1000).toLocaleString('de-DE', { day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' })} – ${e.text}`; box.append(r); }
  }
}
function syncPromptText() {
  const d = SY(), out = [];
  const mem = d.memory.length ? d.memory.map(m => '- ' + m.fact).join('\n') : (cfg.memory || '');
  if (mem) out.push('Was du über den Nutzer weißt:\n' + mem);
  const up = d.reminders.filter(r => r.due > nowS()).sort((a, b) => a.due - b.due).slice(0, 6);
  if (up.length) out.push('Anstehende Termine/Erinnerungen:\n' + up.map(r => `- ${whenTxt(r.due)}: ${r.text}`).join('\n'));
  const rec = d.log.filter(e => e.ts > nowS() - 3 * 86400).slice(-8);
  if (rec.length) out.push('Zuletzt erledigt (PC und Handy-App teilen das):\n' + rec.map(e => `- [${e.origin === 'handy' ? 'Handy' : 'PC'}, ${new Date(e.ts * 1000).toLocaleString('de-DE', { day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' })}] ${e.text}`).join('\n'));
  return out.join('\n');
}

/* ================= Gehirn unterwegs: Claude direkt ================= */
const STRONG = /\b(recherchier|ausführlich|gründlich|genau erklär|erklär mir genau|analysier|vergleich|programmier|code\b|skript|aufsatz|bewerbung|denk (genau|gut) nach|überleg (genau|gut))/i;
let conv = [];                       // [{role, content: string}] – nur Text zwischen den Runden
let abortCtl = null;

function personalityText() {
  const raw = cfg.personality || cfg.pcPersonality || DEFAULT_PERSONALITY;
  let t = raw.split('\n').filter(l => !l.trim().startsWith('#')).join('\n').replaceAll('{name}', cfg.name || 'Nova').trim();
  if (anrede() !== 'Sir') t = addr(t).replaceAll('siezt ihn', 'siezt sie').replaceAll('nennst ihn', 'nennst sie').replaceAll('den Nutzer', 'die Nutzerin')
    + `\nSprich die Nutzerin immer mit „${anrede()}“ an (nie mit „Sir“) und siez sie.`;
  return t;
}
let DEFAULT_PERSONALITY = 'Du bist {name}, ein persönlicher Assistent im Stil eines höflichen britischen Butlers. Du siezt den Nutzer und nennst ihn "Sir". Antworte knapp, präzise und mit trockenem Humor, ohne Markdown, Aufzählungen oder Emojis – alles wird laut vorgelesen.';
fetch('personality.txt').then(r => r.ok ? r.text() : '').then(t => { if (t && t.includes('{name}')) DEFAULT_PERSONALITY = t; }).catch(() => {});
function systemBlocks() {
  const rules = `Du läufst gerade als App auf dem Handy des Nutzers (unterwegs). Die Eingaben kommen oft aus einer Spracherkennung und können Hörfehler enthalten – interpretiere sie sinnvoll.
${hasRelay() ? 'Für alles, was den PC oder das Smart Home zu Hause betrifft (Licht, Heizung, Rollläden, Kaffee …), nutzt du "pc_auftrag" – Nova am PC erledigt es und meldet das Ergebnis.' : 'Den PC kannst du von hier aus nicht steuern. Möchte der Nutzer etwas am PC, sag ihm kurz, dass das klappt, sobald das Handy zu Hause im WLAN ist.'}
Für aktuelle Infos (Nachrichten, Wetter, Preise, Öffnungszeiten, Ergebnisse) suchst du im Web und fasst in eigenen Worten zusammen, gesprochen in 2-4 Sätzen, ohne Links vorzulesen.
${canGoogle() ? 'Mit "google" nutzt du Google-Kalender, Gmail, Aufgaben, Drive, Kontakte und YouTube des Nutzers (über Nova am PC).\n' : ''}${canPhone() ? 'Mit "handy" steuerst du dieses Handy (Apps öffnen, anrufen, Wecker, Timer, Navigation, Lautstärke, Lautlos, Taschenlampe, Musik, Akku). SMS/WhatsApp bereitest du nur vor – senden tippt der Nutzer selbst.\n' : ''}Mit "merken" speicherst du dauerhaft etwas über den Nutzer, wenn er darum bittet oder es offensichtlich wichtig ist, mit "vergessen" löschst du es. Mit "erinnerung" legst du Termine und Erinnerungen an (in X Minuten oder zu einem Zeitpunkt; anrufen=true, wenn Nova dann anrufen soll). Gedächtnis, Termine und was erledigt wurde, gleicht die App mit Nova am PC ab.`;
  const dyn = [`Aktuelle Zeit: ${new Date().toLocaleString('de-DE', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' })} Uhr.`];
  if (cfg.city) dyn.push(`Der Nutzer wohnt in/bei ${cfg.city}.`);
  if (wearCap) dyn.push('Diese Frage kommt von der Smartwatch des Nutzers: Antworte besonders knapp (1-3 kurze Sätze), sie wird auf der Uhr vorgelesen.');
  const sp = syncPromptText();
  if (sp) dyn.push(sp);
  return [{ type: 'text', text: personalityText() + '\n\n' + rules, cache_control: { type: 'ephemeral', ttl: '1h' } },
          { type: 'text', text: dyn.join('\n') }];
}
function tools(model) {
  const ws = { type: model === cfg.strong ? 'web_search_20260209' : 'web_search_20250305', name: 'web_search', max_uses: 3 };
  if (cfg.city) ws.user_location = { type: 'approximate', city: cfg.city, country: 'DE', timezone: 'Europe/Berlin' };
  const pcTool = hasRelay() ? [{ name: 'pc_auftrag', description: 'Lässt Nova auf dem PC des Nutzers eine Aufgabe erledigen oder etwas nachsehen (Programme öffnen/schließen, Lautstärke, Dateien, Musik, Herunterfahren, Fragen zum PC …) und das ganze Smart Home (Licht, Steckdosen, Heizung, Rollläden, Szenen, Kaffeevollautomat, Spülmaschine …). Der PC ist zu Hause; die Antwort kommt von dort zurück.',
    input_schema: { type: 'object', properties: { auftrag: { type: 'string', description: 'Der Auftrag in eigenen Worten, vollständig' } }, required: ['auftrag'], additionalProperties: false } }] : [];
  const phoneTool = canPhone() ? [{ name: 'handy', description: HANDY_DESC,
    input_schema: { type: 'object', properties: HANDY_PROPS, required: ['aktion'], additionalProperties: false } }] : [];
  const googleTool = canGoogle() ? [{ name: 'google', description: GOOGLE_DESC,
    input_schema: { type: 'object', properties: GOOGLE_PROPS, required: ['aktion'], additionalProperties: false } }] : [];
  return [ws, ...pcTool, ...phoneTool, ...googleTool,
    { name: 'merken', description: 'Merkt sich dauerhaft eine Information über den Nutzer (z. B. Vorlieben, Namen).',
      input_schema: { type: 'object', properties: { fakt: { type: 'string', description: 'kurzer Satz' } }, required: ['fakt'], additionalProperties: false } },
    { name: 'vergessen', description: 'Löscht Gemerktes, das zu "was" passt.',
      input_schema: { type: 'object', properties: { was: { type: 'string' } }, required: ['was'], additionalProperties: false } },
    { name: 'erinnerung', description: "Legt einen Termin/eine Erinnerung an: in minuten Minuten ODER zeit ('15:30', 'morgen 9:00', '24.12. 18:00'). anrufen=true: Nova ruft dann an. Wird mit Nova am PC abgeglichen.",
      input_schema: { type: 'object', properties: { text: { type: 'string' }, minuten: { type: 'number' }, zeit: { type: 'string' }, anrufen: { type: 'boolean' } }, required: ['text'], additionalProperties: false },
      cache_control: { type: 'ephemeral', ttl: '1h' } }];
}
async function runTool(name, input) {
  if (name === 'pc_auftrag') return await relayTask(String(input.auftrag || ''));
  if (name === 'handy') return await runHandy(input);
  if (name === 'google') return await runGoogle(input);
  if (name === 'merken') {
    const f = String(input.fakt || '').trim().slice(0, 300);
    if (!f) return 'Was soll ich mir merken?';
    if (!addMemory(f)) return 'Wusste ich schon.';
    addMsg('tool', '🧠 gemerkt: ' + f); phoneLog('Gemerkt: ' + f);
    return 'Gespeichert (wird mit Nova am PC abgeglichen).';
  }
  if (name === 'vergessen') {
    const words = normTxt(input.was).split(' ').filter(w => w.length > 2);
    const gone = words.length ? forgetMemory(m => words.every(w => normTxt(m.fact).includes(w))) : [];
    if (gone.length) { addMsg('tool', '🧠 vergessen: ' + gone.map(m => m.fact).join('; ')); phoneLog('Vergessen: ' + gone.map(m => m.fact).join('; ')); }
    return gone.length ? 'Vergessen: ' + gone.map(m => m.fact).join('; ') : 'Dazu hatte ich mir nichts gemerkt.';
  }
  if (name === 'erinnerung') {
    const text = String(input.text || 'Erinnerung').slice(0, 200);
    let due = null;
    if (input.zeit) due = parseWhen(input.zeit);
    if (!due && input.minuten) due = nowS() + Math.max(0.1, Math.min(Number(input.minuten), 60 * 24 * 365)) * 60;
    if (!due) return 'Wann soll ich erinnern? (minuten oder zeit)';
    const r = addReminder(text, due, !!input.anrufen);
    try { if (window.Notification && Notification.permission === 'default') Notification.requestPermission(); } catch {}
    const msg = `Termin ${whenTxt(due)}: ${text}${r.call ? ' (mit Anruf)' : ''}`;
    addMsg('tool', '⏰ ' + msg); phoneLog(msg);
    return msg + (hasRelay() || pc ? ' – wird mit Nova am PC abgeglichen.' : ' – erinnert, solange die App offen ist.');
  }
  return 'Unbekanntes Werkzeug.';
}

class ApiError extends Error { constructor(status, body) { super(body); this.status = status; this.body = body; } }
async function claudeStream(body, onText, signal) {
  const headers = { 'content-type': 'application/json', 'x-api-key': cfg.key, 'anthropic-version': '2023-06-01',
    'anthropic-dangerous-direct-browser-access': 'true' };
  if (body.fallbacks) headers['anthropic-beta'] = 'server-side-fallback-2026-07-01';
  const r = await fetch('https://api.anthropic.com/v1/messages', { method: 'POST', headers, body: JSON.stringify({ ...body, stream: true }), signal });
  if (!r.ok) throw new ApiError(r.status, await r.text().catch(() => ''));
  const reader = r.body.getReader(), dec = new TextDecoder();
  const msg = { content: [], stop_reason: null, usage: {}, model: body.model };
  let buf = '';
  const handle = (ev, data) => {
    if (!data) return;
    const d = JSON.parse(data);
    switch (d.type) {
      case 'message_start': msg.usage = { ...d.message.usage }; msg.model = d.message.model || msg.model; break;
      case 'content_block_start': {
        const b = structuredClone(d.content_block);
        if (b.type === 'tool_use' || b.type === 'server_tool_use') { b._json = ''; }
        msg.content[d.index] = b; break;
      }
      case 'content_block_delta': {
        const b = msg.content[d.index], x = d.delta;
        if (x.type === 'text_delta') { b.text += x.text; onText(x.text); }
        else if (x.type === 'input_json_delta') b._json += x.partial_json;
        else if (x.type === 'thinking_delta') b.thinking = (b.thinking || '') + x.thinking;
        else if (x.type === 'signature_delta') b.signature = x.signature;
        else if (x.type === 'citations_delta') (b.citations = b.citations || []).push(x.citation);
        break;
      }
      case 'content_block_stop': {
        const b = msg.content[d.index];
        if (b && '_json' in b) { try { b.input = b._json ? JSON.parse(b._json) : (b.input || {}); } catch { b.input = {}; b._bad = true; } delete b._json; }
        break;
      }
      case 'message_delta':
        if (d.delta && d.delta.stop_reason) msg.stop_reason = d.delta.stop_reason;
        if (d.usage) Object.assign(msg.usage, d.usage);
        break;
      case 'error': throw new ApiError(529, JSON.stringify(d.error || d));
    }
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      let ev = '', data = '';
      for (const line of chunk.split('\n')) {
        if (line.startsWith('event:')) ev = line.slice(6).trim();
        else if (line.startsWith('data:')) data += line.slice(5).trim();
      }
      handle(ev, data);
    }
  }
  msg.content = msg.content.filter(Boolean);
  return msg;
}
function friendly(e) {
  if (e.name === 'AbortError') return '';
  if (e instanceof TypeError) return 'Keine Verbindung zum Internet, Sir.';
  const b = String(e.body || e.message || '').toLowerCase();
  if (e.status === 401) return 'Der Claude-Key stimmt nicht, Sir. Bitte in den Einstellungen prüfen.';
  if (e.status === 402 || b.includes('credit balance')) return 'Das Claude-Guthaben ist aufgebraucht, Sir. Bitte unter console.anthropic.com aufladen.';
  if (e.status === 429) return 'Gerade zu viele Anfragen, Sir. Bitte einen Moment warten.';
  if (e.status === 529 || e.status >= 500 || b.includes('overloaded')) return 'Claude ist gerade überlastet, Sir. Versuchen Sie es gleich noch einmal.';
  return 'Verzeihung, Sir, da ist etwas schiefgegangen: ' + (e.status ? `Fehler ${e.status}` : e.message);
}

/* ================= Handy-Steuerung (nur Android-App) ================= */
const HANDY_DESC = 'Steuert dieses Handy: aktion = app_oeffnen (ziel=App-Name), anrufen (ziel=Kontaktname oder Nummer), sms / whatsapp '
  + '(ziel=Kontakt, text=Nachricht – wird nur vorbereitet, der Nutzer tippt Senden), wecker (zeit=HH:MM, text=Bezeichnung), timer (sekunden, text), '
  + 'navigation (ziel=Adresse/Ort), webseite (ziel=URL oder Suchbegriff), lautstaerke (wert=0-100, lauter, leiser, stumm), '
  + 'klingelmodus (wert=normal, vibrieren, lautlos), taschenlampe (wert=an/aus), musik (wert=play, pause, weiter, zurück), '
  + 'medien (ziel=Lied/Künstler/Video, wert=spotify, youtube music, deezer, youtube, netflix, prime, disney, twitch, tiktok oder musik/video – Musik startet sofort; bei Videos öffnet sich die Suche, dann bildschirm + tippen auf das Video), akku, '
  + 'einstellungen (ziel=wlan, bluetooth, mobile daten, flugmodus, display, akku, standort, töne, apps …). '
  + 'Jede App bedienen (Bedienhilfe): bildschirm (liest den Bildschirm mit nummerierten Elementen), tippen (ziel=sichtbarer Text oder Nummer), '
  + 'lange_tippen (ziel), eingeben (text, optional ziel=Feld), scrollen (wert=runter/hoch/links/rechts), '
  + 'taste (wert=zurück, home, letzte apps, benachrichtigungen, schnelleinstellungen, sperren, screenshot). '
  + 'Vorgehen: App öffnen → bildschirm → tippen/eingeben → Ergebnis prüfen (die Antwort zeigt den neuen Bildschirm), Schritt für Schritt bis erledigt. '
  + 'Freie Hand: tippen/lange_tippen auch an Koordinaten (ziel="x,y" Pixel oder "50%,80%"); bildschirm mit wert=positionen zeigt die Mitte jedes Elements (@x,y); '
  + 'ziehen (ziel=was: Element oder x,y; wert=wohin: Element, x,y oder links/rechts/oben/unten – App-Symbole verschieben, Listen umsortieren, Dateien in Ordner); '
  + 'wischen (wert=Richtung oder x,y, optional ziel=Start). aktion (ziel=Element; wert leer = Bedienhilfe-Aktionen auflisten, sonst ausführen, z. B. "Verschieben", "Entfernen", "App-Info", "Nach oben") – zuverlässiger als ziehen, wenn angeboten. Arbeite selbstständig Schritt für Schritt, bis die Aufgabe erledigt ist. '
  + 'Nachrichten: benachrichtigungen (wert=neu [Standard] oder alle, optional ziel=App/Person) liest neue Benachrichtigungen (WhatsApp, SMS, Mails …); '
  + 'antworten (ziel=Person/App, text) antwortet direkt aus der Benachrichtigung (der Nutzer bestätigt am Handy). rechte = welche Rechte Nova hat. '
  + 'Senden/Kaufen/Löschen u. ä. bestätigt der Nutzer am Handy selbst.';
const HANDY_PROPS = { aktion: { type: 'string', enum: ['app_oeffnen', 'anrufen', 'sms', 'whatsapp', 'wecker', 'timer', 'navigation', 'webseite', 'lautstaerke', 'klingelmodus', 'taschenlampe', 'musik', 'medien', 'akku',
    'einstellungen', 'bildschirm', 'tippen', 'lange_tippen', 'eingeben', 'scrollen', 'taste', 'ziehen', 'wischen', 'aktion', 'benachrichtigungen', 'antworten', 'rechte'] },
  ziel: { type: 'string' }, text: { type: 'string' }, zeit: { type: 'string' }, sekunden: { type: 'number' }, wert: { type: 'string' } };
const canPhone = () => !!(NATIVE && NovaPhone);
async function runHandy(input) {
  if (!canPhone()) return 'Die Handy-Steuerung gibt es nur in der installierten Nova-App.';
  const { aktion, bestaetigt, ...args } = input || {};       // bestätigen darf nur der Nutzer selbst (Einblendung am Handy)
  try {
    const r = await NovaPhone.run({ action: String(aktion || ''), args });
    const short = String(r.text || '').split('\n\n')[0];
    if (aktion !== 'bildschirm' && short) addMsg('tool', '📱 ' + short);
    if (r.ok && short && !['akku', 'bildschirm', 'scrollen', 'taste'].includes(aktion)) phoneLog(short);
    return r.text || (r.ok ? 'Erledigt.' : 'Hat nicht geklappt.');
  }
  catch (e) { return 'Fehler: ' + e.message; }
}

/* ================= Google-Dienste (über Nova am PC) ================= */
const GOOGLE_ACTIONS = ['kalender_termine', 'kalender_anlegen', 'kalender_loeschen', 'mails_suchen', 'mail_lesen', 'mail_entwurf', 'mail_senden',
  'aufgaben', 'aufgabe_anlegen', 'aufgabe_erledigt', 'drive_suchen', 'kontakt_suchen', 'youtube_suchen'];
const GOOGLE_DESC = 'Google-Dienste des Nutzers (laufen über Nova am PC): aktion = kalender_termine (zeitraum=heute/morgen/woche/monat, suche), '
  + "kalender_anlegen (titel, start='morgen 15:00', dauer_minuten, ort), kalender_loeschen (suche), mails_suchen (suche=Gmail-Suche, anzahl), "
  + 'mail_lesen (id), mail_entwurf / mail_senden (an=E-Mail, betreff, text), aufgaben, aufgabe_anlegen (titel, faellig), aufgabe_erledigt (suche), '
  + 'drive_suchen (suche), kontakt_suchen (name), youtube_suchen (suche). Senden/Löschen bestätigt der Nutzer.';
const GOOGLE_PROPS = { aktion: { type: 'string', enum: GOOGLE_ACTIONS }, zeitraum: { type: 'string' }, suche: { type: 'string' }, titel: { type: 'string' },
  start: { type: 'string' }, dauer_minuten: { type: 'number' }, ort: { type: 'string' }, id: { type: 'string' }, an: { type: 'string' },
  betreff: { type: 'string' }, text: { type: 'string' }, anzahl: { type: 'number' }, faellig: { type: 'string' }, name: { type: 'string' } };
const canGoogle = () => !!(cfg.google && pc);
async function runGoogle(input) {
  const { aktion, ...args } = input || {};
  if (aktion === 'mail_senden' && !(await askConfirm(`Mail an ${args.an || '?'} senden?`, `Betreff: ${args.betreff || ''}\n\n${args.text || ''}`))) return 'Der Nutzer hat abgelehnt – nicht gesendet.';
  if (aktion === 'kalender_loeschen' && !(await askConfirm(`Termin „${args.suche || ''}“ löschen?`, 'Google-Kalender'))) return 'Der Nutzer hat abgelehnt.';
  setState('thinking', 'frage Google');
  try {
    if (pcOnline) {
      const r = await pcFetch('/phone/google', { method: 'POST', body: JSON.stringify({ action: aktion, args }) }, 60000);
      return (await r.json()).text;
    }
    return await relayGoogle(aktion, args);
  } catch (e) { return 'Google gerade nicht erreichbar: ' + e.message; }
}

/* ================= Gehirn unterwegs: Gemini (Google) direkt =================
 * Googles eigene Schnittstelle (generativelanguage.googleapis.com). Websuche über "Google-Suche" als Werkzeug. */
function brainNow() {
  const want = cfg.brain === 'auto' ? (cfg.pcProvider === 'gemini' || cfg.pcProvider === 'claude' ? cfg.pcProvider : '') : cfg.brain;
  if (want === 'gemini' && cfg.gemKey) return 'gemini';
  if (want === 'claude' && cfg.key) return 'claude';
  return cfg.key ? 'claude' : cfg.gemKey ? 'gemini' : (want || 'claude');
}
async function askBrain(text, voice) { return brainNow() === 'gemini' ? askGemini(text, voice) : askClaude(text, voice); }
const GEM = 'https://generativelanguage.googleapis.com/v1beta';
let gemModels = null;
async function geminiModels() {
  if (cfg.gemModel && cfg.gemModel !== 'auto') return [cfg.gemModel, 'gemini-flash-latest'];
  if (gemModels) return gemModels;
  let ranked = [];
  try {
    const j = await (await fetch(`${GEM}/models?pageSize=200&key=${encodeURIComponent(cfg.gemKey)}`)).json();
    const bad = /lite|image|tts|audio|live|embedding|exp|thinking|8b/;
    ranked = (j.models || []).map(m => m.name.replace('models/', ''))
      .map(id => { const mm = id.match(/^gemini-(\d+(?:\.\d+)?)-flash/); return mm && !bad.test(id) ? [parseFloat(mm[1]), !id.includes('preview'), -id.length, id] : null; })
      .filter(Boolean).sort((a, b) => b[0] - a[0] || b[1] - a[1] || b[2] - a[2]).map(x => x[3]);
  } catch {}
  gemModels = [...new Set([...ranked.slice(0, 3), 'gemini-flash-latest'])];
  return gemModels;
}
class GemError extends Error { constructor(status, body) { super(body); this.status = status; this.body = body; } }
async function gemCall(model, body, onText, signal, stream = true) {
  const url = `${GEM}/models/${model}:${stream ? 'streamGenerateContent?alt=sse&' : 'generateContent?'}key=${encodeURIComponent(cfg.gemKey)}`;
  const r = await fetch(url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body), signal });
  if (!r.ok) throw new GemError(r.status, await r.text().catch(() => ''));
  if (!stream) return await r.json();
  const parts = [], out = { parts, usage: null, finish: null, grounding: null };
  const reader = r.body.getReader(), dec = new TextDecoder(); let buf = '';
  const take = data => {
    const j = JSON.parse(data), c = (j.candidates || [])[0];
    if (j.usageMetadata) out.usage = j.usageMetadata;
    if (!c) return;
    if (c.finishReason) out.finish = c.finishReason;
    if (c.groundingMetadata) out.grounding = c.groundingMetadata;
    for (const p of (c.content && c.content.parts) || []) {
      const last = parts[parts.length - 1];
      if (p.text !== undefined && !p.thought) {
        onText(p.text);
        if (last && last.text !== undefined && !last.thought && !last.functionCall && !p.thoughtSignature) last.text += p.text; else parts.push({ ...p });
      } else parts.push({ ...p });            // Werkzeugaufrufe, Gedanken und Signaturen unverändert behalten
    }
  };
  for (;;) {
    const { value, done } = await reader.read(); if (done) break;
    buf += dec.decode(value, { stream: true }); let i;
    while ((i = buf.search(/\r?\n\r?\n/)) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i).replace(/^\r?\n\r?\n/, '');
      const data = chunk.split(/\r?\n/).filter(l => l.startsWith('data:')).map(l => l.slice(5).trim()).join('');
      if (data) take(data);
    }
  }
  const rest = buf.split(/\r?\n/).filter(l => l.startsWith('data:')).map(l => l.slice(5).trim()).join('');
  if (rest) take(rest);
  return out;
}
function gemTools() {
  const decl = [
    { name: 'websuche', description: 'Sucht aktuelle Infos im Internet (Nachrichten, Wetter, Preise, Öffnungszeiten, Ergebnisse, Fakten, die sich ändern können).',
      parameters: { type: 'object', properties: { frage: { type: 'string', description: 'Die Suchfrage, vollständig, mit Ort/Datum falls wichtig' } }, required: ['frage'] } },
    { name: 'merken', description: 'Merkt sich dauerhaft eine Information über den Nutzer (z. B. Vorlieben, Namen).',
      parameters: { type: 'object', properties: { fakt: { type: 'string' } }, required: ['fakt'] } },
    { name: 'vergessen', description: 'Löscht Gemerktes, das zu "was" passt.',
      parameters: { type: 'object', properties: { was: { type: 'string' } }, required: ['was'] } },
    { name: 'erinnerung', description: "Legt einen Termin/eine Erinnerung an: in minuten Minuten ODER zeit ('15:30', 'morgen 9:00', '24.12. 18:00'). anrufen=true: Nova ruft dann an. Wird mit Nova am PC abgeglichen.",
      parameters: { type: 'object', properties: { text: { type: 'string' }, minuten: { type: 'number' }, zeit: { type: 'string' }, anrufen: { type: 'boolean' } }, required: ['text'] } }];
  if (canGoogle()) decl.unshift({ name: 'google', description: GOOGLE_DESC, parameters: { type: 'object', properties: GOOGLE_PROPS, required: ['aktion'] } });
  if (canPhone()) decl.unshift({ name: 'handy', description: HANDY_DESC,
    parameters: { type: 'object', properties: HANDY_PROPS, required: ['aktion'] } });
  if (hasRelay()) decl.unshift({ name: 'pc_auftrag', description: 'Lässt Nova auf dem PC des Nutzers eine Aufgabe erledigen oder etwas nachsehen (Programme öffnen/schließen, Lautstärke, Dateien, Musik, Herunterfahren, Fragen zum PC …) und das ganze Smart Home (Licht, Steckdosen, Heizung, Rollläden, Szenen, Kaffeevollautomat, Spülmaschine …). Der PC ist zu Hause; die Antwort kommt von dort zurück.',
    parameters: { type: 'object', properties: { auftrag: { type: 'string', description: 'Der Auftrag in eigenen Worten, vollständig' } }, required: ['auftrag'] } });
  return [{ functionDeclarations: decl }];
}
// Websuche: eigene kurze Anfrage mit Google-Suche, Ergebnis + Quellen gehen an das Gespräch zurück
async function gemSearch(model, frage, sources, signal) {
  setState('thinking', 'sucht im Netz');
  const ort = cfg.city ? ` Der Nutzer ist in/bei ${cfg.city}.` : '';
  const j = await gemCall(model, { contents: [{ role: 'user', parts: [{ text: `${frage}\n\nAntworte sachlich auf Deutsch mit den wichtigsten aktuellen Fakten (Datum heute: ${new Date().toLocaleDateString('de-DE')}).${ort}` }] }],
    tools: [{ google_search: {} }] }, () => {}, signal, false);
  const c = (j.candidates || [])[0] || {};
  for (const g of ((c.groundingMetadata || {}).groundingChunks || [])) if (g.web && g.web.uri) sources.push({ url: g.web.uri, title: g.web.title || g.web.uri, label: (g.web.title || '').replace(/^www\./, '') });
  addGemUsage(j.usageMetadata);
  return ((c.content && c.content.parts) || []).map(p => p.text || '').join('').trim() || 'Keine Ergebnisse gefunden.';
}
function addGemUsage(u) {
  if (!u) return;
  const cur = usage(); cur.calls += 1; cur.gemini = (cur.gemini || 0) + 1; store.set('usage', cur); showCost();
}
function friendlyGem(e) {
  if (e.name === 'AbortError') return '';
  if (e instanceof TypeError) return 'Keine Verbindung zum Internet, Sir.';
  const b = String(e.body || e.message || '').toLowerCase();
  if (e.status === 400 && /api key|api_key/.test(b) || e.status === 401 || e.status === 403) return 'Der Gemini-Key stimmt nicht, Sir. Bitte in den Einstellungen prüfen.';
  if (e.status === 429) return 'Das Gemini-Kontingent ist gerade ausgeschöpft, Sir. Bitte etwas warten oder in den Einstellungen Claude wählen.';
  if (e.status >= 500) return 'Gemini ist gerade überlastet, Sir. Versuchen Sie es gleich noch einmal.';
  return 'Verzeihung, Sir, da ist etwas schiefgegangen: ' + (e.status ? `Fehler ${e.status}` : e.message);
}
async function askGemini(text, voice) {
  if (!cfg.gemKey) {
    const m = 'Für Gemini brauche ich einen Gemini-Key, Sir. Koppeln Sie mich einmal mit dem PC, oder tragen Sie ihn in den Einstellungen ein.';
    addMsg('bot', m); if (voice) sayText(m); return;
  }
  const sys = systemBlocks().map(b => b.text).join('\n\n');
  const contents = [...conv.map(m => ({ role: m.role === 'assistant' ? 'model' : 'user', parts: [{ text: m.content }] })),
                    { role: 'user', parts: [{ text }] }];
  const split = new Splitter(), sources = [], vo = new VoiceOut();
  let reply = '', bubble = null;
  abortCtl = new AbortController();
  setState('thinking');
  const onText = t => {
    if (!t) return;
    reply += t;
    if (!bubble) bubble = addMsg('bot', '');
    bubble.firstChild ? bubble.firstChild.textContent = reply : bubble.append(reply);
    $('log').scrollTop = 1e9;
    if (voice) for (const s of split.feed(t)) vo.say(s);
  };
  const models = await geminiModels();
  let mi = 0;
  try {
    for (let round = 0; round < 6; round++) {
      const body = { systemInstruction: { parts: [{ text: sys }] }, contents, tools: gemTools(), generationConfig: { maxOutputTokens: 2048 } };
      let res;
      for (let attempt = 0; ; attempt++) {
        try { res = await gemCall(models[mi], body, onText, abortCtl.signal); break; }
        catch (e) {
          if ((e.status === 503 || e.status === 500 || e.status === 404) && !reply && mi < models.length - 1) { mi++; continue; }   // anderes Modell
          if (e.status === 503 && attempt < 2 && !reply) { await new Promise(r => setTimeout(r, 1500 * (attempt + 1))); continue; }
          throw e;
        }
      }
      addGemUsage(res.usage || {});
      contents.push({ role: 'model', parts: res.parts.length ? res.parts : [{ text: '' }] });
      const calls = res.parts.filter(p => p.functionCall);
      if (!calls.length) break;
      const answers = [];
      for (const p of calls) {
        const { name, args } = p.functionCall;
        let result;
        try { result = name === 'websuche' ? await gemSearch(models[mi], String((args || {}).frage || text), sources, abortCtl.signal) : await runTool(name, args || {}); }
        catch (e) { if (e.name === 'AbortError') throw e; result = 'Fehler: ' + e.message; }
        answers.push({ functionResponse: { name, response: { result: String(result) } } });
      }
      contents.push({ role: 'user', parts: answers });
      setState('thinking');
    }
  } catch (e) {
    const m = friendlyGem(e);
    if (m) { addMsg('err', m); if (voice) sayText(m); }
    if (!reply) { setState('error'); setTimeout(() => state === 'error' && setState('idle'), 2500); return; }
  } finally { abortCtl = null; }
  if (voice) { for (const s of split.flush()) vo.say(s); vo.end(); }
  if (bubble && sources.length) { const seen = new Set(); bubble.remove(); addMsg('bot', reply, sources.filter(s => !seen.has(s.url) && seen.add(s.url))); }
  if (reply) { conv.push({ role: 'user', content: text }, { role: 'assistant', content: reply }); conv = conv.slice(-16); }
  if (!voice || !reply) setState('idle');
}

async function askClaude(text, voice) {
  if (!cfg.key) {
    const m = 'Für unterwegs brauche ich einen Claude-Key, Sir. Koppeln Sie mich einmal zu Hause mit dem PC, oder tragen Sie ihn in den Einstellungen ein.';
    addMsg('bot', m); if (voice) sayText(m); return;
  }
  const lim = parseFloat(String(cfg.limit).replace(',', '.'));
  if (lim > 0 && usage().usd >= lim) {
    const m = `Das Monatslimit von ${lim} Dollar ist erreicht, Sir.`; addMsg('bot', m); if (voice) sayText(m); return;
  }
  const model = (STRONG.test(text) || text.length > 400) ? cfg.strong : cfg.fast;
  const messages = [...conv, { role: 'user', content: text }];
  const split = new Splitter(), sources = [], vo = new VoiceOut();
  let reply = '', bubble = null, spokeFiller = false;
  abortCtl = new AbortController();
  setState('thinking');
  const onText = t => {
    reply += t;
    if (!bubble) bubble = addMsg('bot', '');
    bubble.firstChild ? bubble.firstChild.textContent = reply : bubble.append(reply);
    $('log').scrollTop = 1e9;
    if (voice) for (const s of split.feed(t)) vo.say(s);
  };
  try {
    for (let round = 0; round < 6; round++) {
      const body = { model, max_tokens: 2048, system: systemBlocks(), tools: tools(model), messages,
        output_config: { effort: model === cfg.strong ? 'medium' : 'low' },
        cache_control: { type: 'ephemeral' } };          // Gesprächsverlauf automatisch mitcachen (5 Min.)
      if (model === cfg.strong) body.fallbacks = 'default';
      let res;
      for (let attempt = 0; ; attempt++) {
        try { res = await claudeStream(body, onText, abortCtl.signal); break; }
        catch (e) {
          if (e.status === 400 && body.fallbacks && /fallback|beta/i.test(e.body)) { delete body.fallbacks; continue; }
          if (e.status === 400 && body.cache_control && /cache_control|ttl/i.test(e.body)) { delete body.cache_control; continue; }
          if ((e.status === 529 || e.status === 503) && attempt < 2 && !reply) { await new Promise(r => setTimeout(r, 1500 * (attempt + 1))); continue; }
          throw e;
        }
      }
      addUsage(res.model || model, res.usage);
      for (const b of res.content) {
        if (b.type === 'web_search_tool_result' && Array.isArray(b.content)) {
          for (const s of b.content) if (s.url) sources.push({ url: s.url, title: s.title });
          if (!spokeFiller && voice && !reply) { spokeFiller = true; }
        }
        if (b.type === 'server_tool_use' && !reply) setState('thinking', 'sucht im Netz');
      }
      messages.push({ role: 'assistant', content: res.content.map(({ _bad, ...b }) => b) });
      if (res.stop_reason === 'pause_turn') continue;                       // Websuche läuft weiter
      if (res.stop_reason === 'refusal') { if (!reply) onText('Dabei kann ich leider nicht helfen, Sir.'); break; }
      if (res.stop_reason === 'max_tokens') break;
      const calls = res.content.filter(b => b.type === 'tool_use');
      if (res.stop_reason !== 'tool_use' || !calls.length) break;
      messages.push({ role: 'user', content: calls.map(c => c._bad
        ? { type: 'tool_result', tool_use_id: c.id, content: 'Ungültige Eingabe – bitte erneut versuchen.', is_error: true }
        : { type: 'tool_result', tool_use_id: c.id, content: null }) });
      for (const [i, c] of calls.entries()) if (!c._bad) messages[messages.length - 1].content[i].content = String(await runTool(c.name, c.input || {}));
    }
  } catch (e) {
    const m = friendly(e);
    if (m) { addMsg('err', m); if (voice) sayText(m); }
    if (!reply) { setState('error'); setTimeout(() => state === 'error' && setState('idle'), 2500); return; }
  } finally { abortCtl = null; }
  if (voice) { for (const s of split.flush()) vo.say(s); vo.end(); }
  if (bubble && sources.length) { const seen = new Set(); bubble.remove(); addMsg('bot', reply, sources.filter(s => !seen.has(s.url) && seen.add(s.url))); }
  if (reply) {
    conv.push({ role: 'user', content: text }, { role: 'assistant', content: reply });
    conv = conv.slice(-16);
  }
  if (!voice || !reply) setState('idle');
}

/* ================= Nova am PC (im Heimnetz) ================= */
let pcOnline = false, pcAbort = false, pcBusy = false;
// Chrome: Zugriff von der App (https) auf den PC im Heimnetz braucht die Erlaubnis "Geräte im lokalen Netzwerk"
function isPrivateHost(u) {
  try {
    const h = new URL(u).hostname;
    return /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.)/.test(h) || h.endsWith('.local') || h.startsWith('[fd') || h.startsWith('[fe80');
  } catch { return false; }
}
async function pcFetch(path, opts = {}, ms = 30000) {
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), ms);
  const lna = !SERVED_BY_PC && isPrivateHost(pc.u) ? { targetAddressSpace: 'local' } : {};
  try {
    return await fetch(pc.u + path, { ...opts, ...lna, signal: ctl.signal, cache: 'no-store',
      headers: { 'content-type': 'application/json', 'x-nova-token': pc.t, ...(opts.headers || {}) } });
  } finally { clearTimeout(timer); }
}
async function checkPc() {
  if (!pc) { pcOnline = false; return showMode(); }
  try {
    const r = await pcFetch('/phone/ping', {}, 3500);
    if (r.status === 401) { pcOnline = false; pcState = 'abgelehnt (neu koppeln)'; }
    else { const j = await r.json(); pcOnline = !!j.ok; pcState = pcOnline ? 'verbunden' : 'nicht erreichbar'; }
  } catch { pcOnline = false; pcState = 'nicht erreichbar (nicht im Heimnetz?)'; }
  showMode();
}
let pcState = '';
function usePc() { return pcOnline && cfg.usePc; }
function showMode() {
  const m = $('mode');
  if (usePc()) { m.textContent = '🖥 PC verbunden'; m.className = 'chip pc'; }
  else {
    const b = brainNow() === 'gemini' ? 'Gemini' : 'Claude';
    m.textContent = (pc && cfg.usePc ? 'Unterwegs' : 'Handy') + ' · ' + b + (hasRelay() ? ' · PC fern' : '');
    m.title = hasRelay() ? 'PC-Aufträge gehen über die verschlüsselte Fernverbindung' : '';
    m.className = 'chip away';
  }
}
async function syncFromPc(announce) {
  if (!pc) return;
  try {
    const r = await pcFetch('/phone/sync', {}, 6000);
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const s = await r.json();
    if (s.key) cfg.key = s.key;
    if (s.gemini_key) cfg.gemKey = s.gemini_key;
    if (s.provider) cfg.pcProvider = s.provider;
    if (s.gemini_model) cfg.gemModel = s.gemini_model;
    if ('google' in s) cfg.google = !!s.google;
    gemModels = null;
    if (s.name) cfg.name = s.name;
    if (s.anrede) cfg.anrede = s.anrede;
    if (s.personality) cfg.pcPersonality = s.personality;
    cfg.memory = s.memory || '';
    for (const k of ['city', 'fast', 'strong', 'price_fast', 'price_strong']) if (s[k]) cfg[k] = s[k];
    if (s.limit !== undefined && !cfg.limit) cfg.limit = s.limit || '';
    saveCfg(); applyName();
    if (announce) addMsg('tool', '✓ Mit dem PC gekoppelt – Einstellungen übernommen.');
  } catch (e) {
    if (hasRelay()) {
      const ok = await relaySync().catch(() => false);
      if (announce) addMsg(ok ? 'tool' : 'err', ok ? '✓ Gekoppelt – Einstellungen über die Fernverbindung übernommen.'
        : 'Kopplung gespeichert. Der PC antwortet gerade weder im WLAN noch über die Fernverbindung – läuft Nova dort?');
    } else if (announce) addMsg('err', 'Kopplung gespeichert, aber der PC antwortet gerade nicht. Ist das Handy im selben WLAN wie der PC?');
  }
}
async function askPc(text, voice) {
  pcBusy = true; pcAbort = false;
  setState('thinking');
  let after = 0, bubble = null;
  try {
    const r = await pcFetch('/phone/say', { method: 'POST', body: JSON.stringify({ text }) }, 8000);
    if (!r.ok) throw new Error('HTTP ' + r.status);
    after = (await r.json()).after || 0;
    for (let rounds = 0; rounds < 60 && !pcAbort; rounds++) {
      const ev = await (await pcFetch(`/phone/events?after=${after}&wait=20`, {}, 28000)).json();
      for (const e of ev.events) {
        after = e.seq;
        if (e.type === 'status') { if (state !== 'speaking') setState('thinking', e.text); }
        else if (e.type === 'tool' && e.text) addMsg('tool', e.text);
        else if (e.type === 'reply') { bubble = addMsg('bot', e.text, e.sources); }
        else if (e.type === 'audio' && voice && !pcAbort) enqueueSpeech({ mp3: e.data });
        else if (e.type === 'noaudio' && voice && !pcAbort) sayText(e.text);
        else if (e.type === 'error') addMsg('err', e.text);
        else if (e.type === 'confirm') confirmPc(e);
        else if (e.type === 'done' || e.type === 'stopped') { rounds = 1e9; break; }
      }
    }
  } catch (e) {
    pcOnline = false; showMode();
    addMsg('err', 'Die Verbindung zum PC ist abgebrochen – ich antworte selbst.');
    pcBusy = false;
    return askBrain(text, voice);
  } finally { pcBusy = false; }
  if (!speaking) setState('idle');
}
function confirmPc(e) {
  askConfirm(e.title, e.detail).then(ok => pcFetch('/phone/confirm', { method: 'POST', body: JSON.stringify({ id: e.id, ok }) }).catch(() => {}));
}

/* ================= Fernverbindung (Handy und PC in verschiedenen Netzen) =================
 * Über einen öffentlichen Vermittlungsdienst (ntfy). Jede Nachricht ist Ende-zu-Ende verschlüsselt (AES-256-GCM);
 * der Schlüssel kommt nur aus dem QR-Code. Der PC verbindet sich ebenfalls nur nach außen – nichts freizugeben. */
const hasRelay = () => !!(pc && pc.r && pc.k && window.crypto && crypto.subtle);
const b64u = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const unb64u = s => { s = s.replace(/-/g, '+').replace(/_/g, '/'); return Uint8Array.from(atob(s + '==='.slice((s.length + 3) % 4)), c => c.charCodeAt(0)); };
async function rKey() { if (!relayKey) relayKey = await crypto.subtle.importKey('raw', unb64u(pc.k), 'AES-GCM', false, ['encrypt', 'decrypt']); return relayKey; }
const topicPc = () => `nova-${pc.r}-pc`, topicPh = () => `nova-${pc.r}-ph`;
async function seal(obj, topic) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: new TextEncoder().encode(topic) }, await rKey(), new TextEncoder().encode(JSON.stringify(obj)));
  const all = new Uint8Array(12 + ct.byteLength); all.set(iv); all.set(new Uint8Array(ct), 12);
  return 'n1.' + b64u(all);
}
async function unseal(text, topic) {
  if (!text || !text.startsWith('n1.')) throw new Error('fremd');
  const raw = unb64u(text.slice(3));
  const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: raw.slice(0, 12), additionalData: new TextEncoder().encode(topic) }, await rKey(), raw.slice(12));
  return JSON.parse(new TextDecoder().decode(pt));
}
const rid = () => b64u(crypto.getRandomValues(new Uint8Array(9)));
const rid_ = rid;
async function relaySend(obj) {
  obj = { id: rid(), ...obj, ts: Date.now(), from: 'phone' };
  let msg = await seal(obj, topicPc());
  while (msg.length > 3900 && obj.text) { obj.text = obj.text.slice(0, Math.floor(obj.text.length * 0.8)); msg = await seal(obj, topicPc()); }
  const r = await fetch(`${pc.s}/${topicPc()}`, { method: 'POST', body: msg });
  if (!r.ok) throw new Error('Vermittlung: HTTP ' + r.status);
}
// Antworten des PCs mitlesen (Stream), bis onMsg true zurückgibt oder die Zeit abläuft
async function relayListen(sinceSec, onMsg, ms, ctl) {
  const timer = setTimeout(() => ctl.abort(), ms);
  try {
    const r = await fetch(`${pc.s}/${topicPh()}/json?since=${sinceSec}`, { signal: ctl.signal, cache: 'no-store' });
    const reader = r.body.getReader(), dec = new TextDecoder(); let buf = '';
    for (;;) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true }); let i;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
        if (!line) continue;
        let ev; try { ev = JSON.parse(line); } catch { continue; }
        if (ev.event !== 'message') continue;
        let obj; try { obj = await unseal(ev.message, topicPh()); } catch { continue; }
        if (ev.attachment && ev.attachment.url) obj._att = ev.attachment.url;
        if (obj.from !== 'pc' || Math.abs(Date.now() - obj.ts) > 300000) continue;
        if (await onMsg(obj)) return true;
      }
    }
  } catch (e) { if (e.name !== 'AbortError') throw e; } finally { clearTimeout(timer); }
  return false;
}
// Auftrag an Nova am PC schicken und auf die Antwort warten
async function relayTask(text) {
  const id = rid(), ctl = new AbortController(), since = Math.floor(Date.now() / 1000) - 5;
  let acked = false, answer = null;
  const listening = relayListen(since, async o => {
    if (o.rid !== id) return false;
    if (o.t === 'ack') { acked = true; setState('thinking', 'PC arbeitet'); }
    else if (o.t === 'confirm') {
      const ok = await askConfirm(o.title, o.detail);
      relaySend({ t: 'confirm_reply', cid: o.cid, ok }).catch(() => {});
    } else if (o.t === 'answer') { answer = o; return true; }
    return false;
  }, 150000, ctl).catch(e => { answer = answer || { error: 'Vermittlung nicht erreichbar: ' + e.message }; });
  await new Promise(r => setTimeout(r, 400));           // Stream steht, bevor der Auftrag rausgeht
  setState('thinking', 'verbinde mit PC');
  try { await relaySend({ t: 'ask', id, text }); } catch (e) { ctl.abort(); return 'Die Fernverbindung ist nicht erreichbar (' + e.message + ').'; }
  const ackTimer = setTimeout(() => { if (!acked && !answer) ctl.abort(); }, 15000);
  await listening; clearTimeout(ackTimer);
  if (!acked && !answer) return 'Der PC antwortet nicht – er ist vermutlich aus, oder Nova läuft dort nicht.';
  if (!answer) return 'Der PC hat nicht rechtzeitig geantwortet.';
  for (const t of answer.tools || []) addMsg('tool', '🖥 ' + t);
  return [answer.text, answer.error ? 'Fehler am PC: ' + answer.error : ''].filter(Boolean).join('\n') || 'Erledigt.';
}
async function relaySync() {
  const id = rid(), ctl = new AbortController(), since = Math.floor(Date.now() / 1000) - 5;
  let got = null;
  const l = relayListen(since, async o => { if (o.rid === id && o.t === 'sync') { got = o; return true; } return false; }, 12000, ctl);
  await new Promise(r => setTimeout(r, 400));
  await relaySend({ t: 'sync', id });
  await l;
  if (!got) return false;
  if (got.key) cfg.key = got.key;
  if (got.gemini_key) cfg.gemKey = got.gemini_key;
  if (got.provider) cfg.pcProvider = got.provider;
  if (got.gemini_model) cfg.gemModel = got.gemini_model;
  if ('google' in got) cfg.google = !!got.google;
  gemModels = null;
  if (got.name) cfg.name = got.name;
  cfg.memory = got.memory || cfg.memory;
  for (const k of ['city', 'fast', 'strong']) if (got[k]) cfg[k] = got[k];
  if (got.limit && !cfg.limit) cfg.limit = got.limit;
  saveCfg(); applyName(); return true;
}
async function relaySync2(since, data) {
  const rid = rid_(), ctl = new AbortController(), t0 = Math.floor(Date.now() / 1000) - 5;
  // in Teile aufteilen (eine Nachricht darf höchstens ~4 KB groß sein)
  const parts = [], cur = () => parts[parts.length - 1];
  const fresh = () => parts.push({ memory: [], reminders: [], tomb: {}, log: [] });
  fresh();
  const size = p => JSON.stringify(p).length;
  for (const [k, list] of [['memory', data.memory], ['reminders', data.reminders], ['log', data.log]]) for (const it of list) { if (size(cur()) + JSON.stringify(it).length > 2200) fresh(); cur()[k].push(it); }
  for (const [k, v] of Object.entries(data.tomb)) { if (size(cur()) > 2200) fresh(); cur().tomb[k] = v; }
  let got = null;
  const l = relayListen(t0, async o => { if (o.rid === rid && o.t === 'sync2_data') { got = o; return true; } return false; }, 25000, ctl);
  await new Promise(r => setTimeout(r, 300));
  for (let i = 0; i < parts.length; i++) await relaySend({ t: 'sync2', rid, since, data: parts[i], last: i === parts.length - 1 });
  await l;
  if (!got || !got._att) return null;
  const raw = await fetchBytes(got._att);
  const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: raw.slice(0, 12), additionalData: new TextEncoder().encode(topicPh()) }, await rKey(), raw.slice(12));
  return JSON.parse(new TextDecoder().decode(pt));
}
async function relayGoogle(action, args) {
  const id = rid(), ctl = new AbortController(), since = Math.floor(Date.now() / 1000) - 5;
  let got = null;
  const l = relayListen(since, async o => { if (o.rid === id && o.t === 'google_result') { got = o; return true; } return false; }, 60000, ctl);
  await new Promise(r => setTimeout(r, 300));
  await relaySend({ t: 'google', id, action, args });
  await l;
  if (!got) return 'Nova am PC antwortet nicht (aus, oder keine Verbindung).';
  if (got.file && got._att) {
    const raw = await fetchBytes(got._att);
    const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: raw.slice(0, 12), additionalData: new TextEncoder().encode(topicPh()) }, await rKey(), raw.slice(12));
    return new TextDecoder().decode(pt);
  }
  return got.text || 'Erledigt.';
}
async function relayPing() {
  const id = rid(), ctl = new AbortController(), since = Math.floor(Date.now() / 1000) - 5;
  let pong = null;
  const l = relayListen(since, async o => { if (o.rid === id && o.t === 'pong') { pong = o; return true; } return false; }, 12000, ctl);
  await new Promise(r => setTimeout(r, 400));
  await relaySend({ t: 'ping', id });
  await l; return pong;
}
function askConfirm(title, detail) {
  return new Promise(res => {
    $('cTitle').textContent = title || 'Bestätigen?'; $('cDetail').textContent = detail || '';
    $('confirm').style.display = 'flex';
    if (cfg.convo) sayText(title || '');
    const answer = ok => { $('confirm').style.display = 'none'; res(ok); };
    $('cYes').onclick = () => answer(true); $('cNo').onclick = () => answer(false);
  });
}

/* ================= PC-Stimme unterwegs =================
 * Der PC erzeugt die Sprache mit seiner Stimme (z. B. Conrad) und schickt sie als verschlüsselten Anhang zurück. */
let pcVoiceDownUntil = 0;
const CapHttp = plugin('CapacitorHttp');
function pcVoiceOn() { return hasRelay() && cfg.pcVoice !== false && !usePc() && Date.now() > pcVoiceDownUntil; }
async function fetchBytes(url) {
  if (CapHttp) {                                     // App: nativer Abruf (keine Browser-Sperren)
    const r = await CapHttp.request({ url, method: 'GET', responseType: 'arraybuffer' });
    return Uint8Array.from(atob(r.data), c => c.charCodeAt(0));
  }
  const r = await fetch(url, { cache: 'no-store' });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return new Uint8Array(await r.arrayBuffer());
}
async function relayVoice(text) {
  const id = rid(), ctl = new AbortController(), since = Math.floor(Date.now() / 1000) - 5;
  let got = null;
  const l = relayListen(since, async o => { if (o.rid === id && o.t === 'tts_audio') { got = o; return true; } return false; }, 6000, ctl);
  await new Promise(r => setTimeout(r, 300));
  await relaySend({ t: 'tts', id, text });
  await l;
  if (!got || !got._att) return null;
  const raw = await fetchBytes(got._att);
  const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: raw.slice(0, 12), additionalData: new TextEncoder().encode(topicPh()) }, await rKey(), raw.slice(12));
  return URL.createObjectURL(new Blob([pt], { type: 'audio/mpeg' }));
}
// Verteilt eine Antwort auf die Stimme: erster Satz sofort, der Rest gesammelt (spart Nachrichten)
class VoiceOut {
  constructor() { this.pc = pcVoiceOn(); this.first = true; this.buf = []; }
  say(s) {
    if (!this.pc) return sayText(s);
    const c = cleanForSpeech(s); if (!/\w/.test(c)) return;
    if (this.first) { this.first = false; this.push(c); } else this.buf.push(c);
  }
  end() { if (this.pc && this.buf.length) { this.push(this.buf.join(' ')); this.buf = []; } }
  push(c) { enqueueSpeech({ text: c, pending: relayVoice(c).catch(() => null) }); }
}

/* ================= Ablauf ================= */
async function submit(text, voice = false, tag = '') {
  text = (text || '').trim();
  if (!text) return;
  stopSpeech();
  addMsg('user', tag + text);
  if (voice) hint('');
  // im Anruf: Verabschiedung beendet das Gespräch
  if (inCall && /\b(tschüss|tschau|ciao|auf wiederhören|bis später|bis dann|das war'?s|das war es|das wär'?s|leg auf|auflegen|nichts mehr|ende)\b|^(danke|nein danke|nein)[.! ]*$/i.test(text)) {
    endCall('Sehr wohl, Sir. Auf Wiederhören.'); return;
  }
  if (usePc()) await askPc(text, voice);
  else await askBrain(text, voice);
  afterAnswer(voice, text);
}
function stopAll() {
  stopSpeech();
  if (abortCtl) abortCtl.abort();
  if (pcBusy) { pcAbort = true; pcFetch('/phone/stop', { method: 'POST' }).catch(() => {}); }
  stopListening();
  setState('idle'); hint('');
}
$('mic').onclick = () => { if (state === 'thinking' || state === 'speaking') stopAll(); else listen(false); };
$('send').onclick = () => { const t = $('text').value; $('text').value = ''; submit(t, false); };
$('text').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); $('send').onclick(); } });

/* ================= Einstellungen ================= */
function applyName() { $('title').textContent = (cfg.name || 'Nova').toUpperCase(); document.title = cfg.name || 'Nova'; }
function renderPc() {
  const box = $('pcInfo'), btns = $('pcButtons'); btns.innerHTML = '';
  const mk = (label, fn, sec = true) => { const b = document.createElement('button'); b.className = 'btn' + (sec ? ' sec' : ''); b.textContent = label; b.onclick = fn; btns.append(b); };
  if (NATIVE) mk('📷 QR-Code vom PC scannen', scanPairing, !!pc);
  mk('Kopplungslink einfügen', pastePairing);
  if (!pc) { box.textContent = 'Noch nicht mit dem PC gekoppelt.'; return; }
  box.textContent = `Gekoppelt mit ${pc.n || 'Nova'} (${pc.u}) – im Heimnetz: ${pcState || 'wird geprüft …'}` + (hasRelay() ? ' · Fernverbindung: eingerichtet' : '');
  mk('Verbindung testen', async () => { box.textContent = 'Prüfe …'; await checkPc(); if (pcOnline) await syncFromPc(false); renderPc(); }, false);
  if (!SERVED_BY_PC && !NATIVE && pcState.startsWith('nicht erreichbar')) {
    mk('Ausweichweg: App direkt vom PC öffnen', () => {
      const p = btoa(JSON.stringify({ u: pc.u, t: pc.t, n: pc.n })).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
      location.href = pc.u + '/phone/app/#pair=' + p;
    });
  }
  if (hasRelay()) mk('Fernverbindung testen', async () => {
    box.textContent = 'Prüfe Fernverbindung …';
    try { const p = await relayPing(); box.textContent = p ? `✓ Fernverbindung zu ${p.name || 'Nova'} steht (über ${new URL(pc.s).hostname}, verschlüsselt).` : '✗ Der PC antwortet nicht über die Fernverbindung (aus, oder Nova läuft nicht).'; }
    catch (e) { box.textContent = '✗ Vermittlung nicht erreichbar: ' + e.message; }
  });
  mk('Kopplung entfernen', () => { if (confirm('Kopplung mit dem PC entfernen?')) { pc = null; store.set('pc', null); pcOnline = false; showMode(); renderPc(); setupCalls(false, true); } });
}
$('setBtn').onclick = () => {
  refreshWatch();
  $('sKey').value = cfg.key; $('sGemKey').value = cfg.gemKey; $('sBrain').value = cfg.brain || 'auto'; $('sName').value = cfg.name; $('sAnrede').value = anrede(); $('sCity').value = cfg.city; $('sLimit').value = cfg.limit;
  $('sConvo').checked = !!cfg.convo; $('sUsePc').checked = !!cfg.usePc; $('sPers').value = cfg.personality;
  $('sVoice').value = cfg.voice || ''; $('sPcVoice').checked = cfg.pcVoice !== false; $('sCalls').checked = cfg.calls !== false; renderCalls(); renderPhoneCtl(); renderRights();
  const u = usage();
  $('usage').textContent = 'Diesen Monat unterwegs: Claude $' + u.usd.toFixed(3) + (u.gemini ? ' · Gemini ' + u.gemini + ' Anfragen' : '')
    + ' (' + u.calls + ' Anfragen gesamt). Kosten im Heimnetz zählt Nova am PC.';
  $('ver').textContent = `Nova Handy-App ${APP_VERSION}` + (NATIVE ? ` · Android-App ${APP_BUILD}` : '') + (SERVED_BY_PC ? ' · direkt vom PC geladen' : '');
  renderPc(); renderNotes();
  $('settings').style.display = 'block';
};
$('sClose').onclick = () => { $('settings').style.display = 'none'; };
$('sSave').onclick = () => {
  cfg.key = $('sKey').value.trim(); cfg.gemKey = $('sGemKey').value.trim(); cfg.brain = $('sBrain').value; gemModels = null; cfg.name = $('sName').value.trim() || 'Nova'; cfg.anrede = $('sAnrede').value; cfg.city = $('sCity').value.trim();
  cfg.limit = $('sLimit').value.trim(); cfg.convo = $('sConvo').checked; cfg.usePc = $('sUsePc').checked;
  cfg.personality = $('sPers').value.trim(); cfg.voice = $('sVoice').value; cfg.pcVoice = $('sPcVoice').checked;
  cfg.calls = $('sCalls').checked;
  saveCfg(); applyName(); showMode(); setupCalls(false, true); $('settings').style.display = 'none'; addMsg('tool', 'Einstellungen gespeichert');
};
$('sReset').onclick = () => {
  conv = []; $('log').innerHTML = '';
  if (pcOnline) pcFetch('/phone/reset', { method: 'POST' }).catch(() => {});
  $('settings').style.display = 'none'; addMsg('tool', 'Neues Gespräch');
};

$('sVoiceTest').onclick = () => {
  const keep = cfg.voice; cfg.voice = $('sVoice').value; stopSpeech();
  sayText('Guten Abend, Sir. So klinge ich mit dieser Stimme.');
  setTimeout(() => { cfg.voice = keep; }, 300);
};

/* ================= Anrufe von Nova (nur Android-App) =================
 * Ein Hintergrunddienst wartet auf Anrufe von Nova am PC (verschlüsselte Fernverbindung) und lässt das Handy
 * klingeln. Nimmt man ab, startet hier ein freihändiges Gespräch; nimmt niemand ab, ruft der PC per Telefon an. */
const NovaCall = plugin('NovaCall');
let inCall = null, callSilence = 0, callTimer = null;
async function setupCalls(askPermissions, explicit = false) {
  if (!NATIVE || !NovaCall) return;
  if (!hasRelay() && !explicit) return;        // ohne Kopplung nichts verändern (nur ausdrücklich abschalten)
  try {
    const on = hasRelay() && cfg.calls !== false;
    const st = await NovaCall.configure({ server: hasRelay() ? pc.s : '', rid: hasRelay() ? pc.r : '', key: hasRelay() ? pc.k : '', enabled: on, ring: 45 });
    if (on && askPermissions && !st.notifications) await NovaCall.requestNotifications();
  } catch (e) { console.warn('Anrufe', e); }
}
async function renderPhoneCtl() {
  const box = $('phoneCtlStatus'), btns = $('phoneCtlButtons'); if (!box) return;
  btns.innerHTML = '';
  if (!canPhone()) { box.textContent = 'Nur in der installierten Nova-App (APK).'; return; }
  let st = {}; try { st = await NovaPhone.status(); } catch {}
  const mk = (label, fn) => { const b = document.createElement('button'); b.className = 'btn sec'; b.textContent = label; b.onclick = async () => { try { await fn(); } catch (e) { addMsg('err', e.message); } setTimeout(renderPhoneCtl, 900); }; btns.append(b); };
  const parts = [st.access ? '✓ Bedienhilfe: Nova kann jede App bedienen' : '○ Bedienhilfe aus (Nova kann Apps öffnen, aber nicht darin tippen)', st.assistant ? '✓ Nova ist Ihr Standard-Assistent (Taste lang drücken)' : '○ Nova ist noch nicht Standard-Assistent',
                 st.contacts ? '✓ Kontakte' : '○ Kontakte (für „Ruf Mama an“)', st.phone ? '✓ direkt anrufen' : '○ direkt anrufen', st.dnd ? '✓ Lautlos' : '○ ganz lautlos (sonst Vibration)'];
  box.textContent = parts.join(' · ');
  if (!st.access) {
    mk('Bedienhilfe „Nova“ einschalten', () => NovaPhone.openAccessSettings());
    mk('Falls ausgegraut: Eingeschränkte Einstellungen zulassen', () => NovaPhone.openAppInfo());
    const n = document.createElement('p'); n.className = 'note';
    n.textContent = 'So geht’s: „Bedienhilfe einschalten“ → „Installierte Apps“ / „Heruntergeladene Apps“ → Nova → einschalten. '
      + 'Ist der Schalter ausgegraut (Android 13+): „Eingeschränkte Einstellungen zulassen“ antippen → oben rechts ⋮ → '
      + '„Eingeschränkte Einstellungen zulassen“, dann nochmal.';
    btns.append(n);
  }
  if (!st.assistant) mk('Nova als Standard-Assistent wählen', () => NovaPhone.openAssistantSettings());
  if (!st.contacts || !st.phone) mk('Kontakte & Anrufen erlauben', () => NovaPhone.requestPermissions());
  if (!st.dnd) mk('Lautlos-Zugriff erlauben', () => NovaPhone.openDndSettings());
}
/* Checkliste aller Rechte (ganz unten in den Einstellungen) */
async function renderRights() {
  const box = $('rightsList'); if (!box) return;
  box.innerHTML = '';
  if (!canPhone() || !NovaPhone.rights) { box.textContent = 'Nur in der installierten Nova-App (APK).'; return; }
  let r = {}; try { r = await NovaPhone.rights(); } catch {}
  const list = r.list || [];
  const okN = list.filter(x => x.ok).length;
  const head = document.createElement('p'); head.className = 'note';
  head.textContent = okN === list.length ? `✓ Alles erlaubt (${okN}/${list.length}) – Nova kann alles, was Android zulässt.`
    : `${okN} von ${list.length} erlaubt – tippen Sie auf „Einschalten“ bei den roten Punkten.`;
  box.append(head);
  for (const it of list) {
    const row = document.createElement('div'); row.className = 'right-row';
    const t = document.createElement('div'); t.className = 'right-t';
    t.innerHTML = `<b style="color:${it.ok ? '#6ee7a1' : '#ff8a8a'}">${it.ok ? '✓' : '✗'}</b> `;
    t.append(document.createTextNode(it.label));
    const h = document.createElement('div'); h.className = 'right-h'; h.textContent = it.hint; t.append(h);
    row.append(t);
    if (!it.ok) {
      if (it.id === 'adb') {
        const n = document.createElement('div'); n.className = 'right-h';
        n.textContent = 'Am PC: Nova ⚙ → „Handy per ADB“ → koppeln → „Rechte aufs Handy übertragen“.';
        t.append(n);
      } else {
        const b = document.createElement('button'); b.className = 'btn sec right-b'; b.textContent = 'Einschalten';
        b.onclick = async () => { try { await NovaPhone.openRight({ id: it.id }); } catch (e) { addMsg('err', e.message); } setTimeout(renderRights, 1200); };
        row.append(b);
      }
    }
    box.append(row);
    if (it.id === 'access' && !it.ok) {
      const n = document.createElement('p'); n.className = 'note';
      n.textContent = 'Bedienhilfe ausgegraut (Android 13+)? Erst App-Info öffnen → oben rechts ⋮ → „Eingeschränkte Einstellungen zulassen“. '
        + 'Mit ADB-Rechten vom PC geht das automatisch.';
      const b = document.createElement('button'); b.className = 'btn sec'; b.textContent = 'App-Info öffnen';
      b.onclick = () => NovaPhone.openRight({ id: 'restricted' });
      n.append(document.createElement('br'), b);
      box.append(n);
    }
  }
  const adbOk = list.find(x => x.id === 'adb' && x.ok);
  if (adbOk) {
    const l = document.createElement('label'); l.className = 'check';
    l.innerHTML = '<input type="checkbox"> Nach dem Neustart WLAN-Debugging einschalten (damit der PC das Handy per ADB erreicht)';
    const cb = l.querySelector('input'); cb.checked = r.adbBoot !== false;
    cb.onchange = () => NovaPhone.setAdbBoot({ on: cb.checked });
    box.append(l);
  }
}
async function renderCalls() {
  const box = $('callStatus'), btns = $('callButtons'); if (!box) return;
  btns.innerHTML = '';
  if (!NATIVE || !NovaCall) { box.textContent = 'Anrufe gibt es nur in der installierten Nova-App (APK).'; return; }
  if (!hasRelay()) { box.textContent = 'Dafür die App mit dem PC koppeln (am PC Haken „PC-Steuerung auch aus anderen Netzen“).'; return; }
  let st = {};
  try { st = await NovaCall.status(); } catch {}
  const mk = (label, fn) => { const b = document.createElement('button'); b.className = 'btn sec'; b.textContent = label; b.onclick = async () => { await fn(); setTimeout(renderCalls, 800); }; btns.append(b); };
  const todo = [];
  if (!st.notifications) { todo.push('Benachrichtigungen sind aus'); mk('Benachrichtigungen erlauben', () => NovaCall.requestNotifications()); }
  if (!st.fullScreen) { todo.push('Vollbild-Anruf auf dem Sperrbildschirm ist aus'); mk('Vollbild-Anrufe erlauben', () => NovaCall.openFullScreenSettings()); }
  if (!st.battery) { todo.push('Android kann Nova im Hintergrund schlafen legen'); mk('Akku-Optimierung für Nova ausschalten', () => NovaCall.openBatterySettings()); }
  mk('🔔 Klingeln hier testen (ohne PC)', async () => { $('settings').style.display = 'none'; await NovaCall.testRing({ name: cfg.name || 'Nova' }); });
  mk('📞 Testanruf vom PC in 10 Sek.', async () => {
    await relaySend({ t: 'call_test', delay: 10, mode: 'auto' });
    addMsg('tool', 'Testanruf angefordert – in etwa 10 Sekunden klingelt es (Bildschirm ruhig sperren). Nimmt niemand ab, kommt der Telefonanruf.');
    $('settings').style.display = 'none';
  });
  box.textContent = !st.enabled ? 'Anrufe sind aus.' : todo.length ? '⚠ ' + todo.join(' · ') + ' – bitte unten einschalten, damit Anrufe sicher ankommen.' : '✓ Nova kann Sie anrufen – auch bei geschlossener App und gesperrtem Bildschirm.';
}
function callScreen(mode, call) {
  let d = $('callScreen');
  if (!d) {
    d = document.createElement('div'); d.id = 'callScreen';
    d.innerHTML = '<div class="cs-name"></div><div class="cs-sub"></div><div class="cs-btns"></div>';
    document.body.append(d);
  }
  d.style.display = mode ? 'flex' : 'none';
  if (!mode) return;
  d.querySelector('.cs-name').textContent = (call && call.name) || cfg.name || 'Nova';
  const sub = d.querySelector('.cs-sub'), btns = d.querySelector('.cs-btns'); btns.innerHTML = '';
  const mk = (cls, label, fn) => { const b = document.createElement('button'); b.className = 'cs-btn ' + cls; b.innerHTML = label; b.onclick = fn; btns.append(b); };
  if (mode === 'ringing') {
    sub.textContent = 'ruft an …' + (call && call.reason ? ' · ' + call.reason : '');
    mk('no', '✕<span>Ablehnen</span>', async () => { callScreen(null); try { await NovaCall.decline(); } catch {} });
    mk('yes', '✆<span>Annehmen</span>', async () => { let c = call; try { const r = await NovaCall.answer(); if (r && r.call) c = r.call; } catch {} startCall(c); });
  } else {
    const t0 = Date.now();
    const upd = () => { const s = Math.floor((Date.now() - t0) / 1000); sub.textContent = 'Im Gespräch · ' + Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
    upd(); clearInterval(callTimer); callTimer = setInterval(upd, 1000);
    mk('no', '✕<span>Auflegen</span>', () => endCall(''));
  }
}
function startCall(call) {
  if (!call || inCall) return;
  inCall = call; callSilence = 0;
  callScreen('active', call);
  (async () => {                                     // dem PC melden: angenommen (bis zu 3 Versuche)
    for (let i = 0; i < 3; i++) { try { await relaySend({ t: 'call_answer', rid: call.id, answered: true }); return; } catch { await new Promise(r => setTimeout(r, 1500 * (i + 1))); } }
  })();
  stopSpeech();
  const text = call.text || 'Sie wollten, dass ich anrufe.';
  addMsg('bot', '📞 ' + text);
  conv.push({ role: 'user', content: '[Nova ruft den Nutzer an]' }, { role: 'assistant', content: text }); conv = conv.slice(-16);
  // Nachricht vorlesen (mit der PC-Stimme, wenn möglich), danach freihändig weiter zuhören
  const sp = new Splitter(), vo = new VoiceOut();
  for (const p of sp.feed(text + ' ').concat(sp.flush())) vo.say(p);
  vo.say('Was kann ich sonst für Sie tun, Sir?');
  vo.end();
  setTimeout(() => whenSpoken().then(() => { if (inCall && !listening) listen(true); }), 300);
}
function noSpeech() {
  if (!inCall) return;
  if (++callSilence >= 2) { endCall('Dann lege ich auf, Sir. Bis später.'); return; }
  setTimeout(() => { if (inCall && !listening && !speaking) listen(true); }, 400);
}
function endCall(goodbye) {
  if (!inCall) return;
  inCall = null; clearInterval(callTimer);
  stopListening(); stopSpeech();
  if (goodbye) { sayText(goodbye); whenSpoken().then(() => callScreen(null)); } else callScreen(null);
  setState('idle');
}
// Klingelt es gerade / wurde über die Benachrichtigung angenommen?
async function pollCall() {
  if (!NATIVE || !NovaCall || inCall || document.hidden || ASSIST) return;     // Anrufe zeigt die normale App
  try {
    const r = await NovaCall.takeCall();
    if (r && r.state === 'answered') startCall(r.call);
    else if (r && r.state === 'ringing') { if (!$('callScreen') || $('callScreen').style.display === 'none') callScreen('ringing', r.call); }
    else if ($('callScreen') && $('callScreen').style.display !== 'none' && !inCall) callScreen(null);   // aufgehört zu klingeln
  } catch {}
}
if (NATIVE) { setInterval(pollCall, 1500); document.addEventListener('visibilitychange', pollCall); }
// Als Standard-Assistent gestartet (Taste lang drücken / Headset-Taste) -> sofort zuhören
async function checkAssist() {
  if (!canPhone() || document.hidden || inCall) return;
  try {
    const r = await NovaPhone.takeAssist();
    if (r && r.assist) {
      if (ASSIST && Date.now() - assistLast > 180000) { conv = []; $('log').innerHTML = ''; }   // nach 3 Min. frisch anfangen
      assistLast = Date.now();
      if (!listening) { stopSpeech(); setTimeout(() => listen(false), 250); }
    }
  } catch {}
}
function enterAssist() {
  ASSIST = true; assistLast = Date.now();
  document.documentElement.classList.add('assist');
  const shade = document.createElement('div'); shade.id = 'shade'; document.body.prepend(shade);
  resize();
  // Tippen auf den freien (durchsichtigen) Bereich oben schließt das Overlay
  document.addEventListener('pointerdown', e => {
    if (!ASSIST || e.clientY > innerHeight * 0.36 || e.target.closest('#bar, #log, #confirm, #callScreen, #settings')) return;
    closeAssist();
  });
  setTimeout(() => NovaPhone.assistReady().catch(() => {}), 60);
}
function closeAssist() {
  stopListening(); stopSpeech(); setState('idle');
  NovaPhone.closeAssist().catch(() => {});
}
if (NATIVE) { document.addEventListener('visibilitychange', checkAssist); setInterval(checkAssist, 1000); }

/* ================= Start ================= */
applyName(); showMode();
if (!NATIVE && (!SR || !window.isSecureContext)) hint(SERVED_BY_PC ? 'Direkt vom PC geladen: zum Sprechen das Mikrofon der Tastatur nutzen.' : '');
(async () => {
  if (await assistP) enterAssist();
  await checkPc();
  if (pc && (justPaired || pcOnline)) await syncFromPc(justPaired);
  else if (pc && hasRelay() && !cfg.key && !cfg.gemKey) relaySync().catch(() => {});
  if (!ASSIST) { setupCalls(false); pollCall(); scheduleLocalReminders(); }
  syncNow().catch(() => {});
  if (!pc && !cfg.key && !cfg.gemKey) {
    const m = addMsg('tool', NATIVE ? 'Willkommen! Zum Koppeln am PC in Nova ⚙ → „Handy-App“ öffnen und hier tippen, um den QR-Code zu scannen.'
      : 'Willkommen! Koppeln Sie die App einmal zu Hause: am PC in Nova ⚙ → „Handy-App“ → QR-Code scannen.');
    if (NATIVE) { m.style.cursor = 'pointer'; m.style.opacity = '1'; m.onclick = scanPairing; }
  }
})();
setInterval(() => { if (!document.hidden && !pcBusy) checkPc(); }, 20000);
setInterval(() => { if (!document.hidden && !pcBusy) syncNow().catch(() => {}); }, 120000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) setTimeout(() => syncNow().catch(() => {}), 1500); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) checkPc(); else stopListening(); });
document.addEventListener('visibilitychange', () => {        // aus den Android-Einstellungen zurück: Checkliste auffrischen
  if (!document.hidden && $('settings') && $('settings').style.display === 'block') { renderRights(); renderPhoneCtl(); renderCalls(); }
});
if (!NATIVE && 'serviceWorker' in navigator && window.isSecureContext && !SERVED_BY_PC) navigator.serviceWorker.register('sw.js').catch(() => {});

/* ================= QR-Code scannen / Link einfügen ================= */
async function afterPairing() {
  addMsg('tool', '🔗 Kopplungsdaten übernommen – verbinde …');
  await checkPc(); await syncFromPc(true); showMode(); setupCalls(true, true); syncNow().catch(() => {});
  if ($('settings').style.display === 'block') renderPc();
}
async function scanPairing() {
  if (!Scanner) return pastePairing();
  try {
    const { available } = await Scanner.isGoogleBarcodeScannerModuleAvailable();
    if (!available) {
      addMsg('tool', 'Lade den QR-Scanner von Google (einmalig) …');
      await Scanner.installGoogleBarcodeScannerModule();
      for (let i = 0; i < 40 && !(await Scanner.isGoogleBarcodeScannerModuleAvailable()).available; i++) await new Promise(r => setTimeout(r, 1000));
    }
    const { barcodes } = await Scanner.scan({ formats: ['QR_CODE'] });
    const raw = barcodes && barcodes[0] && barcodes[0].rawValue;
    if (!raw) return;
    if (readPairing(raw)) await afterPairing(); else addMsg('err', 'Das ist kein Nova-Kopplungscode.');
  } catch (e) {
    const m = String((e && e.message) || e);
    if (!/cancel/i.test(m)) { addMsg('err', 'QR-Scanner: ' + m + ' – Sie können den Kopplungslink auch einfügen.'); }
  }
}
async function pastePairing() {
  let t = '';
  try { t = await navigator.clipboard.readText(); } catch {}
  if (!/pair=/.test(t)) t = prompt('Kopplungslink einfügen (am PC unter ⚙ → Handy-App: Rechtsklick auf den QR-Code bzw. „Link kopieren“):', '') || '';
  if (!t) return;
  if (readPairing(t)) await afterPairing(); else addMsg('err', 'Das ist kein Nova-Kopplungslink.');
}

/* ================= App-Update (nur APK) ================= */
const newer = (a, b) => { const x = (a.match(/\d+/g) || []).map(Number), y = (b.match(/\d+/g) || []).map(Number);
  for (let i = 0; i < 3; i++) { if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); } return false; };
async function checkAppUpdate() {
  if (!NATIVE || ASSIST) return;
  try {
    const v = await (await fetch('version.json')).json();
    APP_BUILD = v.version || '';
    if (!v.repo || !/^v\d/.test(APP_BUILD)) return;
    const j = await (await fetch(`https://api.github.com/repos/${v.repo}/releases/latest`)).json();
    const apk = (j.assets || []).find(a => /\.apk$/i.test(a.name));
    if (!apk || !j.tag_name || !newer(j.tag_name, APP_BUILD)) return;
    showUpdateBanner(j.tag_name, apk.browser_download_url);
  } catch {}
}
// Update-Hinweis mit Knopf; lädt die APK in der App herunter und öffnet den Android-Installationsdialog
const Updater = plugin('NovaUpdater');
let pendingUpdate = null;
function showUpdateBanner(tag, url) {
  if ($('updBanner')) return;
  const d = document.createElement('div'); d.id = 'updBanner'; d.className = 'msg tool';
  d.style.cssText = 'opacity:1;color:#9dffd0;border:1px solid #3dffa855;border-radius:12px;padding:8px 12px;text-align:center';
  const t = document.createElement('div'); t.textContent = `Neue App-Version ${tag} ist da.`;
  const b = document.createElement('button'); b.className = 'btn'; b.style.margin = '8px 0 2px'; b.textContent = '⬆ Jetzt aktualisieren';
  b.onclick = () => installUpdate(tag, url, t, b);
  d.append(t, b); $('log').append(d); $('log').scrollTop = 1e9;
}
async function installUpdate(tag, url, label, btn) {
  if (!Updater) { location.href = url; return; }                  // ältere App: Download über den Browser
  let allowed = true;
  try { allowed = (await Updater.canInstall()).allowed; }
  catch { location.href = url; return; }                          // Baustein fehlt -> Browser
  if (!allowed) {
    pendingUpdate = { tag, url, label, btn };
    label.textContent = 'Einmalig nötig: Bei „Nova“ die Option „Aus dieser Quelle zulassen“ einschalten und dann zurückkommen – das Update startet danach von selbst.';
    try { await Updater.openInstallSettings(); } catch (e) { label.textContent = e.message; }
    return;
  }
  pendingUpdate = null;
  btn.disabled = true; btn.textContent = 'Lade … 0 %';
  let h = null;
  try { h = await Updater.addListener('progress', e => { btn.textContent = `Lade … ${e.percent} %`; }); } catch {}
  try {
    const r = await Updater.downloadAndInstall({ url });
    if (r && r.needsPermission) { btn.disabled = false; btn.textContent = '⬆ Jetzt aktualisieren'; return installUpdate(tag, url, label, btn); }
    label.textContent = `Version ${tag} ist heruntergeladen – bitte im Android-Fenster „Installieren“ tippen.`;
    btn.textContent = '↻ Installation erneut öffnen'; btn.disabled = false;
  } catch (e) {
    label.textContent = (e && e.message) || 'Download fehlgeschlagen.'; btn.textContent = '↻ Nochmal versuchen'; btn.disabled = false;
  } finally { try { h && h.remove && h.remove(); } catch {} }
}
// Zurück aus den Android-Einstellungen: Update automatisch fortsetzen
document.addEventListener('visibilitychange', async () => {
  if (document.hidden || !pendingUpdate || !Updater) return;
  try { if ((await Updater.canInstall()).allowed) { const p = pendingUpdate; installUpdate(p.tag, p.url, p.label, p.btn); } } catch {}
});
checkAppUpdate();

/* ================= Update-Übersicht: Release-Texte von GitHub ================= */
function newsItem(rel) {
  const lines = String(rel.body || '').replace(/\r/g, '').split('\n')
    .filter(l => !/^\s*(Co-Authored-By|Claude-Session|Signed-off-by|🤖|https:\/\/claude\.ai\/)/i.test(l));
  const first = lines.findIndex(l => l.trim());
  const title = (first >= 0 ? lines[first].trim() : rel.name || rel.tag_name || '').replace(/\s*\(#\d+\)\s*$/, '');
  const points = [], text = [];
  for (const l of lines.slice(first + 1)) {
    const m = /^\s*[-*•]\s+(.*)/.exec(l);
    if (m) points.push(m[1].trim());
    else if (l.trim() && l.startsWith(' ') && points.length) points[points.length - 1] += ' ' + l.trim();
    else if (/:\s*$/.test(l.trim()) && l.trim().length < 40) points.push('§' + l.trim().replace(/:\s*$/, ''));
    else if (l.trim()) text.push(l.trim());
  }
  return { tag: rel.tag_name || '', date: rel.published_at || '', title, points: points.slice(0, 20), text: text.join(' ').slice(0, 600),
           internal: /^(CI|Build|Intern)\b/i.test(title) };
}
async function showNews() {
  const box = $('newsList'), esc = t => String(t).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
  box.textContent = 'Lade …';
  try {
    let repo = 'businessheavenlybloodwolf-netizen/Nova';
    try { const v = await (await fetch('version.json')).json(); if (v.repo) repo = v.repo; } catch {}
    const rels = await (await fetch(`https://api.github.com/repos/${repo}/releases?per_page=30`)).json();
    if (!Array.isArray(rels)) throw new Error('keine Liste');
    const date = iso => { const d = new Date(iso); return isNaN(d) ? '' : d.toLocaleString('de-DE', { timeZone: 'Europe/Berlin', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }) + ' Uhr'; };
    box.innerHTML = rels.filter(r => !r.draft).map(newsItem).filter(it => !it.internal).map(it =>
      `<div class="nv"><div class="nvt">${esc(it.title)}</div><div class="nvm">${esc(it.tag)} · ${date(it.date)}` +
      (APP_BUILD && it.tag === APP_BUILD ? '<span class="nvb">installiert</span>' : '') +
      (APP_BUILD && /^v\d/.test(APP_BUILD) && newer(it.tag, APP_BUILD) ? '<span class="nvb new">neu</span>' : '') + '</div>' +
      (it.text ? `<p>${esc(it.text)}</p>` : '') +
      (it.points.length ? '<ul>' + it.points.map(p => p[0] === '§' ? `<li class="sub">${esc(p.slice(1).toUpperCase())}</li>` : `<li>${esc(p)}</li>`).join('') + '</ul>' : '') +
      '</div>').join('') || 'Keine Updates gefunden.';
  } catch { box.textContent = 'Update-Infos gerade nicht abrufbar (keine Internetverbindung?).'; }
}
$('newsBtn').onclick = showNews;

/* ================= Uhr-App über das Handy aktualisieren (per Bluetooth) ================= */
let watchLatest = null;            // {tag, url} der neuesten NovaWatch.apk
async function latestWatchApk() {
  if (watchLatest) return watchLatest;
  let repo = 'businessheavenlybloodwolf-netizen/Nova';
  try { const v = await (await fetch('version.json')).json(); if (v.repo) repo = v.repo; } catch {}
  const j = await (await fetch(`https://api.github.com/repos/${repo}/releases/latest`)).json();
  const a = (j.assets || []).find(x => x.name === 'NovaWatch.apk');
  if (!a) throw new Error('Im neuesten Release ist keine Uhr-App.');
  return (watchLatest = { tag: j.tag_name, url: a.browser_download_url });
}
const NovaAdb = plugin('NovaAdb');
async function refreshWatch() {
  if (!NovaWear || !NovaWear.watchInfo) return;
  if (NovaAdb) $('watchBox').style.display = '';           // Erstinstallation geht auch ohne Bluetooth-Kopplung
  let w; try { w = await NovaWear.watchInfo(); } catch { return; }
  $('watchBox').style.display = w.count || NovaAdb ? '' : 'none';
  $('watchUpd').style.display = w.count ? '' : 'none';
  if (!w.count) { $('watchInfo').textContent = 'Keine Uhr per Bluetooth verbunden.'; return; }
  if (!w.version && NovaAdb) $('watchFirst').open = true;   // noch keine (bzw. zu alte) Nova-App auf der Uhr
  let latest = null; try { latest = await latestWatchApk(); } catch {}
  const v = w.version || '';
  $('watchInfo').textContent = `${w.name || 'Uhr'} verbunden · Uhr-App: ` + (v ? 'v' + v.replace(/^v/, '') : 'alte Version (einmal per PC aktualisieren)') +
    (latest ? ` · neueste: ${latest.tag}` : '');
  const old = !v || (latest && newer(latest.tag, v));
  $('watchUpd').textContent = old ? 'Uhr-App aktualisieren' : 'Uhr-App neu aufspielen';
  $('watchUpd').disabled = !v;                       // alte Uhr-Apps können noch nichts empfangen
  return { w, latest, old: old && !!v };
}
$('watchUpd').onclick = async () => {
  const b = $('watchUpd'); b.disabled = true; $('watchState').textContent = 'Starte …';
  try {
    const l = await latestWatchApk();
    await NovaWear.updateWatch({ url: l.url });
  } catch (e) { $('watchState').textContent = (e && e.message) || 'Uhr-Update fehlgeschlagen.'; b.disabled = false; }
};
if (NovaAdb) {
  try { const w = JSON.parse(localStorage.getItem('watchAdb') || '{}'); $('wPair').value = w.pair || ''; $('wConn').value = w.conn || ''; } catch {}
  NovaAdb.addListener('watchInstall', e => { $('wState').textContent = e.text || ''; });
  $('wInstall').onclick = async () => {
    const pair = $('wPair').value.trim(), code = $('wCode').value.trim(), conn = $('wConn').value.trim();
    if (pair && !/^[\w.-]+:\d+$/.test(pair)) { $('wState').textContent = 'Koppeln: bitte als IP:Port eingeben.'; return; }
    if (conn && !/^[\w.-]+:\d+$/.test(conn)) { $('wState').textContent = 'Verbinden: bitte als IP:Port eingeben.'; return; }
    if (pair && !/^\d{6}$/.test(code)) { $('wState').textContent = 'Der Kopplungscode hat 6 Ziffern.'; return; }
    localStorage.setItem('watchAdb', JSON.stringify({ pair, conn }));
    $('wInstall').disabled = true; $('wState').textContent = 'Starte …';
    try {
      const l = await latestWatchApk();
      await NovaAdb.installWatch({ pair, code, connect: conn, url: l.url });
      $('wCode').value = ''; addMsg('tool', '⌚ Nova ist jetzt auf der Uhr.'); refreshWatch();
    } catch (e) { $('wState').textContent = (e && e.message) || 'Hat nicht geklappt.'; }
    $('wInstall').disabled = false;
  };
}
if (NovaWear && NovaWear.addListener) {
  NovaWear.addListener('watchUpdate', e => {
    $('watchState').textContent = e.text || '';
    if (['done', 'error', 'blocked'].includes(e.state)) { $('watchUpd').disabled = false; if (e.state === 'done') refreshWatch(); }
    if (e.state && !['download', 'sending'].includes(e.state)) addMsg('tool', '⌚ ' + e.text);
  });
  // Beim Start: gibt es eine neuere Uhr-App? Dann einmal je Version Bescheid geben
  setTimeout(async () => {
    const r = await refreshWatch().catch(() => null);
    if (!r || !r.old || !r.latest) return;
    if (localStorage.getItem('watchHint') === r.latest.tag) return;
    localStorage.setItem('watchHint', r.latest.tag);
    addMsg('tool', `⌚ Für die Uhr gibt es ${r.latest.tag} – Einstellungen → Nova-Uhr → „Uhr-App aktualisieren“.`);
  }, 6000);
}
$('topNews').onclick = () => {                        // Knopf oben: Einstellungen öffnen, direkt zur Update-Übersicht
  $('setBtn').click(); showNews(); setTimeout(() => $('newsBtn').scrollIntoView({ block: 'start' }), 50);
};

/* ================= Nova-Uhr (Wear OS) ================= */
// Die Uhr schickt Fragen ans Handy; beantwortet wird mit dem normalen Gehirn (PC, Claude, Gemini).
// Läuft die App nicht, fragt die Uhr Claude selbst – dafür bekommt sie hier Key, Name, Persönlichkeit und Gedächtnis.
function wearSyncSoon() { if (!NovaWear) return; clearTimeout(wearTimer); wearTimer = setTimeout(wearSync, 1500); }
function wearSync() {
  if (!NovaWear) return;
  const c = { key: cfg.key || '', name: cfg.name || 'Nova', anrede: anrede(), city: cfg.city || '', fast: cfg.fast || '', strong: cfg.strong || '',
    personality: personalityText(), memory: syncPromptText(), ts: Date.now() };
  NovaWear.syncConfig({ json: JSON.stringify(c) }).catch(() => {});
}
async function answerWatch(e) {
  const cap = [];
  wearCap = cap;
  let error = false;
  try { await submit(String(e.text || ''), false, '⌚ '); }
  catch (err) { error = true; cap.push({ isConnected: true, textContent: friendly(err) || 'Fehler auf dem Handy.' }); }
  finally { wearCap = null; }
  const live = cap.filter(d => d.isConnected);
  const text = live.map(d => (d.firstChild && d.firstChild.nodeType === 3 ? d.firstChild.textContent : d.textContent) || '').join('\n').trim();
  error = error || (!!live.length && live.every(d => d.classList && d.classList.contains('err')));
  NovaWear.reply({ node: e.node, id: e.id, text: addr(text || 'Dazu habe ich gerade keine Antwort, Sir.'), error }).catch(() => {});
}
if (NovaWear) {
  NovaWear.addListener('ask', e => {
    NovaWear.ack({ node: e.node, id: e.id }).catch(() => {});
    wearQ = wearQ.then(() => answerWatch(e)).catch(() => {});
  });
  setTimeout(wearSync, 3000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) wearSyncSoon(); });
}
