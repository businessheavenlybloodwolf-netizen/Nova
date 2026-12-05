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
  if (!token) { $('unpaired').style.display = 'block'; return; }

  function req(method, path, body, timeout, cb) {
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
  function show(v, manual) {
    view = v;
    $('nova').className = 'view' + (v === 'nova' ? ' on' : '');
    $('train').className = 'view' + (v === 'train' ? ' on' : '');
    $('ctrl').className = 'view' + (v === 'ctrl' ? ' on' : '');
    $('tabNova').className = v === 'nova' ? 'on' : '';
    $('tabTrain').className = v === 'train' ? 'on' : '';
    $('tabCtrl').className = v === 'ctrl' ? 'on' : '';
    $('fab').style.display = v === 'nova' || !SR ? 'none' : '';
    if (manual) manualUntil = Date.now() + 60000;   // von Hand gewählt: 1 Minute nicht automatisch umschalten
  }
  $('tabNova').onclick = function () { show('nova', true); };
  $('tabTrain').onclick = function () { show('train', true); };
  $('tabCtrl').onclick = function () { show('ctrl', true); };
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
  function listen() {
    req('GET', '/phone/tablet/events?after=' + after + '&wait=20', null, 28000, function (err, j) {
      if (err || !j) { setTimeout(listen, 2000); return; }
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
  if (SR) { $('mic').style.display = ''; $('mic').onclick = listenVoice; $('fab').onclick = listenVoice; }

  // ---------- Steuern: Hebel per Touch ----------
  var sendT = {}, lastSent = {};
  function setControl(kind, value) {
    sendT.lastTouch = Date.now();
    clearTimeout(sendT[kind]);
    sendT[kind] = setTimeout(function () {             // beim Schieben höchstens ~6x pro Sekunde senden
      if (lastSent[kind] === value) return;
      lastSent[kind] = value;
      req('POST', '/phone/tablet/tsw/set', { control: kind, value: value }, 4000, function (err, j) {
        $('ctrlMsg').textContent = err ? 'Keine Verbindung' : j && !j.ok ? j.error : '';
      });
    }, 150);
  }
  function slider(id, kind, label) {
    var el = $(id), out = $(id + 'V');
    function upd() { out.textContent = el.value + ' %'; setControl(kind, el.value / 100); }
    el.oninput = upd; el.onchange = upd;
    return function (v) { el.value = v; out.textContent = v + ' %'; };
  }
  var setPowerUI = slider('sPower', 'power'), setBrakeUI = slider('sBrake', 'brake');
  function revBtn(id, v) { $(id).onclick = function () { lastSent.reverser = null; setControl('reverser', v); }; }
  revBtn('rFwd', 1); revBtn('rNeu', 0); revBtn('rBack', -1);
  $('bRelease').onclick = function () { setBrakeUI(0); lastSent.brake = null; setControl('brake', 0); };
  $('bEmerg').onclick = function () { setPowerUI(0); setBrakeUI(100); lastSent.power = lastSent.brake = null;
    setControl('power', 0); setTimeout(function () { setControl('brake', 1); }, 160); };
  $('coachOn').onclick = function () {
    req('POST', '/phone/tablet/coach', { on: $('coachOn').className !== 'on' }, 4000, function (err, j) { if (j) coachUI(j); });
  };
  $('coachReset').onclick = function () { req('POST', '/phone/tablet/coach', { reset: true }, 4000, function (err, j) { if (j) coachUI(j); }); };
  function coachUI(c) {
    if (!c) return;
    $('coachOn').className = c.on ? 'on' : '';
    $('coachOn').textContent = c.on ? 'Beifahrer: AN' : 'Beifahrer: AUS';
    $('score').textContent = c.score;
    $('scoreInfo').textContent = c.dist_km + ' km · ' + c.over_s + ' s zu schnell · ' + c.harsh + 'x ruppig gebremst';
  }

  // ---------- Fahrpult (Train Sim World) ----------
  var lastDrive = 0, wasDriving = false, beepCtx = null, lastBeep = 0;
  function fmt(v, d) { return v === null || v === undefined || isNaN(v) ? '–' : (+v).toFixed(d || 0); }
  function pct(v) { // Hebel 0..1 oder -1..1 bzw. 0..100
    if (v === null || v === undefined) return 0;
    v = Math.abs(v); if (v <= 1.0001) v *= 100;
    return Math.max(0, Math.min(100, v));
  }
  function beep() {
    var now = Date.now(); if (now - lastBeep < 2500) return; lastBeep = now;
    try {
      var C = window.AudioContext || window.webkitAudioContext; if (!C) return;
      beepCtx = beepCtx || new C();
      var o = beepCtx.createOscillator(), g = beepCtx.createGain();
      o.frequency.value = 880; g.gain.value = 0.15; o.connect(g); g.connect(beepCtx.destination);
      (o.start || o.noteOn).call(o, 0); (o.stop || o.noteOff).call(o, beepCtx.currentTime + 0.25);
    } catch (e) {}
  }
  function render(s) {
    var driving = s && s.driving;
    if (driving) lastDrive = Date.now();
    // automatisch umschalten: Zug fährt -> Fahrpult; 10 s keine Fahrdaten -> zurück zu Nova
    if (Date.now() > manualUntil) {
      if (driving && view === 'nova') show('train');
      else if (!driving && view !== 'nova' && wasDriving && Date.now() - lastDrive > 10000) show('nova');
    }
    if (driving) wasDriving = true; else if (Date.now() - lastDrive > 10000) wasDriving = false;
    $('dash').style.display = driving ? 'block' : 'none';
    $('tswMsg').style.display = driving ? 'none' : 'block';
    if (!driving) {
      $('tswMsg').textContent = (s && s.error) || 'Warte auf Train Sim World …';
      document.body.className = '';
      return;
    }
    coachUI(s.coach);
    $('cSpeed').textContent = fmt(s.speed);
    $('cLimit').textContent = fmt(s.limit);
    if (Date.now() - (sendT.lastTouch || 0) > 1500) {   // Schieber dem Spiel nachführen, wenn gerade keiner schiebt
      if (s.power !== null && s.power !== undefined) setPowerUI(Math.round(pct(s.power)));
      if (s.brake !== null && s.brake !== undefined) setBrakeUI(Math.round(pct(s.brake)));
    }
    var over = s.limit && s.speed > s.limit + 2;
    $('speed').textContent = fmt(s.speed);
    $('speed').className = over ? 'over' : '';
    document.body.className = over ? 'overspeed' : '';
    if (over) beep();
    $('limit').textContent = fmt(s.limit);
    $('nextLimit').textContent = fmt(s.next_limit);
    $('nextDist').textContent = s.next_limit_dist ? 'IN ' + (s.next_limit_dist >= 1000 ? fmt(s.next_limit_dist / 1000, 1) + ' KM' : fmt(s.next_limit_dist) + ' M') : ' ';
    $('power').textContent = s.power === null || s.power === undefined ? '–' : fmt(pct(s.power)) + ' %';
    $('powerM').firstChild.style.width = pct(s.power) + '%';
    $('brake').textContent = s.brake === null || s.brake === undefined ? '–' : fmt(pct(s.brake)) + ' %';
    $('brakeM').firstChild.style.width = pct(s.brake) + '%';
    var r = s.reverser;
    $('rev').textContent = r === null || r === undefined ? '–' : r > 0.1 ? 'VOR' : r < -0.1 ? 'ZURÜCK' : 'NEUTRAL';
    $('sig').textContent = s.signal ? String(s.signal).replace(/_/g, ' ').substr(0, 14) : '–';
    $('sigDist').textContent = s.signal_dist ? fmt(s.signal_dist) + ' M' : ' ';
    $('grad').textContent = fmt(s.gradient, 1);
    $('clock').textContent = s.time ? String(s.time).replace(/^.*T/, '').substr(0, 5) : ' ';
  }
  function tswLoop() {
    req('GET', '/phone/tablet/tsw', null, 3000, function (err, j) {
      if (err) setStatus(err === 'timeout' || err === 'offline' ? 'Keine Verbindung – USB-Kabel prüfen' : ''); else setStatus('');
      render(err ? null : j);
      // im Fahrpult schnell (4x/s), sonst nur gelegentlich schauen, ob ein Zug losfährt
      setTimeout(tswLoop, view !== 'nova' && j && j.driving ? 250 : 2000);
    });
  }
  tswLoop();
  req('GET', '/phone/tablet/ping', null, 5000, function (err, j) {
    if (!err && j) { after = j.seq; document.title = (j.name || 'Nova') + ' Tablet'; }
    listen();
  });
  show('nova');
})();
