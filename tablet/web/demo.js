/* Nova Tablet – Demo-Fahrt für den Fahrplan (ES5).
 * Läuft, wenn gerade keine Zugdaten kommen oder das Tablet nicht mit dem PC verbunden ist.
 * Strecke: Leipzig Hbf – Wurzen – Oschatz – Riesa (Leipzig–Dresdner Bahn), gefahren wie ein RE.
 * Kilometer, Geschwindigkeiten, Signale und Steigungen sind vereinfacht. Liefert dieselbe Form
 * wie /phone/tablet/tsw, damit der Fahrplan unverändert darauf zeichnet. */
(function () {
  'use strict';
  // Halteplätze (m ab Leipzig Hbf); halt = Haltezeit in s, 0 = Durchfahrt
  var STATIONS = [
    { name: 'Leipzig Hbf', at: 0, track: '19', len: 400, kind: 'bf', halt: 45 },
    { name: 'Leipzig-Engelsdorf', at: 6200, track: '2', len: 170, kind: '', halt: 0 },
    { name: 'Borsdorf (Sachs)', at: 10400, track: '3', len: 210, kind: 'bf', halt: 0 },
    { name: 'Machern (Sachs)', at: 17100, track: '2', len: 170, kind: '', halt: 0 },
    { name: 'Wurzen', at: 25600, track: '2', len: 280, kind: 'bf', halt: 50 },
    { name: 'Dahlen (Sachs)', at: 40800, track: '1', len: 180, kind: 'bf', halt: 0 },
    { name: 'Oschatz', at: 50300, track: '2', len: 260, kind: 'bf', halt: 50 },
    { name: 'Riesa', at: 65600, track: '3', len: 330, kind: 'bf', halt: 90 }
  ];
  // Geschwindigkeit ab Position (km/h); la = Langsamfahrstelle (Baustelle, frei erfunden für die Demo)
  var LIMITS = [
    { at: 0, kmh: 40 }, { at: 1200, kmh: 80 }, { at: 3000, kmh: 120 }, { at: 5000, kmh: 160 },
    { at: 23600, kmh: 120 }, { at: 24600, kmh: 100 }, { at: 26200, kmh: 140 }, { at: 28500, kmh: 160 },
    { at: 33000, kmh: 70, la: true, len: 900 }, { at: 33900, kmh: 160, laEnd: true },
    { at: 49000, kmh: 120 }, { at: 51000, kmh: 160 },
    { at: 63500, kmh: 120 }, { at: 64600, kmh: 80 }
  ];
  var GRADES = [
    { at: 8000, pm: 3, len: 1800 }, { at: 21000, pm: -4, len: 2500 }, { at: 36000, pm: 5, len: 2200 },
    { at: 44000, pm: -3, len: 3000 }, { at: 57000, pm: 4, len: 1600 }, { at: 60500, pm: -5, len: 2400 }
  ];
  var SIGNALS = [];
  (function () {                                    // Ausfahrsignal hinter jedem Halteplatz, dazwischen Blocksignale
    var p, i;
    for (i = 0; i < STATIONS.length - 1; i++) SIGNALS.push({ at: STATIONS[i].at + 120, exit: i });
    for (p = 2500; p < 65000; p += 2600) {
      var near = false;
      for (i = 0; i < STATIONS.length; i++) if (Math.abs(STATIONS[i].at - p) < 900) near = true;
      if (!near) SIGNALS.push({ at: p });
    }
    SIGNALS.sort(function (a, b) { return a.at - b.at; });
  })();
  var END = STATIONS[STATIONS.length - 1].at, VMAX = 160, ACC = 0.45, DEC = 0.6;

  var S;
  function reset() {
    S = { pos: 0, v: 0, t: 0, dwell: STATIONS[0].halt, arr: { 0: 0 }, thru: {}, clock0: null };
    var d = new Date();
    S.clock0 = d.getHours() * 3600 + d.getMinutes() * 60 + d.getSeconds() - 30;
  }
  reset();

  function limitAt(p) {
    var k = LIMITS[0].kmh, i;
    for (i = 0; i < LIMITS.length; i++) if (LIMITS[i].at <= p) k = LIMITS[i].kmh;
    return k;
  }
  function hms(sec) {
    sec = ((Math.round(sec) % 86400) + 86400) % 86400;
    var h = Math.floor(sec / 3600), m = Math.floor(sec / 60) % 60, s = sec % 60;
    return (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
  }
  function nextHalt() {
    for (var i = 0; i < STATIONS.length; i++) if (STATIONS[i].halt && STATIONS[i].at > S.pos + 1 && !S.arr[i]) return i;
    return -1;
  }
  // höchste erlaubte Geschwindigkeit jetzt, damit alle kommenden Ziele mit DEC erreichbar bleiben
  function allowed() {
    var a = limitAt(S.pos) / 3.6, i, d, vt;
    for (i = 0; i < LIMITS.length; i++) {
      d = LIMITS[i].at - S.pos;
      if (d > 0 && d < 6000) { vt = LIMITS[i].kmh / 3.6; a = Math.min(a, Math.sqrt(vt * vt + 2 * DEC * Math.max(0, d - 60))); }
    }
    var h = nextHalt();
    if (h >= 0) { d = STATIONS[h].at - S.pos; a = Math.min(a, Math.sqrt(2 * DEC * Math.max(0, d - 2))); }
    return a;
  }

  function step(dt) {
    dt = Math.min(Math.max(dt, 0), 1);
    S.t += dt;
    if (S.dwell > 0) {                                // steht am Bahnsteig
      S.dwell -= dt;
      if (S.dwell <= 0 && S.pos >= END - 5) reset();  // in Riesa angekommen: von vorn
      return;
    }
    var al = allowed(), want = Math.min(al, limitAt(S.pos) / 3.6 * 0.98, VMAX / 3.6);
    if (S.v > al + 0.3) S.v = Math.max(0, S.v - DEC * 1.2 * dt);
    else if (S.v < want - 0.5) S.v = Math.min(want, S.v + ACC * Math.max(0.25, 1 - S.v / 60) * dt);
    else S.v = Math.max(0, Math.min(want, S.v - 0.02 * dt));
    var p0 = S.pos;
    S.pos += S.v * dt;
    for (var k = 0; k < STATIONS.length; k++)
      if (!STATIONS[k].halt && p0 < STATIONS[k].at && S.pos >= STATIONS[k].at) S.thru[k] = S.t;
    var h = nextHalt();
    if (h >= 0 && STATIONS[h].at - S.pos < 3 && S.v < 1.5) {   // am Halteplatz angekommen
      S.pos = STATIONS[h].at; S.v = 0; S.arr[h] = S.t; S.dwell = STATIONS[h].halt;
    }
    if (S.v < 0.3 && S.dwell <= 0 && h >= 0 && STATIONS[h].at - S.pos >= 3) S.v = 0.5;   // nie hängen bleiben
  }

  function signalAspect(sg) {
    if (sg.exit !== undefined && S.dwell > 8 && Math.abs(STATIONS[sg.exit].at - S.pos) < 5) return 'Stop';
    if (sg.exit !== undefined && S.dwell > 0 && Math.abs(STATIONS[sg.exit].at - S.pos) < 5) return 'Clear';
    var h = nextHalt();
    if (h >= 0 && STATIONS[h].at > sg.at && STATIONS[h].at - sg.at < 1600) return 'Approach';
    return 'Clear';
  }
  function mustBrake(it, v) {
    var target;
    if (it.type === 'signal' && /stop/i.test(it.aspect)) target = 0;
    else if (it.type === 'limit') target = it.kmh / 3.6;
    else return false;
    if (v <= target) return false;
    return it.dist <= (v * v - target * target) / (2 * DEC) + 4 * v;
  }

  function state() {
    var items = [], i, d, st, clock = S.clock0 + S.t, prev = limitAt(S.pos);
    for (i = 0; i < STATIONS.length; i++) {
      st = STATIONS[i]; d = st.at - S.pos;
      var here = S.dwell > 0 && Math.abs(d) < 5;
      if ((d > 5 || here) && d < 30000)
        items.push({ type: 'stop', name: st.name, track: st.track, len: st.len, kind: st.kind, dist: Math.max(0, d), at: st.at });
    }
    for (i = 0; i < LIMITS.length; i++) {
      d = LIMITS[i].at - S.pos;
      if (d > 0 && d < 30000) {
        var it = { type: 'limit', kmh: LIMITS[i].kmh, dist: d, prev: prev, temp: !!LIMITS[i].la, at: LIMITS[i].at };
        if (LIMITS[i].la) { it.slow = true; it.slow_len = LIMITS[i].len; }
        if (LIMITS[i].laEnd) it.slow_end = true;
        items.push(it); prev = LIMITS[i].kmh;
      }
    }
    for (i = 0; i < SIGNALS.length; i++) {
      d = SIGNALS[i].at - S.pos;
      if (d > 0 && d < 12000) { items.push({ type: 'signal', aspect: signalAspect(SIGNALS[i]), dist: d, permissive: false, at: SIGNALS[i].at }); }
    }
    for (i = 0; i < GRADES.length; i++) {
      d = GRADES[i].at - S.pos;
      if (d > 0 && d < 20000) items.push({ type: 'grade', permille: GRADES[i].pm, dist: d, len: GRADES[i].len, at: GRADES[i].at });
    }
    items.sort(function (a, b) { return a.dist - b.dist; });
    var lim = Math.max(limitAt(S.pos), 30), pos = 0, t = 0;
    for (i = 0; i < items.length; i++) {
      it = items[i];
      t += Math.max(0, it.dist - pos) / (lim * 0.85 / 3.6);
      pos = Math.max(pos, it.dist);
      it.eta_s = Math.round(t);
      it.km = Math.round(it.at / 10) / 100;
      if (it.type === 'limit') lim = Math.max(it.kmh, 30);
      if (mustBrake(it, S.v)) it.brake = true;
    }
    // vorbeigefahrene Stationen (mit Ankunft/Abfahrt bei Halt, Uhrzeit der Durchfahrt sonst)
    var passed = [];
    for (i = 0; i < STATIONS.length; i++) {
      st = STATIONS[i];
      var stopped = S.arr[i] !== undefined, here2 = S.dwell > 0 && Math.abs(st.at - S.pos) < 5;
      if (here2 || (stopped ? S.pos <= st.at + 5 && S.dwell > 0 : S.thru[i] === undefined)) continue;
      passed.push({ name: st.name, track: st.track, km: Math.round(st.at / 10) / 100, halt: stopped,
                    arr: stopped ? hms(S.clock0 + S.arr[i]).substr(0, 5) : '',
                    dep: hms(S.clock0 + (stopped ? S.arr[i] + st.halt : S.thru[i])).substr(0, 5),
                    halt_s: stopped ? st.halt : null, delay_s: null });
    }
    var lim0 = limitAt(S.pos), nl = null;
    for (i = 0; i < items.length; i++) if (items[i].type === 'limit') { nl = items[i]; break; }
    var time = '2026-01-01T' + hms(clock), at = null;
    for (i = 0; i < items.length; i++)
      if (items[i].type === 'stop' && items[i].dist <= items[i].len + 20) { at = { name: items[i].name, track: items[i].track, kind: items[i].kind }; break; }
    return {
      connected: false, driving: false, demo: true, game: 'Demo', speed: S.v * 3.6, limit: lim0,
      next_limit: nl ? nl.kmh : null, next_limit_dist: nl ? nl.dist : null, gradient: 0, time: time, sun_alt: 20,
      route: { odo_km: Math.round(S.pos / 10) / 100, ahead: items.slice(0, 30), passed: passed.slice(-10), time: time, vmax: VMAX, at: at }
    };
  }

  var last = 0;
  window.NovaDemo = {
    tick: function () {
      var now = Date.now();
      step(last ? (now - last) / 1000 : 0);
      last = now;
      return state();
    },
    pause: function () { last = 0; },
    reset: reset,
    _step: step, _state: state
  };
})();
