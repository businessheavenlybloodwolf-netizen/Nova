/* Nova Tablet – ES5 (kein let/const, keine Pfeilfunktionen, kein fetch), läuft auch auf Android 4.x. */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };

  // ---------- Kopplung ----------
  function b64urlJson(s) {
    s = s.replace(/-/g, '+').replace(/_/g, '/');
    while (s.length % 4) s += '=';
    try { return JSON.parse(decodeURIComponent(escape(atob(s)))); } catch (e) { return null; }
  }
  var token = '';
  try { token = localStorage.getItem('nova_tablet_token') || ''; } catch (e) {}
  var h = location.hash || '';
  var mp = h.match(/pair=([^&]+)/), mt = h.match(/[#&]t=([^&]+)/);
  if (mp) { var p = b64urlJson(mp[1]); if (p && p.t) token = p.t; }
  if (mt) token = decodeURIComponent(mt[1]);
  if (mp || mt) {
    try { localStorage.setItem('nova_tablet_token', token); } catch (e) {}
    try { history.replaceState(null, '', location.pathname); } catch (e) { location.hash = ''; }
  }
  // Ohne PC (die App lädt dann ihre eigene Kopie der Seite): nur der Fahrplan mit der Demo-Fahrt
  var OFFLINE = /[#&]demo\b/.test(h) || location.protocol === 'file:';
  if (!token && !OFFLINE) { $('unpaired').style.display = 'block'; return; }

  function req(method, path, body, timeout, cb) {
    if (OFFLINE) { setTimeout(function () { cb && cb('offline', null); }, 0); return; }
    var x = new XMLHttpRequest();
    x.open(method, path, true);
    x.timeout = timeout || 8000;
    x.setRequestHeader('x-nova-token', token);
    if (body) x.setRequestHeader('content-type', 'application/json');
    x.onreadystatechange = function () {
      if (x.readyState !== 4) return;
      var j = null;
      try { j = JSON.parse(x.responseText); } catch (e) {}
      if (x.status === 401) { setStatus('nicht gekoppelt'); }
      cb && cb(x.status >= 200 && x.status < 300 ? null : (x.status || 'offline'), j);
    };
    x.ontimeout = function () { cb && cb('timeout', null); cb = null; };
    x.send(body ? JSON.stringify(body) : null);
  }
  function setStatus(t) { $('status').textContent = t || ''; }

  // ---------- Ansichten ----------
  var view = 'nova', manualUntil = 0;
  var VIEWS = { nova: 'tabNova', plan: 'tabPlan', zug: 'tabZug', truck: 'tabTruck', navi: 'tabNavi' };
  function show(v, manual) {
    if (v !== view && $('tdet')) closeDet();     // Detailfenster gehört zum alten Tab (auch beim automatischen Wechsel)
    view = v;
    for (var k in VIEWS) {
      $(k).className = 'view' + (k === v ? ' on' : '');
      $(VIEWS[k]).className = k === v ? 'on' : '';
    }
    $('fab').style.display = v === 'nova' || v === 'plan' || !SR ? 'none' : '';
    if (v === 'navi') drawMap();
    if (manual) manualUntil = Date.now() + 60000;   // von Hand gewählt: 1 Minute nicht automatisch umschalten
  }
  $('tabNova').onclick = function () { show('nova', true); };
  $('tabPlan').onclick = function () { show('plan', true); };
  $('tabZug').onclick = function () { show('zug', true); };
  $('tabTruck').onclick = function () { show('truck', true); };
  $('tabNavi').onclick = function () { show('navi', true); };
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;

  // ---------- Nova: Gespräch ----------
  var log = $('log'), orb = $('orb');
  function addMsg(cls, text) {
    var d = document.createElement('div');
    d.className = 'm ' + cls;
    d.textContent = text;
    log.appendChild(d);
    while (log.children.length > 40) log.removeChild(log.firstChild);
    log.scrollTop = log.scrollHeight;
  }
  function setOrb(state, text) {
    orb.className = state || '';
    $('orbText').textContent = text || { listening: 'Ich höre …', thinking: 'Denke nach …', speaking: '' }[state] || 'Bereit';
  }

  // Sprachausgabe: MP3-Teile vom PC nacheinander abspielen
  var audioQ = [], playing = null;
  function playNext() {
    if (playing || !audioQ.length) { if (!playing && busy === false) setOrb(''); return; }
    var it = audioQ.shift();
    setOrb('speaking');
    if (it.mp3) {
      playing = new Audio('data:audio/mpeg;base64,' + it.mp3);
      playing.onended = playing.onerror = function () { playing = null; playNext(); };
      try { playing.play(); } catch (e) { playing = null; playNext(); }
    } else if (window.speechSynthesis && window.SpeechSynthesisUtterance) {
      var u = new SpeechSynthesisUtterance(it.text); u.lang = 'de-DE';
      playing = u; u.onend = u.onerror = function () { playing = null; playNext(); };
      speechSynthesis.speak(u);
    } else { playNext(); }
  }
  function stopAudio() {
    audioQ = [];
    if (playing && playing.pause) playing.pause();
    if (window.speechSynthesis) try { speechSynthesis.cancel(); } catch (e) {}
    playing = null;
  }

  // Ereignisse vom PC: läuft dauernd (Antworten von Nova und Ansagen des Beifahrers)
  var busy = false, after = 0, coachTimer = null;
  function coachBanner(text) {
    var c = $('coach');
    c.textContent = text; c.style.display = 'block';
    clearTimeout(coachTimer);
    coachTimer = setTimeout(function () { c.style.display = 'none'; }, 7000);
  }
  var listenFails = 0;
  function listen() {
    req('GET', '/phone/tablet/events?after=' + after + '&wait=20', null, 28000, function (err, j) {
      if (err || !j) {
        // In der App: nach mehreren Fehlschlägen neu verbinden (z. B. vom WLAN zurück aufs USB-Kabel)
        if (++listenFails >= 3 && !OFFLINE && window.NovaApp && window.NovaApp.reconnect) { window.NovaApp.reconnect(); return; }
        setTimeout(listen, 2000); return;
      }
      listenFails = 0;
      if (j.last < after) after = j.last;              // Nova am PC wurde neu gestartet
      for (var i = 0; i < j.events.length; i++) {
        var e = j.events[i];
        after = Math.max(after, e.seq);
        if (e.type === 'status') { if (busy) setOrb('thinking', e.text); }
        else if (e.type === 'tool' && e.text) addMsg('tool', e.text);
        else if (e.type === 'reply') addMsg('bot', e.text);
        else if (e.type === 'pc_user') addMsg('me pc', 'PC: ' + e.text);
        else if (e.type === 'pc_reply') addMsg('bot', e.text);
        else if (e.type === 'pc_tool') addMsg('tool', e.text);
        else if (e.type === 'pc_error') addMsg('err', e.text);
        else if (e.type === 'coach') { coachBanner(e.text); addMsg('tool', 'Beifahrer: ' + e.text); }
        else if (e.type === 'audio') { audioQ.push({ mp3: e.data }); playNext(); }
        else if (e.type === 'noaudio') { audioQ.push({ text: e.text }); playNext(); }
        else if (e.type === 'error') addMsg('err', e.text);
        else if (e.type === 'done' || e.type === 'stopped') { busy = false; uiBusy(); if (!playing && !audioQ.length) setOrb(''); }
      }
      listen();
    });
  }
  function uiBusy() {
    $('send').style.display = busy ? 'none' : '';
    $('stop').style.display = busy ? '' : 'none';
  }
  function ask(text) {
    text = (text || '').replace(/^\s+|\s+$/g, '');
    if (!text) return;
    stopAudio();
    addMsg('me', text);
    $('inp').value = '';
    busy = true; uiBusy(); setOrb('thinking');
    req('POST', '/phone/tablet/say', { text: text }, 8000, function (err, j) {
      if (err || !j) { busy = false; uiBusy(); setOrb(''); addMsg('err', 'Nova am PC ist nicht erreichbar – USB-Kabel und Nova prüfen.'); }
    });
  }
  $('send').onclick = function () { ask($('inp').value); };
  $('inp').onkeydown = function (e) { if ((e.keyCode || e.which) === 13) ask($('inp').value); };
  $('stop').onclick = function () { stopAudio(); req('POST', '/phone/tablet/stop', {}, 5000); busy = false; uiBusy(); setOrb(''); };

  // Spracheingabe, falls der Browser sie kann (Google-Spracherkennung). Auch im Fahrpult/Steuern (runder Knopf).
  var rec = null;
  function listenVoice() {
    if (!SR) return;
    if (rec) { try { rec.stop(); } catch (e) {} return; }
    stopAudio();
    rec = new SR(); rec.lang = 'de-DE'; rec.interimResults = false; rec.maxAlternatives = 1;
    $('mic').className = 'on'; $('fab').className = 'on'; setOrb('listening');
    rec.onresult = function (ev) { ask(ev.results[0][0].transcript); };
    rec.onerror = function () { setOrb(''); };
    rec.onend = function () { rec = null; $('mic').className = ''; $('fab').className = ''; if (!busy) setOrb(''); };
    try { rec.start(); } catch (e) { rec = null; $('mic').className = ''; $('fab').className = ''; setOrb(''); }
  }
  // In der Nova-Tablet-App: Spracherkennung von Android statt der des Browsers
  var NA = window.NovaApp, appRec = false;
  function micOff() { appRec = false; $('mic').className = ''; $('fab').className = ''; if (!busy) setOrb(''); }
  if (NA) {
    document.documentElement.className += ' inapp';
    window.novaAppBack = function () { show('nova', true); };
    window.novaAppSpeech = function (t) { micOff(); ask(t); };
    window.novaAppSpeechEnd = function () { if (appRec) micOff(); };
    window.novaAppSpeechState = function () { setOrb('listening'); };
  }
  if (NA && NA.speechAvailable()) {
    SR = SR || 1;                               // Mikrofon-Knöpfe zeigen (Erkennung macht die App)
    listenVoice = function () {
      if (appRec) { NA.stopListen(); micOff(); return; }
      stopAudio(); appRec = true;
      $('mic').className = 'on'; $('fab').className = 'on'; setOrb('listening');
      NA.listen();
    };
    $('mic').style.display = ''; $('mic').onclick = listenVoice; $('fab').onclick = listenVoice;
  } else if (SR) { $('mic').style.display = ''; $('mic').onclick = listenVoice; $('fab').onclick = listenVoice; }

  // ---------- Beifahrer (Zug und Lkw getrennt; der Ton kommt vom PC) ----------
  var COACH = null;
  function coachToggle(game) {
    var on = game === 'truck' ? COACH && COACH.truck_on : COACH && COACH.on;
    req('POST', '/phone/tablet/coach', { on: !on, game: game }, 4000, function (err, j) { if (j) coachUI(j); });
  }
  $('coachOn').onclick = function () { coachToggle('train'); };
  $('tCoach').onclick = function () { coachToggle('truck'); };
  function coachUI(c) {
    if (!c) return;
    COACH = c;
    $('coachOn').className = 'cbtn' + (c.on ? ' on' : '');
    $('coachOn').textContent = c.on ? 'Beifahrer: AN' : 'Beifahrer: AUS';
    $('tCoach').className = 'cbtn' + (c.truck_on ? ' on' : '');
    $('tCoach').textContent = c.truck_on ? 'Beifahrer: AN' : 'Beifahrer: AUS';
    $('score').textContent = c.score;
    $('score').className = 'val' + (c.score >= 90 ? ' good' : c.score < 60 ? ' bad' : c.score < 80 ? ' warn' : '');
    $('scoreInfo').textContent = c.dist_km + ' km · ' + c.harsh + 'x ruppig';
  }

  // ---------- Fahrpult (Train Sim World) ----------
  var lastDrive = 0, wasDriving = false;
  function fmt(v, d) {                     // "-0.0" (kleiner negativer Wert) als "0.0" zeigen
    return v === null || v === undefined || isNaN(v) ? '–' : (+v).toFixed(d || 0).replace(/^-(0(\.0+)?)$/, '$1');
  }
  function pct(v) { // Hebel 0..1 oder -1..1 bzw. 0..100
    if (v === null || v === undefined) return 0;
    v = Math.abs(v); if (v <= 1.0001) v *= 100;
    return Math.max(0, Math.min(100, v));
  }
  function render(s) {
    var driving = s && s.driving;
    if (driving) lastDrive = Date.now();
    // automatisch umschalten: Zug fährt -> Fahrpult; 10 s keine Fahrdaten -> zurück zu Nova
    if (Date.now() > manualUntil) {
      if (driving && view === 'nova') show('zug');
      else if (!driving && (view === 'zug' || view === 'plan') && wasDriving && Date.now() - lastDrive > 10000) show('nova');
    }
    if (driving) wasDriving = true; else if (Date.now() - lastDrive > 10000) wasDriving = false;
    // Ohne Fahrdaten zeigt der Fahrplan die Demo – nicht bei jeder Abfrage kurz „Warte auf …“ (das flackerte)
    var plan = driving || !!window.NovaDemo;
    $('planBox').style.display = plan ? 'block' : 'none';
    $('planMsg').style.display = plan ? 'none' : 'block';
    $('zdash').style.display = driving ? 'block' : 'none';
    $('zugMsg').style.display = driving ? 'none' : 'block';
    if (!driving) {
      $('planMsg').textContent = $('zugMsg').textContent = (s && s.error) || 'Warte auf Train Sim World …';
      document.body.className = '';
      demoWhy = OFFLINE ? 'Kein PC verbunden' : s && s.connected ? 'Gerade keine Zugdaten' : 'Keine Daten von Train Sim World';
      demoRun();
      return;
    }
    demoStop();
    coachUI(s.coach);
    var over = s.limit && s.speed > s.limit + 2;
    document.body.className = over ? 'overspeed' : '';
    if (view === 'plan') renderPlan(s);
    renderZug(s);
  }

  // ---------- Zug: Kacheln mit Zugdetails, Antippen öffnet Details ----------
  var Z = null;
  var SIFA = ['bereit', 'Warnung – bestätigen!', 'Zwangsbremsung'];
  function kn(v) { return v === null || v === undefined ? '–' : fmt(Math.abs(v), Math.abs(v) < 100 ? 1 : 0) + ' kN'; }
  function bar(v) { return v === null || v === undefined ? '–' : fmt(v, 1).replace('.', ',') + ' bar'; }
  function setv(id, txt, cls) { var e = $(id); e.textContent = txt; e.className = 'val' + (cls ? ' ' + cls : ''); }
  function nextOf(s, type) {
    var a = (s.route && s.route.ahead) || [];
    for (var i = 0; i < a.length; i++) if (a[i].type === type) return a[i];
    return null;
  }
  function renderZug(s) {
    Z = s;
    var t = s.train || {}, NB = ' ';
    $('zName').textContent = t.cls || 'ZUG';
    $('zInfo').textContent = [t.mass_t ? t.mass_t + ' t' : '', t.length_m ? t.length_m + ' m' : ''].filter(Boolean).join(' · ') || NB;
    var over = s.limit && s.speed > s.limit + 2;
    setv('zSpeed', fmt(s.speed) + ' km/h', over ? 'bad' : '');
    $('zSpeedL').textContent = s.limit ? 'erlaubt ' + fmt(s.limit) + (s.next_limit ? ' · dann ' + fmt(s.next_limit) : '') : NB;
    setv('zPow', s.power === null || s.power === undefined ? '–' : fmt(pct(s.power)) + ' %', t.slip ? 'warn' : '');
    $('zPowM').firstChild.style.width = pct(s.power) + '%';
    $('zPowL').textContent = t.slip ? 'SCHLEUDERN' : t.traction_lock ? 'Zugkraftsperre' : t.te_kn !== undefined ? 'Zugkraft ' + kn(t.te_kn) : NB;
    setv('zBrk', s.brake === null || s.brake === undefined ? '–' : fmt(pct(s.brake)) + ' %');
    $('zBrkM').firstChild.style.width = pct(s.brake) + '%';
    $('zBrkL').textContent = t.be_kn ? 'Bremskraft ' + kn(t.be_kn) : t.ebrake ? 'E-Bremse ' + fmt(pct(t.ebrake)) + ' %' : NB;
    var g = t.gauge1 || t.gauge2;
    setv('zAir', g ? bar(g[0]) : '–');
    $('zAirL').textContent = g && g[1] ? 'roter Zeiger ' + bar(g[1]) : NB;
    var sg = nextOf(s, 'signal'), asp = sg ? aspect(sg.aspect) : s.signal ? aspect(s.signal) : null;
    setv('zSig', asp ? asp[0] : '–', asp && asp[1] === '#e3001b' ? 'bad' : asp && asp[1] === '#18a558' ? 'good' : asp ? 'warn' : '');
    $('zSigL').textContent = sg ? 'in ' + dist(sg.dist) : s.signal_dist ? 'in ' + dist(s.signal_dist) : NB;
    setv('zGrad', s.gradient === null || s.gradient === undefined ? '–' : fmt(s.gradient, 1) + ' ‰');
    var st = nextOf(s, 'stop');
    $('zGradL').textContent = st ? st.name + ' ' + dist(st.dist) : NB;
    if (t.sifa === undefined) setv('zSifa', '–');
    else setv('zSifa', !t.sifa_on ? 'AUS' : t.sifa ? (t.sifa >= 2 ? 'BREMSUNG' : 'TASTEN!') : 'OK', !t.sifa_on ? 'warn' : t.sifa ? 'bad' : 'good');
    $('zSifaL').textContent = t.lzb ? 'LZB ' + t.lzb + ' km/h' : t.afb ? 'AFB ' + t.afb + ' km/h' : NB;
    setv('zDrv', t.amps ? fmt(Math.abs(t.amps)) + ' A' : t.rpm ? fmt(t.rpm) + ' /min' : t.accel !== undefined ? (t.accel >= 0 ? '+' : '') + fmt(t.accel, 2) : '–');
    $('zDrvL').textContent = t.amps || t.rpm ? (t.accel !== undefined ? 'Beschl. ' + fmt(t.accel, 2) + ' m/s²' : NB) : t.accel !== undefined ? 'm/s² Beschleunigung' : NB;
    var r = s.reverser;
    setv('zRev', r === null || r === undefined ? '–' : r > 0.1 ? 'VOR' : r < -0.1 ? 'ZURÜCK' : 'NEUTRAL');
    $('zClock').textContent = s.time ? String(s.time).replace(/^.*T/, '').substr(0, 5) + ' Uhr' : NB;
    setv('zMass', t.mass_t ? t.mass_t + ' t' : '–');
    $('zMassL').textContent = t.length_m ? t.length_m + ' m lang' : NB;
    setv('zTrip', s.route ? fmt(s.route.odo_km, 1) + ' km' : '–');
    $('zTripL').textContent = t.vmax_trip ? 'max. ' + t.vmax_trip + ' km/h' : NB;
    renderZDet(s);
  }
  var ZDET = { zSpeed: 'z_tempo', zPow: 'z_trak', zBrk: 'z_brems', zAir: 'z_brems', zSig: 'z_signal', zGrad: 'z_strecke',
               zSifa: 'z_sicher', zDrv: 'z_trak', zRev: 'z_tempo', zMass: 'z_zug', zTrip: 'z_fahrt', score: 'z_beifahrer' };
  (function () {
    for (var id in ZDET) (function (id) {
      var box = $(id).parentNode;
      box.className += ' tap';
      box.onclick = function () { detKey = ZDET[id]; $('tdet').style.display = 'block'; if (Z) renderZDet(Z); };
    })(id);
    $('tdetBody').addEventListener('click', function (e) {
      if (e.target.id === 'zReset') req('POST', '/phone/tablet/coach', { reset: true }, 4000, function (err, j) { if (j) { coachUI(j); if (Z) { Z.coach = j; renderZDet(Z); } } });
      if (e.target.id === 'zCoachT') coachToggle('train');
    });
  })();
  function renderZDet(s) {
    if (!detKey || detKey.indexOf('z_') !== 0) return;
    if (!s || !s.driving) { closeDet(); return; }
    var t = s.train || {}, h = '', title = '', a = (s.route && s.route.ahead) || [], i, it, n;
    var dk = function (v, u, d) { return v === null || v === undefined ? '–' : fmt(v, d || 0) + (u || ''); };
    if (detKey === 'z_tempo') {
      title = 'TEMPO';
      h += dr('Geschwindigkeit', dk(s.speed, ' km/h'), s.limit && s.speed > s.limit + 2 ? 'bad' : '');
      h += dr('Erlaubt', dk(s.limit, ' km/h'));
      if (s.next_limit) h += dr('Nächste Begrenzung', fmt(s.next_limit) + ' km/h in ' + dist(s.next_limit_dist));
      if (t.lzb) h += dr('LZB erlaubt', t.lzb + ' km/h' + (t.lzb_warn ? ' (Warnung ab ' + t.lzb_warn + ')' : ''));
      if (t.afb) h += dr('AFB-Sollgeschwindigkeit', t.afb + ' km/h');
      if (t.accel !== undefined) h += dr('Beschleunigung', (t.accel >= 0 ? '+' : '') + fmt(t.accel, 2) + ' m/s²', t.accel < -1.2 ? 'warn' : '');
      if (s.route && s.route.vmax) h += dr('Höchstgeschwindigkeit Zug', s.route.vmax + ' km/h');
      h += dr('Schnellste Fahrt bisher', dk(t.vmax_trip, ' km/h'));
      var r = s.reverser;
      h += dr('Richtung', r === null || r === undefined ? '–' : r > 0.1 ? 'vorwärts' : r < -0.1 ? 'rückwärts' : 'neutral');
      h += '<div class="dsec">BEGRENZUNGEN VORAUS</div>'; n = 0;
      for (i = 0; i < a.length && n < 6; i++) if (a[i].type === 'limit') { it = a[i]; n++;
        h += dr('in ' + dist(it.dist) + (it.temp || it.slow ? ' · Langsamfahrstelle' : ''), fmt(it.kmh) + ' km/h', it.temp || it.slow ? 'warn' : ''); }
      if (!n) h += dr('Keine', '');
    } else if (detKey === 'z_trak') {
      title = 'TRAKTION';
      h += dr('Fahrschalter', s.power === null || s.power === undefined ? '–' : fmt(pct(s.power)) + ' %');
      h += dbar(pct(s.power));
      h += dr('Zugkraft', kn(t.te_kn));
      if (t.amps !== undefined) h += dr('Fahrmotorstrom', fmt(Math.abs(t.amps)) + ' A');
      if (t.rpm) h += dr('Motordrehzahl', fmt(t.rpm) + ' /min');
      if (t.accel !== undefined) h += dr('Beschleunigung', (t.accel >= 0 ? '+' : '') + fmt(t.accel, 2) + ' m/s²');
      if (t.slip !== undefined) h += dr('Schleudern', t.slip ? 'JA – Fahrschalter zurück' : 'nein', t.slip ? 'bad' : 'good');
      if (t.traction_lock !== undefined) h += dr('Zugkraftsperre', t.traction_lock ? 'aktiv (z. B. Türen offen)' : 'aus', t.traction_lock ? 'warn' : 'good');
      if (s.gradient !== null && s.gradient !== undefined) h += dr('Steigung hier', fmt(s.gradient, 1) + ' ‰');
    } else if (detKey === 'z_brems') {
      title = 'BREMSE';
      h += dr('Führerbremsventil', s.brake === null || s.brake === undefined ? '–' : fmt(pct(s.brake)) + ' %');
      h += dbar(pct(s.brake), '#ff8a3a');
      if (t.ebrake !== undefined) h += dr('E-Bremse (Hebel)', fmt(pct(t.ebrake)) + ' %');
      h += dr('Bremskraft', kn(t.be_kn));
      if (t.gauge1) { h += dr('Manometer 1 · weißer Zeiger', bar(t.gauge1[0])); h += dr('Manometer 1 · roter Zeiger', bar(t.gauge1[1])); }
      if (t.gauge2) { h += dr('Manometer 2 · weißer Zeiger', bar(t.gauge2[0])); h += dr('Manometer 2 · roter Zeiger', bar(t.gauge2[1])); }
      if (!t.gauge1 && !t.gauge2) h += dr('Druckanzeigen', 'liefert dieser Zug nicht');
      if (t.accel !== undefined && t.accel < 0) h += dr('Verzögerung', fmt(-t.accel, 2) + ' m/s²', t.accel < -1.2 ? 'warn' : '');
      if (s.speed > 5 && t.accel < -0.05) h += dr('Bremsweg bei dieser Verzögerung', dist(Math.pow(s.speed / 3.6, 2) / (2 * -t.accel)));
    } else if (detKey === 'z_signal') {
      title = 'SIGNALE';
      n = 0;
      for (i = 0; i < a.length && n < 8; i++) if (a[i].type === 'signal') { it = a[i]; n++;
        var sa = aspect(it.aspect);
        h += dr('in ' + dist(it.dist) + (it.permissive ? ' · permissiv' : ''), '<span class="dot" style="background:' + sa[1] + '"></span>' + esc(sa[0]),
                sa[1] === '#e3001b' ? 'bad' : sa[1] === '#18a558' ? 'good' : 'warn'); }
      if (!n) h += dr('Nächstes Signal', s.signal ? esc(String(s.signal).replace(/_/g, ' ')) + (s.signal_dist ? ' in ' + dist(s.signal_dist) : '') : '–');
    } else if (detKey === 'z_strecke') {
      title = 'STRECKE';
      h += dr('Steigung hier', s.gradient === null || s.gradient === undefined ? '–' : fmt(s.gradient, 1) + ' ‰');
      h += '<div class="dsec">VORAUS</div>'; n = 0;
      for (i = 0; i < a.length && n < 10; i++) { it = a[i];
        if (it.type === 'stop') { n++; h += dr(esc(it.name) + (it.track ? ' · Gl. ' + esc(it.track) : ''), dist(it.dist)); }
        else if (it.type === 'tunnel') { n++; h += dr('Tunnel ' + esc(it.name || ''), dist(it.dist)); }
        else if (it.type === 'grade') { n++; h += dr((it.permille > 0 ? 'Steigung ' : 'Gefälle ') + fmt(Math.abs(it.permille), 0) + ' ‰ auf ' + dist(it.len), 'in ' + dist(it.dist)); } }
      if (!n) h += dr('Nichts gemeldet', '');
    } else if (detKey === 'z_sicher') {
      title = 'SICHERHEIT';
      h += dr('Sifa', t.sifa === undefined ? 'liefert dieser Zug nicht' : !t.sifa_on ? 'ausgeschaltet' : SIFA[Math.min(2, t.sifa)] || t.sifa,
              t.sifa === undefined ? '' : !t.sifa_on ? 'warn' : t.sifa ? 'bad' : 'good');
      h += dr('LZB', t.lzb ? 'aktiv · ' + t.lzb + ' km/h' : 'nicht aktiv');
      h += dr('AFB (Tempomat)', t.afb ? 'aktiv · ' + t.afb + ' km/h' : 'nicht aktiv');
      if (t.traction_lock !== undefined) h += dr('Zugkraftsperre', t.traction_lock ? 'aktiv' : 'aus', t.traction_lock ? 'warn' : 'good');
      if (t.slip !== undefined) h += dr('Schleudern', t.slip ? 'ja' : 'nein', t.slip ? 'bad' : 'good');
    } else if (detKey === 'z_zug') {
      title = 'ZUG';
      h += dr('Baureihe', esc(t.cls || '–'));
      h += dr('Gewicht', t.mass_t ? t.mass_t + ' t' : '–');
      h += dr('Länge', t.length_m ? t.length_m + ' m' : '–');
      if (s.route && s.route.vmax) h += dr('Höchstgeschwindigkeit', s.route.vmax + ' km/h');
      if (t.mass_t && t.te_kn) h += dr('Zugkraft je Tonne', fmt(1000 * t.te_kn / t.mass_t, 1) + ' N/t');
      h += dr('Spiel', esc(s.game || '–'));
    } else if (detKey === 'z_fahrt') {
      title = 'FAHRT';
      h += dr('Gefahren', s.route ? fmt(s.route.odo_km, 1) + ' km' : '–');
      h += dr('Schnellste Geschwindigkeit', dk(t.vmax_trip, ' km/h'));
      h += dr('Spielzeit', s.time ? String(s.time).replace(/^.*T/, '').substr(0, 8) : '–');
      var ps = (s.route && s.route.passed) || [];
      if (ps.length) { h += '<div class="dsec">LETZTE HALTE</div>';
        for (i = ps.length - 1; i >= 0; i--) { it = ps[i];
          h += dr(esc(it.name), (it.halt_s ? 'Halt ' + Math.round(it.halt_s / 60) + ' min' : 'durch') + (it.delay_s ? ' · ' + (it.delay_s > 0 ? '+' : '−') + Math.abs(Math.round(it.delay_s / 60)) + ' min' : '')); } }
    } else if (detKey === 'z_beifahrer') {
      title = 'BEIFAHRER';
      var c = s.coach || COACH || {};
      h += dr('Punkte', (c.score === undefined ? '–' : c.score) + ' / 100', c.score >= 90 ? 'good' : c.score < 60 ? 'bad' : c.score < 80 ? 'warn' : '');
      h += dbar(c.score, c.score >= 80 ? '#3df5c2' : c.score >= 60 ? '#f2b705' : '#ff4d6a');
      h += dr('Strecke', (c.dist_km || 0) + ' km');
      h += dr('Zu schnell', (c.over_s || 0) + ' s');
      h += dr('Ruppig gebremst', (c.harsh || 0) + '×');
      h += dr('Ansagen', c.on ? 'an · Ton kommt vom PC' : 'aus', c.on ? 'good' : '');
      h += '<div style="display:flex;margin-top:18px"><button class="cbtn' + (c.on ? ' on' : '') + '" id="zCoachT" style="flex:1;margin-right:10px">' +
           (c.on ? 'Beifahrer ausschalten' : 'Beifahrer einschalten') + '</button><button class="cbtn" id="zReset" style="flex:1">Neue Fahrt (Punkte auf 100)</button></div>';
    }
    $('tdetTitle').textContent = title;
    $('tdetBody').innerHTML = h;
  }

  // ---------- Fahrplan (EBuLa-Stil) ----------
  var ASPECT = { clear: ['Fahrt', '#18a558'], stop: ['Halt', '#e3001b'], approach: ['Halt erwarten', '#f2b705'],
                 caution: ['Halt erwarten', '#f2b705'], restricted: ['Langsamfahrt', '#f2b705'] };
  function aspect(a) {
    var k = String(a || '').toLowerCase();
    for (var w in ASPECT) if (k.indexOf(w) >= 0) return ASPECT[w];
    return [String(a || '–').replace(/_/g, ' '), '#f2b705'];
  }
  function esc(t) {
    return String(t === null || t === undefined ? '' : t).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function km(v) { return v === null || v === undefined ? '' : fmt(v, 1); }
  function dist(m) { return m >= 1000 ? fmt(m / 1000, 1) + ' km' : fmt(Math.max(0, m)) + ' m'; }
  function gameSec(t) {
    var m = /T(\d\d):(\d\d):(\d\d)/.exec(String(t || ''));
    return m ? +m[1] * 3600 + +m[2] * 60 + +m[3] : null;
  }
  function hhmm(sec) {
    sec = ((Math.round(sec) % 86400) + 86400) % 86400;
    var h = Math.floor(sec / 3600), m = Math.floor(sec / 60) % 60;
    return (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m;
  }
  var BAND = null;                         // Geschwindigkeitsband: [km/h, Langsamfahrstelle?] für die nächste Zeile
  function prow(cls, kmv, v, name, d, t, ab) {
    var b = BAND ? '<i' + (BAND[1] ? ' class="la"' : '') + ' style="width:' + Math.min(100, Math.round(100 * BAND[0] / BAND[2])) + '%"></i>' : '';
    return '<div class="pr ' + cls + '"><div class="pband">' + b + '</div><div class="pc pkm">' + kmv + '</div><div class="pc pv">' + v +
      '</div><div class="pc pn">' + name + '</div><div class="pc pd">' + d + '</div><div class="pc pt">' + t +
      '</div><div class="pc pab">' + (ab || '') + '</div></div>';
  }
  function kd(it) { return it.kind === 'bf' ? '<span class="kd">Bf</span>' : it.kind === 'hp' ? '<span class="kd hp" title="Haltepunkt"></span>' : ''; }
  function gleis(it) {
    return it.track ? '<span class="gl">Gl. ' + esc(it.track) + (it.len ? ' · ' + fmt(it.len) + ' m' : '') + '</span>' : '';
  }
  function delay(sec) {                    // +2 (Soll-Ankunft überschritten) rot, −1 (früher da) grün, unter 1 min nichts
    if (sec === null || sec === undefined || Math.abs(sec) < 60) return '';
    var m = Math.round(sec / 60);
    return '<span class="dl ' + (m > 0 ? 'late' : 'early') + '">' + (m > 0 ? '+' : '−') + Math.abs(m) + '</span>';
  }
  function mmss(sec) { sec = Math.round(sec); return Math.floor(sec / 60) + ':' + (sec % 60 < 10 ? '0' : '') + sec % 60; }
  function dcell(it) { return dist(it.dist) + (it.brake ? '<span class="bdot"></span>' : ''); }
  function inSlow(ahead) {                 // Ende kommt, aber kein Anfang davor = wir sind mittendrin
    for (var i = 0; i < ahead.length; i++) {
      if (ahead[i].slow) return false;
      if (ahead[i].slow_end) return true;
    }
    return false;
  }
  function renderPlan(s) {
    var r = s.route || {}, now = gameSec(r.time || s.time), out = [], i, it, a, eta;
    var at = r.at;
    var ahead = r.ahead || [], passed = r.passed || [];
    var m = /T(\d\d:\d\d:\d\d)/.exec(String(r.time || s.time || ''));
    $('pClock').textContent = m ? m[1] : '--:--:--';
    $('pSpeed').textContent = fmt(s.speed) + ' km/h' + (s.limit ? '  ·  erlaubt ' + fmt(s.limit) : '') +
      (r.vmax ? '  ·  Vmax Zug ' + fmt(r.vmax) : '');
    $('pOdo').textContent = km(r.odo_km) + ' km gefahren';
    // Nachtansicht, wenn die Sonne im Spiel untergegangen ist
    var night = s.sun_alt !== null && s.sun_alt !== undefined && s.sun_alt < -4, pc = $('plan').className.replace(/ ?night/, '');
    $('plan').className = night ? pc + ' night' : pc;
    // Geschwindigkeitsband: welches Tempo gilt ab jeder Zeile (von nah nach fern)
    var band = [], cur = s.limit || 0, la = inSlow(ahead), vref = Math.max(160, r.vmax || 0, cur), j;
    for (j = 0; j < ahead.length; j++) {
      if (ahead[j].type === 'limit') {
        cur = ahead[j].kmh; vref = Math.max(vref, cur);
        if (ahead[j].slow) la = true; else if (ahead[j].slow_end) la = false;
      }
      band.push([cur, la]);
    }
    for (j = 0; j < band.length; j++) band[j].push(vref);
    for (i = ahead.length - 1; i >= 0; i--) {             // weiteste oben, nächste unten (wie im Führerstand)
      it = ahead[i];
      BAND = band[i];
      eta = now === null || it.eta_s === undefined ? '' : hhmm(now + it.eta_s);
      if (it.type === 'stop') {
        if (at && at.name === it.name && at.track === it.track && it.dist <= (it.len || 0) + 20) continue;   // steht schon als Standort da
        // Soll-Ankunft (fest) statt laufender Schätzung; +N erst, wenn sie überschritten ist (rechnet der PC)
        if (it.plan_s !== undefined && it.plan_s !== null) eta = hhmm(it.plan_s);
        out.push(prow('stop', km(it.km), '', kd(it) + esc(it.name) + gleis(it), dist(it.dist), eta + delay(it.delay_s), ''));
      } else if (it.type === 'grade') {
        out.push(prow('grade', km(it.km), '', it.permille === 0 ? '<span class="gr">→</span>eben' :
          '<span class="gr">' + (it.permille > 0 ? '↗' : '↘') + '</span>' + (it.permille > 0 ? 'Steigung ' : 'Gefälle ') +
          Math.abs(it.permille) + ' ‰' + (it.len ? ' auf ' + dist(it.len) : ''), dist(it.dist), ''));
      } else if (it.type === 'tunnel') {
        out.push(prow('tunnel', km(it.km), '', '<span class="tun"></span>' + esc(it.name) + (it.len ? ' (' + fmt(it.len) + ' m)' : ''),
          dist(it.dist), ''));
      } else if (it.type === 'limit') {
        if (it.slow) {
          out.push(prow('limit slow', km(it.km), '<span class="vs la">' + fmt(it.kmh) + '</span>',
            '<span class="lab">La</span>Langsamfahrstelle' + (it.slow_len ? ' · ' + dist(it.slow_len) : ''), dcell(it), ''));
        } else if (it.slow_end) {
          out.push(prow('limit slowend', km(it.km), '<span class="vs">' + fmt(it.kmh) + '</span>',
            'Ende Langsamfahrstelle', dcell(it), ''));
        } else {
          out.push(prow('limit', km(it.km), '<span class="vs">' + fmt(it.kmh) + '</span>', 'Geschwindigkeitswechsel', dcell(it), ''));
        }
      } else if (it.type === 'signal') {
        a = aspect(it.aspect);
        out.push(prow('signal', km(it.km), '', '<span class="dot" style="background:' + a[1] + '"></span>Signal: ' + esc(a[0]) +
          (it.permissive ? ' <span class="perm">permissiv</span>' : ''), dcell(it), ''));
      }
    }
    // Bahnsteig voraus: Countdown bis zum Bahnsteiganfang (TSW kennt nur das Bahnsteigende, deshalb gilt
    // ab 20 m vor dem Bahnsteig jede Halteposition am Bahnsteig als "am Halt"; dann zeigt der Standort den Ort)
    var st = null;
    for (j = 0; j < ahead.length; j++) if (ahead[j].type === 'stop') { st = ahead[j]; break; }
    BAND = [s.limit || 0, inSlow(ahead), vref];
    var toStart = st ? st.dist - (st.len || 0) - 20 : 0;
    if (st && toStart <= 500 && !(at && at.name === st.name)) {
      out.push(prow('halt', '', '', 'Bahnsteig ' + esc(st.name) + (st.track ? ' · Gl. ' + esc(st.track) : '') +
        '<span class="hbar"><i style="width:' + Math.round(100 - Math.max(0, toStart) / 5) + '%"></i></span>',
        'noch ' + fmt(Math.max(0, toStart)) + ' m', ''));
    }
    var brakeSoon = false;
    for (j = 0; j < ahead.length; j++) if (ahead[j].brake) brakeSoon = true;
    var nowCls = s.limit && s.speed > s.limit + 2 ? 'now over' : brakeSoon ? 'now warn' : 'now';
    out.push(prow(nowCls, km(r.odo_km), s.limit ? '<span class="vs">' + fmt(s.limit) + '</span>' : '', (at ? '▶ ' + kd(at) + '<b>' + esc(at.name) + '</b>' + (at.track ? ' <span class="gl">Gl. ' + esc(at.track) + '</span>' : '') +
        (s.speed < 1 ? ' · Halt' : '') : '▶ Standort') + (inSlow(ahead) ? '<span class="lab">La</span>in Langsamfahrstelle' : ''),
      fmt(s.speed) + ' km/h', m ? m[1].substr(0, 5) : ''));
    BAND = null;
    for (i = passed.length - 1; i >= 0; i--) {             // zuletzt passierte direkt unter dem Standort
      it = passed[i];
      out.push(prow('passed', km(it.km), '', esc(it.name) + gleis(it),
        it.halt ? 'Halt' + (it.halt_s ? ' ' + mmss(it.halt_s) : '') : 'durch',
        (it.halt ? esc(it.arr) : '') + delay(it.delay_s), esc(it.dep)));
    }
    var box = $('pRows'), fromBottom = box.scrollHeight - box.scrollTop;
    $('pIn').innerHTML = out.join('');
    // gewischt? Position halten; nach 8 s ohne Berühren wieder zum Standort (unten)
    box.scrollTop = Date.now() - planTouch < 8000 ? box.scrollHeight - fromBottom : box.scrollHeight;
  }
  // ---------- Demo-Fahrt: simulierte Strecke Leipzig – Riesa, solange keine echten Zugdaten kommen ----------
  var demoTimer = null, demoWhy = '', NOTE = '';
  function demoRun() {
    if (demoTimer || !window.NovaDemo) return;
    demoTimer = setInterval(demoFrame, 250);
    demoFrame();                                   // sofort zeigen, nicht erst nach 250 ms
    function demoFrame() {
      if (lastDrive && Date.now() - lastDrive < 3000) { demoStop(); return; }    // echte Daten sind wieder da
      var d = window.NovaDemo.tick();
      if (view !== 'plan') return;
      $('planBox').style.display = 'block';
      $('planMsg').style.display = 'none';
      if (!NOTE) NOTE = $('planNote').textContent;
      $('planNote').className = 'demo';
      $('planNote').textContent = 'DEMO · ' + demoWhy + ' – simulierte Fahrt Leipzig Hbf → Riesa (vereinfacht)';
      renderPlan(d);
    }
  }
  function demoStop() {
    if (!demoTimer) return;
    clearInterval(demoTimer); demoTimer = null;
    $('planNote').className = '';
    if (NOTE) $('planNote').textContent = NOTE;
  }
  var planTouch = 0;
  function planTouched() { planTouch = Date.now(); }
  if ($('pRows')) {
    ['touchstart', 'touchmove', 'wheel', 'mousedown'].forEach(function (ev) {
      $('pRows').addEventListener(ev, planTouched, { passive: true });
    });
  }
  function tswLoop() {
    req('GET', '/phone/tablet/tsw', null, 3000, function (err, j) {
      if (OFFLINE) setStatus('Kein PC – verbindet sich von selbst, sobald Nova läuft');
      else if (err) setStatus(err === 'timeout' || err === 'offline' ? 'Keine Verbindung – USB-Kabel prüfen' : ''); else setStatus('');
      render(err ? null : j);
      // im Fahrpult schnell (4x/s), sonst nur gelegentlich schauen, ob ein Zug losfährt
      setTimeout(tswLoop, (view === 'zug' || view === 'plan') && j && j.driving ? 250 : 2000);
    });
  }
  tswLoop();

  // ---------- Lkw (Euro Truck Simulator 2 / American Truck Simulator) ----------
  var T = null, truckSeen = 0, trail = [], lastTrail = null;
  function mph(s) { return s && s.ats; }
  function spd(s, v) { return v === null || v === undefined ? null : mph(s) ? v / 1.609344 : v; }
  function renderTruck(s) {
    var ok = s && s.connected;
    if (ok) truckSeen = Date.now();
    if (Date.now() > manualUntil) {
      if (ok && view === 'nova') show('truck');
      else if (!ok && (view === 'truck' || view === 'navi') && Date.now() - truckSeen > 10000) show('nova');
    }
    $('tdash').style.display = ok ? 'block' : 'none';
    $('truckMsg').style.display = ok ? 'none' : 'block';
    if (!ok && detKey && detKey.indexOf('z_') !== 0 && detKey !== 'news') closeDet();
    if (!ok) { $('truckMsg').textContent = (s && s.error) || 'Warte auf Euro Truck Simulator …'; return; }
    T = s;
    if (s.coach) coachUI(s.coach);
    var unit = mph(s) ? 'MPH' : 'KM/H', v = spd(s, s.speed), lim = spd(s, s.limit);
    var over = lim && v > lim + 3;
    $('tSpeed').textContent = fmt(v); $('tSpeed').className = over ? 'over' : '';
    $('tUnit').textContent = unit + (s.reverse ? ' · RÜCKWÄRTS' : '') + (s.paused ? ' · PAUSE' : '');
    $('tLimit').textContent = lim ? fmt(lim) : '–';
    $('tCruise').style.visibility = s.cruise ? 'visible' : 'hidden';
    $('tCruise').textContent = 'TEMPOMAT ' + fmt(spd(s, s.cruise));
    $('tBlinkL').className = 'blink' + (s.blink_l || s.hazard ? ' on' : '');
    $('tBlinkR').className = 'blink' + (s.blink_r || s.hazard ? ' on' : '');
    $('tGear').textContent = s.reverse || s.gear < 0 ? 'R' + (s.gear < -1 ? -s.gear : '') : s.gear === 0 ? 'N' : s.gear;
    $('tRpm').textContent = fmt(s.rpm);
    $('tRpmM').firstChild.style.width = Math.min(100, (s.rpm || 0) / 25) + '%';
    var fp = s.fuel_cap ? 100 * s.fuel / s.fuel_cap : 0;
    $('tFuel').textContent = fmt(fp) + ' %';
    $('tFuelM').firstChild.style.width = fp + '%';
    $('tFuelM').firstChild.style.background = fp < 15 ? '#ff4d6a' : '#3aa8ff';
    $('tRange').textContent = 'REICHWEITE ' + fmt(spd(s, s.fuel_range)) + (mph(s) ? ' MI' : ' KM');
    $('tDmg').textContent = fmt(s.damage) + ' %';
    $('tLights').textContent = s.light_high ? 'FERNLICHT' : s.light_low ? 'LICHT AN' : ' ';
    truckExtra(s);
    var w = [];
    if (s.park_brake) w.push('HANDBREMSE');
    if (s.fuel_warn) w.push('TANK');
    if (s.air_warn) w.push('LUFTDRUCK');
    if (!s.engine) w.push('MOTOR AUS');
    (s.warnings || []).forEach(function (x) { w.push(x); });
    $('twarn').innerHTML = w.length ? '<span>' + w.join('</span><span>') + '</span>' : '';
    $('tjob').textContent = s.job && s.dst ? (s.cargo || 'Fracht') + ': ' + (s.src || '?') + ' → ' + s.dst +
      (s.income ? ' · ' + s.income + (mph(s) ? ' $' : ' €') : '') : (s.truck || ' ');
    // Navi-Text
    $('nDst').textContent = s.job && s.dst ? '→ ' + s.dst : (s.route_dist > 0 ? 'Ziel gesetzt' : 'Kein Ziel im Navi');
    var rd = s.route_dist || 0, rt = Math.round((s.route_time || 0) / 60);
    $('nRest').textContent = rd > 0 ? fmt(mph(s) ? rd / 1609.344 : rd / 1000, rd < 10000 ? 1 : 0) + (mph(s) ? ' mi' : ' km') +
      ' · ' + (rt >= 60 ? Math.floor(rt / 60) + ' Std ' + (rt % 60) + ' Min' : rt + ' Min') + ' (Spielzeit)' : ' ';
    $('nSpeed').textContent = fmt(v); $('nUnit').textContent = mph(s) ? ' mph' : ' km/h';
    $('nLimit').textContent = lim ? fmt(lim) : '–';
    // gefahrene Strecke merken (alle ~40 m ein Punkt)
    if (!lastTrail || Math.abs(s.x - lastTrail.x) + Math.abs(s.z - lastTrail.z) > 40) {
      if (lastTrail && Math.abs(s.x - lastTrail.x) + Math.abs(s.z - lastTrail.z) > 5000) trail = [];   // Fähre/Teleport
      lastTrail = { x: s.x, z: s.z }; trail.push(lastTrail);
      if (trail.length > 1500) trail.shift();
    }
    if (view === 'navi') drawMap();
  }
  function hm(min) {                       // 200 -> "3:20"
    min = Math.round(Math.abs(min)); return Math.floor(min / 60) + ':' + (min % 60 < 10 ? '0' : '') + min % 60;
  }
  function setVal(id, text, cls) { $(id).textContent = text; $(id).className = 'val' + (cls ? ' ' + cls : ''); }
  function truckExtra(s) {
    var wr = s.wear || {}, k, parts = [], late = s.late_min, NB = '\u00a0';
    for (k in wr) if (wr[k] >= 1) parts.push(k.charAt(0).toUpperCase() + k.slice(1) + ' ' + wr[k]);
    if (s.trailer_wear !== null && s.trailer_wear !== undefined) parts.push('Anhänger ' + s.trailer_wear);
    $('tWear').textContent = parts.length ? parts.join(' · ') + ' %' : NB;
    if (s.rest_min === null || s.rest_min === undefined) { setVal('tRest', '–'); $('tRestL').textContent = NB; }
    else if (s.rest_min <= 0) { setVal('tRest', 'PAUSE!', 'bad'); $('tRestL').textContent = 'SOFORT SCHLAFEN'; }
    else { setVal('tRest', hm(s.rest_min), s.rest_min < 60 ? 'warn' : ''); $('tRestL').textContent = 'BIS ZUR PAUSE'; }
    if (s.deadline_min === null || s.deadline_min === undefined) { setVal('tDue', '–'); $('tDueL').textContent = s.job ? 'OHNE TERMIN' : 'KEIN AUFTRAG'; }
    else if (s.deadline_min < 0) { setVal('tDue', 'VERPASST', 'bad'); $('tDueL').textContent = hm(s.deadline_min) + ' DRÜBER'; }
    else {
      setVal('tDue', hm(s.deadline_min), late === null || late === undefined ? '' : late > 0 ? 'bad' : late > -30 ? 'warn' : 'good');
      $('tDueL').textContent = late === null || late === undefined ? 'RESTZEIT' : late > 0 ? late + ' MIN ZU SPÄT' :
        'PÜNKTLICH · ' + hm(-late) + ' PUFFER';
    }
    if (s.consumption) setVal('tCons', mph(s) ? fmt(235.215 / s.consumption, 1) + ' mpg' : fmt(s.consumption, 1) + ' l');
    else setVal('tCons', '–');
    $('tAdb').textContent = (mph(s) ? '' : 'PRO 100 KM') +
      (s.adblue !== null && s.adblue !== undefined ? (mph(s) ? '' : ' · ') + 'ADBLUE ' + s.adblue + ' %' : '') || NB;
    setVal('tRet', s.retarder_max ? (s.retarder ? s.retarder + ' / ' + s.retarder_max : 'AUS') : '–', s.retarder ? 'good' : '');
    $('tDiff').textContent = s.diff_lock ? 'DIFF-SPERRE AN' : NB;
    toasts(s.events || []);
    renderDet(s);
  }
  // ---------- Detail-Fenster: auf ein Kästchen tippen ----------
  var detKey = null;
  var DET_CELLS = { tSpeedBox: 'tempo', tGear: 'gang', tRpm: 'motor', tFuel: 'tank', tDmg: 'schaden',
                    tRest: 'lenkzeit', tDue: 'termin', tCons: 'verbrauch', tRet: 'bremsen', tjob: 'auftrag' };
  (function () {
    for (var id in DET_CELLS) (function (id) {
      var el = $(id); if (!el) return;
      var box = el.className.indexOf && id !== 'tSpeedBox' && id !== 'tjob' ? el.parentNode : el;
      box.className += ' tap';
      box.onclick = function () { detKey = DET_CELLS[id]; $('tdet').style.display = 'block'; if (T) renderDet(T); };
    })(id);
    $('tdetX').onclick = closeDet;
    $('tdet').onclick = function (e) { if (e.target === $('tdet')) closeDet(); };
  })();
  function closeDet() { detKey = null; $('tdet').style.display = 'none'; }

  // ---------- Update-Übersicht: was in den letzten Nova-Versionen neu ist (vom PC, aus den GitHub-Releases) ----------
  function newsDate(iso) {
    var d = new Date(iso); if (isNaN(d.getTime())) return '';
    try { return d.toLocaleString('de-DE', { timeZone: 'Europe/Berlin', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) + ' Uhr'; }
    catch (e) { return d.toLocaleString(); }
  }
  function showNews() {
    detKey = 'news'; $('tdet').style.display = 'block';
    $('tdetTitle').textContent = 'WAS IST NEU'; $('tdetBody').innerHTML = '<div class="nvm">Lade …</div>';
    req('GET', '/phone/tablet/updates', null, 15000, function (err, n) {
      if (detKey !== 'news') return;
      if (err || !n || !n.items || !n.items.length) { $('tdetBody').innerHTML = '<div class="nvm">Keine Update-Infos (PC ohne Internet?).</div>'; return; }
      var h = '', i, j, it, p;
      for (i = 0; i < n.items.length; i++) {
        it = n.items[i]; if (it.internal) continue;
        h += '<div class="nv"><div class="nvt">' + esc(it.title) + '</div><div class="nvm">' + esc(it.tag) + ' · ' + newsDate(it.date) +
          (it.installed ? ' <span class="nvb">installiert</span>' : '') + (it.newer ? ' <span class="nvb new">neu</span>' : '') + '</div>';
        if (it.text) h += '<div class="nvx">' + esc(it.text) + '</div>';
        for (j = 0; j < it.points.length; j++) {
          p = it.points[j];
          h += p.charAt(0) === '§' ? '<div class="nvs">' + esc(p.substr(1).toUpperCase()) + '</div>' : '<div class="nvp">• ' + esc(p) + '</div>';
        }
        h += '</div>';
      }
      $('tdetBody').innerHTML = h;
    });
  }
  if ($('newsBtn')) $('newsBtn').onclick = showNews;
  var DAYS = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
  function clock(abs) {                    // Spielzeit in Minuten seit Montag 0:00 -> "Mi 14:05"
    if (abs === null || abs === undefined) return '–';
    var d = Math.floor(abs / 1440) % 7, m = abs % 1440;
    return DAYS[d] + ' ' + (m < 600 ? '0' : '') + Math.floor(m / 60) + ':' + (m % 60 < 10 ? '0' : '') + m % 60;
  }
  function dr(label, value, cls) { return '<div class="dr"><span>' + label + '</span><b' + (cls ? ' class="' + cls + '"' : '') + '>' + value + '</b></div>'; }
  function dbar(pct, color) {
    pct = Math.max(0, Math.min(100, pct || 0));
    return '<div class="dbar"><i style="width:' + pct + '%;background:' + (color || '#3aa8ff') + '"></i></div>';
  }
  function wearColor(p) { return p >= 25 ? '#ff4d6a' : p >= 10 ? '#f2b705' : '#3df5c2'; }
  function yes(b) { return b ? 'AN' : 'AUS'; }
  function renderDet(s) {
    if (!detKey || detKey.indexOf('z_') === 0 || detKey === 'news') return;
    var A = mph(s), du = A ? ' mi' : ' km', vu = A ? ' mph' : ' km/h', h = '', title = '', k;
    var distU = function (m) { return m > 0 ? fmt(A ? m / 1609.344 : m / 1000, m < 10000 ? 1 : 0) + du : '–'; };
    var vol = function (l) { return fmt(A ? l / 3.785 : l) + (A ? ' gal' : ' l'); };
    var routeMin = s.route_dist > 0 ? Math.round(s.route_time / 60) : null;
    var euro = A ? ' $' : ' €';
    if (detKey === 'tempo') {
      title = 'FAHRT';
      h += dr('Tempo', fmt(spd(s, s.speed)) + vu, s.limit && s.speed > s.limit + 3 ? 'bad' : '');
      h += dr('Tempolimit', s.limit ? fmt(spd(s, s.limit)) + vu : 'keins');
      h += dr('Tempomat', s.cruise ? fmt(spd(s, s.cruise)) + vu : 'aus');
      h += dr('Gaspedal', fmt(100 * (s.throttle || 0)) + ' %') + dbar(100 * s.throttle, '#3df5c2');
      h += dr('Bremspedal', fmt(100 * (s.brake || 0)) + ' %') + dbar(100 * s.brake, '#ff8a3a');
      h += dr('Kilometerstand', fmt(A ? s.odometer / 1.609344 : s.odometer) + du);
      h += dr('Lkw', esc(s.truck || '–')) + (s.plate ? dr('Kennzeichen', esc(s.plate)) : '');
    } else if (detKey === 'gang') {
      title = 'GETRIEBE';
      h += dr('Gang', $('tGear').textContent) + dr('Drehzahl', fmt(s.rpm) + ' U/min');
      h += dr('Retarder', s.retarder_max ? (s.retarder ? 'Stufe ' + s.retarder + ' von ' + s.retarder_max : 'aus') : 'nicht verbaut', s.retarder ? 'good' : '');
      h += dr('Differentialsperre', yes(s.diff_lock), s.diff_lock ? 'warn' : '');
      h += dr('Handbremse', s.park_brake ? 'ANGEZOGEN' : 'gelöst', s.park_brake ? 'warn' : '');
      h += dr('Motor', s.engine ? 'läuft' : 'aus', s.engine ? '' : 'warn');
    } else if (detKey === 'motor') {
      title = 'MOTOR';
      h += dr('Drehzahl', fmt(s.rpm) + (s.rpm_max ? ' / ' + fmt(s.rpm_max) : '') + ' U/min');
      if (s.rpm_max) h += dbar(100 * s.rpm / s.rpm_max, s.rpm > 0.85 * s.rpm_max ? '#ff4d6a' : '#3aa8ff');
      h += dr('Öldruck', fmt(s.oil_psi * 0.0689476, 1) + ' bar', (s.warnings || []).indexOf('ÖLDRUCK') >= 0 ? 'bad' : '');
      h += dr('Öltemperatur', fmt(s.oil_c) + ' °C', s.oil_c > 120 ? 'bad' : '');
      h += dr('Wassertemperatur', fmt(s.water_c) + ' °C', (s.warnings || []).indexOf('WASSERTEMPERATUR') >= 0 ? 'bad' : '');
      h += dr('Batterie', fmt(s.battery_v, 1) + ' V', (s.warnings || []).indexOf('BATTERIE') >= 0 ? 'bad' : '');
      h += dr('Motorverschleiß', ((s.wear || {}).motor || 0) + ' %') + dbar((s.wear || {}).motor, wearColor((s.wear || {}).motor));
    } else if (detKey === 'tank' || detKey === 'verbrauch') {
      title = detKey === 'tank' ? 'TANK' : 'VERBRAUCH';
      var fp = s.fuel_cap ? 100 * s.fuel / s.fuel_cap : 0;
      h += dr('Diesel', vol(s.fuel) + ' von ' + vol(s.fuel_cap) + ' (' + fmt(fp) + ' %)', s.fuel_warn ? 'bad' : '') + dbar(fp, fp < 15 ? '#ff4d6a' : '#3aa8ff');
      h += dr('Reichweite', distU(1000 * s.fuel_range));
      if (s.route_dist > 0) {
        var ok = s.fuel_range * 1000 > s.route_dist;
        h += dr('Bis zum Ziel', distU(s.route_dist)) + dr('Reicht der Tank?', ok ? 'JA' : 'NEIN – unterwegs tanken', ok ? 'good' : 'bad');
      }
      h += dr('Verbrauch', s.consumption ? (A ? fmt(235.215 / s.consumption, 1) + ' mpg' : fmt(s.consumption, 1) + ' l/100 km') : '–');
      if (s.adblue !== null && s.adblue !== undefined) h += dr('AdBlue', s.adblue + ' %', s.adblue < 15 ? 'bad' : '') + dbar(s.adblue, '#7fd3ff');
      h += dr('Kilometerstand', fmt(A ? s.odometer / 1.609344 : s.odometer) + du);
    } else if (detKey === 'schaden') {
      title = 'SCHADEN';
      h += '<div class="dsec">LKW</div>';
      for (k in s.wear || {}) h += dr(k.charAt(0).toUpperCase() + k.slice(1), s.wear[k] + ' %') + dbar(s.wear[k], wearColor(s.wear[k]));
      if (s.trailer_parts) {
        h += '<div class="dsec">ANHÄNGER</div>';
        for (k in s.trailer_parts) h += dr(k.charAt(0).toUpperCase() + k.slice(1), s.trailer_parts[k] + ' %') + dbar(s.trailer_parts[k], wearColor(s.trailer_parts[k]));
      }
      if (s.job) h += '<div class="dsec">LADUNG</div>' + dr('Ladungsschaden', s.cargo_damage + ' %', s.cargo_damage >= 5 ? 'bad' : '') + dbar(s.cargo_damage, wearColor(s.cargo_damage));
      h += '<div class="dsec">HINWEIS</div>' + dr('Ab etwa 10 % wird die Reparatur teurer, ab 25 % leidet die Leistung', '');
    } else if (detKey === 'lenkzeit') {
      title = 'LENKZEIT';
      h += dr('Spielzeit jetzt', clock(s.game_time));
      if (s.rest_min === null || s.rest_min === undefined) h += dr('Pause', 'keine Angabe (Müdigkeit aus?)');
      else {
        h += dr('Bis zur Pause', s.rest_min <= 0 ? 'ÜBERFÄLLIG' : hm(s.rest_min) + ' h', s.rest_min <= 0 ? 'bad' : s.rest_min < 60 ? 'warn' : '');
        h += dr('Pause spätestens', clock(s.game_time + Math.max(0, s.rest_min)));
        if (routeMin !== null) h += dr('Navi-Fahrzeit', hm(routeMin) + ' h') +
          dr('Ziel vor der Pause?', routeMin <= s.rest_min ? 'JA' : 'NEIN – vorher schlafen', routeMin <= s.rest_min ? 'good' : 'bad');
      }
    } else if (detKey === 'termin' || detKey === 'auftrag') {
      title = detKey === 'termin' ? 'LIEFERTERMIN' : 'AUFTRAG';
      if (!s.job) h += dr('Auftrag', 'keiner');
      else {
        h += dr('Fracht', esc(s.cargo || '–') + (s.cargo_t ? ' · ' + fmt(s.cargo_t, 1) + ' t' : ''));
        h += dr('Von', esc(s.src || '–')) + dr('Nach', esc(s.dst || '–'));
        if (s.market) h += dr('Art', esc(s.market));
        h += dr('Lohn', fmt(s.income) + euro + (s.planned_km ? ' · ' + fmt(s.income / s.planned_km, 1) + euro + '/km' : ''));
        if (s.planned_km) h += dr('Geplante Strecke', fmt(A ? s.planned_km / 1.609344 : s.planned_km) + du);
        h += dr('Liefertermin', s.due_abs ? clock(s.due_abs) : 'ohne Termin');
        if (s.deadline_min !== null && s.deadline_min !== undefined) {
          h += dr('Restzeit', s.deadline_min < 0 ? 'verpasst' : hm(s.deadline_min) + ' h', s.deadline_min < 0 ? 'bad' : '');
          if (routeMin !== null) h += dr('Navi-Fahrzeit', hm(routeMin) + ' h') +
            dr(s.late_min > 0 ? 'Verspätung' : 'Puffer', hm(Math.abs(s.late_min)) + ' h', s.late_min > 0 ? 'bad' : 'good');
        }
        if (s.route_dist > 0) h += dr('Restweg', distU(s.route_dist));
        h += dr('Ladungsschaden', s.cargo_damage + ' %', s.cargo_damage >= 5 ? 'bad' : '');
      }
      if (detKey === 'auftrag') {
        h += '<div class="dsec">MELDUNGEN</div>';
        var hs = (s.history || []).slice().reverse();
        h += hs.length ? hs.map(function (e) { return dr(esc(e.text), clock(e.game_time), e.kind === 'fine' || e.kind === 'cancelled' ? 'bad' : ''); }).join('')
                       : dr('noch keine seit dem Start von Nova', '');
      }
    } else if (detKey === 'bremsen') {
      title = 'BREMSEN';
      h += dr('Retarder', s.retarder_max ? (s.retarder ? 'Stufe ' + s.retarder + ' von ' + s.retarder_max : 'aus') : 'nicht verbaut', s.retarder ? 'good' : '');
      if (s.retarder_max) h += dbar(100 * (s.retarder || 0) / s.retarder_max, '#3df5c2');
      h += dr('Luftdruck', fmt(s.air_bar, 1) + ' bar', s.air_emergency ? 'bad' : s.air_warn ? 'warn' : '');
      if (s.air_emergency) h += dr('Notbremsung durch Luftdruck', 'AKTIV', 'bad');
      h += dr('Bremstemperatur', fmt(s.brake_c) + ' °C', s.brake_c > 300 ? 'bad' : s.brake_c > 200 ? 'warn' : '');
      h += dr('Handbremse', s.park_brake ? 'ANGEZOGEN' : 'gelöst', s.park_brake ? 'warn' : '');
      h += dr('Differentialsperre', yes(s.diff_lock));
    }
    $('tdetTitle').textContent = title;
    var body = $('tdetBody'), st = body.parentNode.scrollTop;
    body.innerHTML = h;
    body.parentNode.scrollTop = st;
  }
  var lastEvent = null, toastTimer = null;
  function toasts(ev) {
    var e = ev.length ? ev[ev.length - 1] : null;
    if (lastEvent === null) { lastEvent = e ? e.id : 0; return; }   // nach dem Öffnen keine alten Meldungen
    if (!e || e.id <= lastEvent) return;
    lastEvent = e.id;
    var el = $('toast'); el.textContent = e.text; el.className = e.kind; el.style.display = 'block';
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { el.style.display = 'none'; }, 10000);
  }
  function truckLoop() {
    req('GET', '/phone/tablet/truck', null, 3000, function (err, j) {
      renderTruck(err ? null : j);
      setTimeout(truckLoop, (view === 'truck' || view === 'navi') && j && j.connected ? 250 : 2000);
    });
  }

  // ---------- Navi-Karte: Kacheln aus den eigenen Spieldateien (ts-map), sonst nur die gefahrene Strecke ----------
  var canvas = $('map'), ctx = canvas.getContext ? canvas.getContext('2d') : null;
  var zoom = null, follow = true, panX = 0, panY = 0, tiles = {}, tileCount = 0, heading = 0;
  function mapInfo() { return T && T.map && T.map.ok ? T.map : null; }
  function w2p(info, x, z, zl) {      // Spielkoordinaten -> Pixel der Gesamtkarte bei Zoomstufe zl
    var w = Math.pow(2, zl) * 256;
    return [(x - info.x1) * w / (info.x2 - info.x1), (z - info.y1) * w / (info.y2 - info.y1)];
  }
  function tile(game, z, x, y) {
    var k = game + '/' + z + '/' + x + '/' + y, t = tiles[k];
    if (!t) {
      t = tiles[k] = new Image();
      t.onload = function () { t.ok = true; drawMap(); };
      t.onerror = function () { t.bad = true; };
      t.src = '/phone/tablet/map/' + k + '.png?t=' + encodeURIComponent(token);
      if (++tileCount > 400) { tiles = {}; tileCount = 0; }   // Speicher des alten Tablets schonen
    }
    return t.ok ? t : null;
  }
  function drawMap() {
    if (!ctx || view !== 'navi') return;
    // gestochen scharf auf hochauflösenden Displays: Zeichenfläche in echten Bildschirmpixeln
    var W = canvas.clientWidth, H = canvas.clientHeight, dpr = Math.min(window.devicePixelRatio || 1, 3);
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
      canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.imageSmoothingEnabled = true; if ('imageSmoothingQuality' in ctx) ctx.imageSmoothingQuality = 'high';
    ctx.fillStyle = '#0b1020'; ctx.fillRect(0, 0, W, H);
    if (!T) { $('mapMsg').textContent = 'Warte auf Euro Truck Simulator …'; return; }
    var info = mapInfo();
    // ohne Karte: eigenes Raster, 1 Pixel = scale Meter
    if (!info) info = { x1: T.x - 32768, x2: T.x + 32768, y1: T.z - 32768, y2: T.z + 32768, maxZoom: 9, minZoom: 0, none: true };
    // Kacheln eine Stufe feiner laden, als angezeigt wird, wenn das Display mehr Pixel hat (dpr 2 -> +1)
    var extra = Math.max(0, Math.round(Math.log(dpr) / Math.LN2));
    var maxZ = info.maxZoom + 1;
    if (zoom === null) zoom = Math.max(info.minZoom || 0, info.none ? 8 : info.maxZoom - extra);
    zoom = Math.max(info.minZoom || 0, Math.min(maxZ, zoom));
    var tz = Math.min(zoom + extra, info.maxZoom), sc = Math.pow(2, zoom - tz), ts = 256 * sc;
    var c = w2p(info, T.x, T.z, zoom);
    if (follow) { panX = 0; panY = 0; }
    var ox = c[0] + panX - W / 2, oy = c[1] + panY - H / 2;   // Pixel der Gesamtkarte oben links im Bild
    if (!info.none) {
      var n = Math.pow(2, tz), x0 = Math.floor(ox / ts), y0 = Math.floor(oy / ts), x1 = Math.floor((ox + W) / ts), y1 = Math.floor((oy + H) / ts);
      for (var tx = Math.max(0, x0); tx <= Math.min(n - 1, x1); tx++)
        for (var ty = Math.max(0, y0); ty <= Math.min(n - 1, y1); ty++) {
          var im = tile(T.map.game, tz, tx, ty);
          if (im) ctx.drawImage(im, Math.round(tx * ts - ox), Math.round(ty * ts - oy), Math.ceil(ts), Math.ceil(ts));
        }
      $('mapMsg').textContent = T.map && T.map.dest_missing
        ? 'Ziel nicht auf der Karte: Städteliste fehlt (ts-map: „Generate City List“ anhaken, dann karte nochmal)' : '';
    } else {
      ctx.strokeStyle = '#16213d'; ctx.lineWidth = 1;
      var g = 256; for (var gx = -((ox % g) + g) % g; gx < W; gx += g) { ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, H); ctx.stroke(); }
      for (var gy = -((oy % g) + g) % g; gy < H; gy += g) { ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(W, gy); ctx.stroke(); }
      $('mapMsg').textContent = 'Straßenkarte noch nicht erzeugt (python tablet/nova_tablet.py karte) – gezeigt wird die gefahrene Strecke';
    }
    // gefahrene Strecke
    if (trail.length > 1) {
      ctx.strokeStyle = '#3aa8ff'; ctx.lineWidth = 5; ctx.lineJoin = 'round'; ctx.beginPath();
      for (var i = 0; i < trail.length; i++) {
        var p = w2p(info, trail[i].x, trail[i].z, zoom);
        if (i) ctx.lineTo(p[0] - ox, p[1] - oy); else ctx.moveTo(p[0] - ox, p[1] - oy);
      }
      var cur = w2p(info, T.x, T.z, zoom); ctx.lineTo(cur[0] - ox, cur[1] - oy); ctx.stroke();
    }
    // Ziel des Auftrags: Markierung, gestrichelte Linie dorthin, Pfeil am Rand, wenn es außerhalb liegt
    var dest = !info.none && T.map && T.map.dest;
    if (dest) {
      var dp = w2p(info, dest.x, dest.z, zoom), lp = w2p(info, T.x, T.z, zoom);
      var dx = dp[0] - ox, dy = dp[1] - oy, lx = lp[0] - ox, ly = lp[1] - oy;
      if (ctx.setLineDash) ctx.setLineDash([12, 10]);
      ctx.strokeStyle = 'rgba(255,196,64,.85)'; ctx.lineWidth = 3;
      ctx.beginPath(); ctx.moveTo(lx, ly); ctx.lineTo(dx, dy); ctx.stroke();
      if (ctx.setLineDash) ctx.setLineDash([]);
      var m = 34, inside = dx > m && dx < W - m && dy > m + 90 && dy < H - m;
      if (inside) {
        ctx.fillStyle = '#ffc440'; ctx.strokeStyle = '#02030a'; ctx.lineWidth = 3;
        ctx.beginPath(); ctx.arc(dx, dy - 22, 13, Math.PI * 0.85, Math.PI * 0.15, false); ctx.lineTo(dx, dy); ctx.closePath();
        ctx.fill(); ctx.stroke();
        ctx.fillStyle = '#02030a'; ctx.beginPath(); ctx.arc(dx, dy - 22, 5, 0, 7); ctx.fill();
        mapLabel(dest.name, dx + 18, dy - 22);
      } else {
        // Pfeil am Bildrand in Richtung Ziel
        var ang = Math.atan2(dy - ly, dx - lx), cx = W / 2, cy = (H + 90) / 2;
        var rx = (W / 2 - m), ry = ((H - 90) / 2 - m), k = Math.min(Math.abs(rx / Math.cos(ang) || 1e9), Math.abs(ry / Math.sin(ang) || 1e9));
        var ex = cx + Math.cos(ang) * k, ey = cy + Math.sin(ang) * k;
        ctx.save(); ctx.translate(ex, ey); ctx.rotate(ang);
        ctx.fillStyle = '#ffc440'; ctx.strokeStyle = '#02030a'; ctx.lineWidth = 3;
        ctx.beginPath(); ctx.moveTo(18, 0); ctx.lineTo(-12, -13); ctx.lineTo(-6, 0); ctx.lineTo(-12, 13); ctx.closePath();
        ctx.fill(); ctx.stroke(); ctx.restore();
        var tx2 = ex - Math.cos(ang) * 40, ty2 = ey - Math.sin(ang) * 30;
        mapLabel(dest.name, Math.max(8, Math.min(W - 200, tx2 - 40)), ty2, true);
      }
    }
    // Lkw als Pfeil: Richtung aus der Bewegung (verlässlich), im Stand die letzte bekannte
    if (trail.length > 1 && T.speed > 4) {
      var a = trail[trail.length - 2], b = { x: T.x, z: T.z };
      if (Math.abs(b.x - a.x) + Math.abs(b.z - a.z) > 3) heading = Math.atan2(b.x - a.x, -(b.z - a.z));
    }
    var pc = w2p(info, T.x, T.z, zoom);
    ctx.save(); ctx.translate(pc[0] - ox, pc[1] - oy); ctx.rotate(heading);
    ctx.fillStyle = '#3affc8'; ctx.strokeStyle = '#02030a'; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(0, -20); ctx.lineTo(14, 16); ctx.lineTo(0, 8); ctx.lineTo(-14, 16); ctx.closePath();
    ctx.fill(); ctx.stroke(); ctx.restore();
  }
  function mapLabel(text, x, y, small) {
    if (!text) return;
    ctx.font = (small ? '600 15px' : '600 18px') + ' sans-serif';
    var w = ctx.measureText(text).width + 14;
    ctx.fillStyle = 'rgba(2,3,10,.82)'; ctx.fillRect(x, y - 13, w, 26);
    ctx.fillStyle = '#ffc440'; ctx.textBaseline = 'middle'; ctx.fillText(text, x + 7, y);
  }
  $('mZoomIn').onclick = function () { zoom = (zoom || 0) + 1; panX *= 2; panY *= 2; drawMap(); };
  $('mZoomOut').onclick = function () { zoom = (zoom || 1) - 1; panX /= 2; panY /= 2; drawMap(); };
  $('mFollow').onclick = function () { follow = true; $('mFollow').className = 'on'; drawMap(); };
  // verschieben mit dem Finger (dann folgt die Karte nicht mehr, bis ◎ gedrückt wird)
  var drag = null;
  function pt(e) { var t = e.touches ? e.touches[0] : e; return { x: t.clientX, y: t.clientY }; }
  function dragStart(e) { drag = pt(e); }
  function dragMove(e) {
    if (!drag) return; var p = pt(e);
    panX -= p.x - drag.x; panY -= p.y - drag.y; drag = p;
    follow = false; $('mFollow').className = ''; drawMap();
    if (e.preventDefault) e.preventDefault();
  }
  function dragEnd() { drag = null; }
  canvas.addEventListener('touchstart', dragStart, false); canvas.addEventListener('touchmove', dragMove, false);
  canvas.addEventListener('touchend', dragEnd, false); canvas.addEventListener('mousedown', dragStart, false);
  window.addEventListener('mousemove', dragMove, false); window.addEventListener('mouseup', dragEnd, false);
  window.addEventListener('resize', drawMap, false);
  truckLoop();

  if (window.NovaDemo) { demoWhy = OFFLINE ? 'Kein PC verbunden' : 'Keine Daten von Train Sim World'; demoRun(); }
  req('GET', '/phone/tablet/ping', null, 5000, function (err, j) {
    if (!err && j) { after = j.seq; document.title = (j.name || 'Nova') + ' Tablet'; }
    listen();
  });
  if (OFFLINE) {                                   // ohne PC: nur der Fahrplan
    var tabs = ['tabNova', 'tabZug', 'tabTruck', 'tabNavi'];
    for (var ti = 0; ti < tabs.length; ti++) $(tabs[ti]).style.display = 'none';
    show('plan');
    render(null);
    setStatus('');
  } else show('nova');
})();
