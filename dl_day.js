// Ritardi di TUTTI i treni di un giorno, dal registro dei ritardi d'Europa (log/index.js, D1 «dl:<paese>:<ora>») unito all'orario del giorno.
// Per ogni corsa dell'orario: il ritardo all'arrivo = l'ultimo ritardo comunicato prima dell'arrivo (il registro legge ogni paese ogni ~7 minuti,
// quindi la precisione è di qualche minuto). Sostituisce la stima dalle istantanee orarie nella pagina /stats («Da quando contiamo»).
//   node tools/dl_day.js [AAAAMMGG] [--upload] [--dir cartella]   (giorno predefinito: ieri a Zurigo; serve SOCIAL_CRON_KEY per leggere il registro e caricare)
//   --dir = file già scaricati (reg-<cc>.txt nel formato di /api/social/dl/<cc>/day/<giorno>, tt-<cc>.json): per provare senza rete.
// Risultato in D1 «tt:dlday» (PUT /api/live/tt/dlday, letto da js/stats.js con GET /api/live/tt/dlday):
//   { v: 1, upd, days: { AAAAMMGG: { cc: [corse, con ritardo, soppresse, <2, 2–5, >5, ≤1, ≤3, ≤5, ≤15, minuti di ritardo sommati] } }, top: { AAAAMMGG: [[cc, treno, destinazione, minuti]] } }
// Svizzera: dal registro degli arrivi del cronometro (rta:, ogni 2 minuti: ultimo stato di ogni corsa quando esce dal feed), battelli esclusi.
// Grecia ed Estonia: solo la posizione GPS → ritardo stimato dalla posizione sulla linea retta tra le fermate (come js/<paese>-data.js, gpsDelay).
// Norvegia: Vy e Go-Ahead per numero del treno e giorno (registro «DatedServiceJourney:<numero>_…_AA-MM-GG», orario «ServiceJourney:<numero>_…»), Flytoget per codice.
// Una copia identica sta nel repository pubblico trainGB (workflow dl-day.yml): se cambia, ricopiarla.
const fs = require('fs'), path = require('path');
const SITE = process.env.SITE || 'https://railpulse.ch', KEY = process.env.SOCIAL_CRON_KEY || '';
const CC = ['ch', 'de', 'fr', 'it', 'es', 'nl', 'be', 'lu', 'pl', 'cz', 'sk', 'hu', 'si', 'ro', 'bg', 'pt', 'dk', 'se', 'fi', 'no', 'uk', 'ie', 'lv', 'gr', 'ee', 'at', 'hr'];   // Austria dal 24.11.2026 (partenze di Scotty di ÖBB per tutti i treni, worker/at.js), Croazia dal 24.11.2026 (feed HŽPP)
const GPS = { gr: 1, ee: 1 };
const KEEP_DAYS = 120;
// chiave del treno per la pagina /train (partenza | HHMM locale | arrivo): js/trn.js nel sito, trn.js accanto a questo file in trainGB
let TRN = null; try { TRN = require('../js/trn.js'); } catch (e) { try { TRN = require('./trn.js'); } catch (e2) { /* senza: i ritardi più grandi restano senza link */ } }
const keyOf = (cc, r) => { if (!TRN) return ''; const ids = []; for (let i = 4; i + 2 < r.length; i += 3) ids.push(r[i]); return ids.length < 2 ? '' : TRN.key(ids[0], TRN.hm(cc, (r[3] + r[6]) * 1000), ids[ids.length - 1]); };
const TZ = { fi: 'Europe/Helsinki', se: 'Europe/Stockholm' };

// registro: «@AAAAMMGGHH» poi righe «secondi<TAB>codice<TAB>valore» → Map codice → [[ms, valore | null (= sparito)], …] in ordine di tempo
function parseReg(text) {
  const m = new Map(); let h0 = 0;
  for (const l of text.split('\n')) {
    if (!l) continue;
    if (l[0] === '@') { const s = l.slice(1); h0 = Date.UTC(+s.slice(0, 4), +s.slice(4, 6) - 1, +s.slice(6, 8), +s.slice(8, 10)); continue; }
    const a = l.indexOf('\t'), b = l.indexOf('\t', a + 1); if (a < 0 || b < 0) continue;
    const k = l.slice(a + 1, b), raw = l.slice(b + 1); let v = null;
    if (raw !== '-') { try { v = JSON.parse(raw); } catch (e) { continue; } }
    (m.get(k) || m.set(k, []).get(k)).push([h0 + +l.slice(0, a) * 1000, v]);
  }
  for (const ev of m.values()) ev.sort((x, y) => x[0] - y[0]);
  // Norvegia: anche per numero del treno e giorno d'esercizio (vedi keysOf)
  for (const [k, ev] of [...m]) { const n = /^(\w+):DatedServiceJourney:(\d+)_.*_(\d\d)-(\d\d)-(\d\d)$/.exec(k); if (n) m.set('n:' + n[1] + '|' + n[2] + '|20' + n[3] + n[4] + n[5], ev); }
  return m;
}
const dateIn = (ms, tz) => new Date(ms).toLocaleDateString('sv-SE', { timeZone: tz });
// codici con cui il registro conosce la corsa (le stesse regole dei moduli dati delle pagine: js/<paese>-data.js)
/*PZ*/
// Treni a pezzi nello STESSO orario (dal 24.12.2026). L'orario ceco, austriaco, danese e croato tiene un treno in più corse dove cambia categoria o gestore
// («Sp 1590» + «Os 1590» a Rakovník, «S 4700» + «R 4700» a Fehring, il 5163 danese a Varde): ~1300 coppie al giorno. pzRows le riunisce in UNA riga, dalla
// prima partenza all'ultimo arrivo (codice ed etichetta del primo pezzo, destinazione dell'ultimo); la riga porta i suoi pezzi in «pz» = [{ r: riga del
// pezzo, i: indice nella riga unita della sua prima fermata }], perché i ritardi si abbinano ancora pezzo per pezzo (ogni pezzo ha il suo codice nei feed).
// Stessa regola del pianificatore (regola d di js/route.js): stesso numero di almeno 3 cifre, B parte dalla stazione in cui A finisce entro 20 minuti, B
// non ferma dove A ha già fermato, e nelle tre ore attorno in quella stazione con quel numero c'è una sola corsa che arriva e una sola che parte.
// Questo blocco è copiato IDENTICO in tools/dl_day.js (storico e statistiche) e nei moduli js/cz-data.js, js/dk-data.js, js/hr-data.js, js/at-data.js
// (mappe e partenze); lo copia tools/make_country_pages.py e una prova controlla che le copie siano uguali. Si cambia in tools/dl_day.js.
// PZ_CARRY: un pezzo senza dato proprio prende il ritardo all'arrivo del pezzo prima solo se finisce entro 90 minuti d'orario da quell'arrivo (come un
// treno uscito dal feed: oltre, il valore è vecchio e il pezzo resta senza dato).
const PZ_CC = { cz: 1, at: 1, dk: 1, hr: 1 }, PZ_LIM = 1200, PZ_DAY = 10800, PZ_CARRY = 5400;
const pzSid = (v) => { const s = String(v), h = s.indexOf('#'); return h < 0 ? s : s.slice(0, h); };
const pzNum = (lab) => { const m = /(\d+)\D*$/.exec(String(lab == null ? '' : lab).replace(/^[^|]*\|/, '').replace(/\([^)]*\)/g, ' ')); return m && m[1].length >= 3 && m[1].length <= 6 ? +m[1] : null; };   // l'ultimo gruppo di cifre, per intero
function pzRows(rows, cc) {
  if (!PZ_CC[cc] || !rows || rows.length < 2) return rows;
  const by = new Map(), it = new Map();
  for (const r of rows) {
    if (!Array.isArray(r) || r.length < 10 || r.pz) continue;
    const nu = pzNum(r[2]); if (nu == null) continue;
    const o = { r, n0: pzSid(r[4]), d0: r[3] + r[6], n1: pzSid(r[r.length - 3]), a1: r[3] + r[r.length - 2] }; it.set(r, o);
    const g = by.get(nu); if (g) g.push(o); else by.set(nu, [o]);
  }
  const next = new Map(), prev = new Map();
  for (const g of by.values()) {
    if (g.length < 2) continue;
    for (const A of g) {
      const LB = g.filter((B) => B !== A && B.n0 === A.n1 && Math.abs(B.d0 - A.a1) <= PZ_DAY); if (LB.length !== 1) continue;
      const B = LB[0], gap = B.d0 - A.a1; if (gap < 0 || gap > PZ_LIM) continue;
      const LA = g.filter((X) => X !== B && X.n1 === B.n0 && Math.abs(X.a1 - A.a1) <= PZ_DAY); if (LA.length !== 1 || LA[0] !== A) continue;
      const SA = new Set(); for (let k = 4; k + 2 < A.r.length; k += 3) SA.add(pzSid(A.r[k]));
      let back = false; for (let k = 7; k + 2 < B.r.length; k += 3) if (SA.has(pzSid(B.r[k]))) { back = true; break; }
      if (!back && !next.has(A) && !prev.has(B)) { next.set(A, B); prev.set(B, A); }
    }
  }
  if (!next.size) return rows;
  const out = [];
  for (const r of rows) {
    const o = it.get(r); if (!o || (!next.has(o) && !prev.has(o))) { out.push(r); continue; }
    if (prev.has(o)) continue;   // non è il primo pezzo: esce insieme al primo
    const M = r.slice(), pz = [{ r, i: 4 }]; let cur = o, n = 0;
    while (next.has(cur) && n++ < 8) {
      const B = next.get(cur), b = B.r, off = b[3] - r[3];
      pz.push({ r: b, i: M.length - 3 }); M[M.length - 1] = off + b[6];   // la stazione di giunzione: arrivo del pezzo prima, partenza del pezzo dopo
      for (let k = 7; k + 2 < b.length; k += 3) M.push(b[k], b[k + 1] + off, b[k + 2] + off);
      M[1] = b[1]; cur = B;
    }
    M.pz = pz; out.push(M);
  }
  return out;
}
/*/PZ*/
// Riepilogo e storico: i pezzi si uniscono solo per i giorni dal 24.12.2026. Un giorno di prima rifatto (--redo) deve restare con le chiavi dei pezzi che ha
// già nello storico, altrimenti lo stesso giorno starebbe due volte (sotto le chiavi dei pezzi e sotto quella del treno intero). dayData dice il giorno.
const PZ_FROM = process.env.PZ_FROM || '20261224'; let PZ_NOW = '99999999';
const pzOn = (day) => { PZ_NOW = String(day || '99999999'); };
const pzDay = (rows, cc) => (PZ_NOW >= PZ_FROM ? pzRows(rows, cc) : rows);
// Fetta di prima (dal 24.12.2026, per tutti i paesi tranne la Svizzera, che ha chResolve). Se l'orario di un giorno viene rifatto a giornata iniziata da
// un file con altri codici delle corse, il registro di quel giorno ha i codici di prima e i treni restano senza dato (Danimarca, 23.12.2026: fetta rifatta
// la sera, Rejseplanen aveva rinumerato le corse: 26 % dei treni col ritardo invece del 97 %). La fetta di prima sta in «<paese>-<giorno>o» (worker/live.js,
// ?keep=1): ogni sua corsa che la fetta di oggi non ha con quel codice lo dà alla corsa di oggi con la stessa firma (prima fermata, partenza, ultima
// fermata, arrivo; una firma che oggi hanno due corse non vale). keysOf lo cerca nel registro dopo le chiavi di oggi (r.alt).
function aliasOld(rows, old) {
  const sig = (r) => pzSid(r[4]) + '|' + (r[3] + r[6]) + '|' + pzSid(r[r.length - 3]) + '|' + (r[3] + r[r.length - 2]);
  const have = new Set(), by = new Map(); let n = 0;
  for (const r of rows || []) { if (!Array.isArray(r) || r.length < 10) continue; have.add(String(r[0])); const g = sig(r); by.set(g, by.has(g) ? null : r); }
  for (const o of old || []) { if (!Array.isArray(o) || o.length < 10 || have.has(String(o[0]))) continue; const r = by.get(sig(o)); if (r && !(r.alt || []).includes(String(o[0]))) { (r.alt = r.alt || []).push(String(o[0])); n++; } }
  return n;
}
function keysOf(cc, r) { const k = keysOwn(cc, r); return r.alt ? k.concat(r.alt) : k; }
function keysOwn(cc, r) {
  const code = String(r[0]), dep0 = r[3] + r[6], k = [];
  if (cc === 'be') k.push('be:o:' + r[4] + '|' + r[r.length - 3] + '|' + dep0);
  if (cc === 'fi' || cc === 'se') { k.push(code.slice(3) + '|' + dateIn(dep0 * 1000, TZ[cc])); return k; }
  if (cc === 'uk') { k.push(code.replace(/^uk:/, '')); return k; }
  if (cc === 'no') {
    k.push(code.replace(/^no:/, ''));
    // «601_…» e anche «601-LOD_…» (dal 25.11.2026: prima ~360 treni al giorno, tra cui gli F4 Bergen–Oslo, restavano senza ritardo)
    const n = /^no:(\w+):ServiceJourney:(\d+)[-_]/.exec(code);
    if (n) {
      const d1 = dateIn(dep0 * 1000, 'Europe/Oslo').replace(/-/g, ''), d0 = dateIn((dep0 - 4 * 3600) * 1000, 'Europe/Oslo').replace(/-/g, '');
      k.push('n:' + n[1] + '|' + n[2] + '|' + d1);
      // un treno che parte poco dopo mezzanotte porta nel feed il giorno d'ESERCIZIO, cioè quello prima (dal 20.12.2026: 15 treni su 22 restavano senza dato);
      // gli eventi di un altro giorno stanno fuori dalla finestra di tempo della corsa
      if (d0 !== d1) k.push('n:' + n[1] + '|' + n[2] + '|' + d0);
    }
    return k;
  }
  k.push(code);
  if (cc === 'at') k.push('#' + code.split(':').pop());   // Scotty: sigla e numero del treno («#REX2679», worker/at.js)
  if (cc === 'ro') { const n = (String(r[2]).match(/(\d+)\s*$/) || [])[1]; if (n) k.push('n:' + n.replace(/^0+/, '')); }
  if (cc === 'fr') { const n = code.startsWith('idf:') ? code.slice(4) : (/^OCE[A-Z]*?(\d+)/.exec(code) || [])[1]; /* anche OCESA/OCEEA/OCELO (TER, dal 25.11.2026) */ if (n) { k.unshift('s:' + n + '@' + Math.floor(dep0 / 60)); /* il SIRI per primo (dal 20.12.2026): il GTFS-Realtime si ferma a metà corsa */ k.push('n:' + n + '|' + dateIn(dep0 * 1000, 'Europe/Paris').replace(/-/g, '')); } }
  return k;
}
// Grecia, Estonia: ritardo stimato dalla posizione (la stessa regola di gpsDelay in tools/country_data_template.js); pos = id fermata → [lat, lon]
const GPS_ST = new WeakMap();   // riga → { t, s, back }: stato del verso di marcia, una corsa alla volta (gli eventi arrivano in ordine di tempo; un nuovo passaggio riparte)
function gpsDelay(r, lat, lon, ms, pos) {
  const p = [], st = { get: () => GPS_ST.get(r), set: (_, v) => GPS_ST.set(r, v) }, now = ms / 1000;
  for (let i = 4; i + 2 < r.length; i += 3) { const s = String(r[i]), h = s.indexOf('#'); p.push({ s: pos.get(h < 0 ? s : s.slice(0, h)), arr: r[3] + r[i + 1], dep: r[3] + r[i + 2] }); }
  const kx = Math.cos(lat * Math.PI / 180) * 111.32, ky = 110.57, px = lon * kx, py = lat * ky;
  let best = null, acc = 0;
  for (let i = 0; i + 1 < p.length; i++) {
    const a = p[i].s, b = p[i + 1].s; if (!a || !b) continue;
    const ax = a[1] * kx, ay = a[0] * ky, dx = b[1] * kx - ax, dy = b[0] * ky - ay, L = dx * dx + dy * dy, len = Math.sqrt(L);
    const u = L ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / L)) : 0;
    const d = Math.hypot(px - (ax + u * dx), py - (ay + u * dy));
    if (!best || d < best.d) best = { d, i, u, len, s: acc + u * len, t: p[i].dep + u * (p[i + 1].arr - p[i].dep), end: i + 2 === p.length && u > 0.96 };
    acc += len;
  }
  if (!best || best.d > 4 || best.end) return null;   // al capolinea d'arrivo: arrivato o fermo con il GPS acceso, il ritardo non si legge
  // Verso di marcia (dal 20.12.2026): il codice della corsa a volte sta su un treno che fa ancora la corsa PRIMA, in senso opposto, e la proiezione lo leggeva
  // come un treno che perde terreno (Grecia 1328: 0, +12, +24, +35 in 17 minuti). Se rispetto alla lettura di prima è tornato indietro di oltre un chilometro
  // il ritardo non si legge, finché non riparte in avanti.
  if (st) { const o = st.get(r), back = o && now >= o.t ? (best.s < o.s - 1 ? true : best.s > o.s + 0.3 ? false : o.back) : false; st.set(r, { t: now, s: best.s, back }); if (back) return null; }
  // In stazione (entro 300 m lungo il binario) vale l'orario di SOSTA: tra arrivo e partenza previsti il treno è in orario, dopo conta dalla partenza. Prima
  // la sosta contava come ritardo che cresce (Estonia RE37 a Tartu: +17 durante la sosta d'orario, poi 0).
  const k = best.d < 0.3 ? (best.u * best.len < 0.3 ? best.i : (1 - best.u) * best.len < 0.3 ? best.i + 1 : -1) : -1;
  const sec = k < 0 ? now - best.t : k === 0 || now > p[k].dep ? now - p[k].dep : now < p[k].arr ? now - p[k].arr : 0;
  const m = Math.round(sec / 60);
  return m < -30 || m > 90 ? null : m < 3 ? 0 : m;
}
// ritardo (minuti) di un valore del registro per questa corsa; Polonia e Cechia: dall'ora prevista della prossima fermata
const inLt = (p) => !!p && p[0] > 54.3 && p[1] > 23.2;
// Fermate dell'orario polacco fuori dalla Polonia (js/pl-foreign.js, generato da tools/pl_foreign.js): lì il feed polacco non ha dati veri (dal 26.11.2026).
// Il valore resta quello dell'ultima fermata polacca (perStopReg e finalReg tengono l'ultimo ritardo valido), oppure arriva dal paese vicino.
let PLX = new Set();
const plx = () => PLX, setPlx = (ids) => { PLX = new Set(ids); };
async function plxLoad() {
  const f = path.join(__dirname, '..', 'js', 'pl-foreign.js');
  const js = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/js/pl-foreign.js')).text();
  const m = /TB_PLX\s*=\s*"([^"]*)"/.exec(js); if (!m || m[1].length < 100) throw new Error('js/pl-foreign.js non leggibile');
  setPlx(m[1].split(','));
}
function delayOf(cc, r, v, t, pos) {
  if (!v || v[1] === 'C') return null;
  if (GPS[cc]) {
    if (!pos || typeof v[2] !== 'number' || typeof v[3] !== 'number') return null;
    // quinto campo (dal 20.12.2026): l'ora della posizione di QUEL veicolo. Un GPS fermo da più di 6 minuti non dice dov'è il treno adesso (prima guadagnava
    // un minuto di ritardo al minuto, fino a +90); la stima si fa all'ora della posizione, non a quella della lettura.
    const vt = typeof v[4] === 'number' && v[4] > 1e9 ? v[4] * 1000 : 0;
    if (vt && t - vt > 360000) return null;
    return gpsDelay(r, v[2], v[3], vt && vt <= t ? vt : t, pos);
  }
  // Ritardo fermata per fermata [[stazione, minuti]…] (Ungheria, dal 20.12.2026: prima si archiviava per tutta la corsa il ritardo alla partenza dal capolinea).
  // Il feed ha il ritardo VERO delle fermate già fatte e 0 per quelle ancora da fare: all'ora t vale l'ultima fermata raggiunta (prima della partenza: la prima).
  // FGC (Catalogna): [piattaforma, ora prevista] della prossima fermata, come dal vivo (fgcDelay in js/es-data.js). Fino al 20.12.2026 nel calcolo notturno
  // mancava: 798 treni al giorno con il ritardo sulla mappa e nessuno nello storico.
  if (Array.isArray(v[2]) && !Array.isArray(v[2][0])) {
    // un'ora prevista alla prossima fermata più vecchia di 30 minuti rispetto alla lettura non è una previsione (Renfe lunga e media distanza dal 29.12.2026:
    // ore 50–170 minuti nel passato, senza rapporto col ritardo vero; contavano come «in anticipo», cioè puntuali): nessun dato. Come predOk in worker/es.js.
    if (typeof v[2][1] === 'number' && v[2][1] < t / 1000 - 1800) return null;
    const raw = String(v[2][0]), id = 'FGC_' + raw.replace(/\d+$/, '');   // Cercanías (dal 21.12.2026): la fermata com'è; FGC: piattaforma → stazione
    for (const want of [raw, id]) for (let j = 4; j + 2 < r.length; j += 3) if (String(r[j]) === want) { const m = Math.round((v[2][1] - (r[3] + (j === 4 ? r[j + 2] : r[j + 1]))) / 60); return m >= -60 && m <= 480 ? m : null; }
    return null;
  }
  if (Array.isArray(v[2])) {
    const m = new Map(v[2].map((x) => [String(x[0]), x[1]])); let cur = null;
    for (let j = 4; j + 2 < r.length; j += 3) { const x = m.get(String(r[j]).split('#')[0]); if (x == null) continue; if (cur != null && (r[3] + r[j + 1]) * 1000 + Math.max(x, cur) * 60000 > t + 60000) break; cur = x; }   // una fermata futura a 0 non è «raggiunta» finché il ritardo di adesso non la fa passare
    return typeof cur === 'number' && cur >= -60 && cur <= 600 ? cur : null;
  }
  if ((cc === 'pl' || cc === 'cz') && v[0] == null && (v[2] != null || (cc === 'pl' && v[4] != null)) && v[3]) {
    let i = -1;
    if (cc === 'pl' && v[2] == null) { for (let j = 4; j + 2 < r.length; j += 3) if (String(r[j]) === String(v[4])) { i = j; break; } }   // WKD: fermata per stazione (worker/pl.js)
    else if (cc === 'pl') i = 4 + 3 * v[2];
    else for (let j = 4; j + 2 < r.length; j += 3) { const s = String(r[j]), h = s.indexOf('#'); if (h >= 0 && +s.slice(h + 1) === v[2]) { i = j; break; } }
    if (i < 4 || i + 2 >= r.length) return null;
    // fermata estera: vale solo la PRIMA dopo il confine (previsione nata in Polonia); mai le lituane (ora sfasata di un'ora)
    if (cc === 'pl' && (inLt(pos && pos.get && pos.get(String(r[i]))) || (PLX.has(String(r[i])) && (i === 4 || PLX.has(String(r[i - 3])))))) return null;   // fermata in Lituania: il feed polacco ne dà l'ora sfasata di un'ora esatta (falso +60), come in js/pl-data.js
    const m = Math.round((v[3] - (r[3] + (i === 4 ? r[i + 2] : r[i + 1]))) / 60);
    return m >= -60 && m <= 600 ? m : null;
  }
  return typeof v[0] === 'number' && v[0] >= -60 && v[0] <= 600 ? v[0] : null;
}
// Finlandia e Svezia (dal 25.11.2026): le fonti conservano l'orario REALE di ogni stazione anche a giornata finita (Digitraffic «trains/<data>»,
// annunci del giorno di Trafikverket via /api/se/day?rt=1), quindi il ritardo a ogni fermata si legge da lì, esatto, e non dal registro (un valore
// ogni ~7 minuti). Il registro resta la riserva per i treni senza orario reale all'ultima fermata (ancora in viaggio nel passaggio di notte) o se la fonte non risponde.
// → Map numero del treno → { c: soppresso, a / d: Map «stazione|secondi programmati» → minuti di ritardo all'arrivo / alla partenza }
const SRC = { fi: 1, se: 1, no: 1, uk: 1 };
const minOf = (act, sch) => { const m = Math.round((Date.parse(act) - Date.parse(sch)) / 60000); return m >= -60 && m <= 600 ? m : null; };
function exactPut(m, k, canc, arr, st, sch, act) {
  const e = m.get(k) || m.set(k, { c: true, n: 0, a: new Map(), d: new Map() }).get(k);
  e.n++; if (!canc) e.c = false;
  if (canc && arr && sch) (e.x || (e.x = new Set())).add(st + '|' + Math.round(Date.parse(sch) / 1000));   // arrivo soppresso a questa stazione
  if (canc || !act || !sch) return;
  const v = minOf(act, sch); if (v != null) (arr ? e.a : e.d).set(st + '|' + Math.round(Date.parse(sch) / 1000), v);
}
function exactFi(js) {
  const m = new Map();
  for (const t of js || []) {
    if (t.trainCategory !== 'Commuter' && t.trainCategory !== 'Long-distance') continue;
    for (const r of t.timeTableRows || []) exactPut(m, String(t.trainNumber), !!(t.cancelled || r.cancelled), r.type === 'ARRIVAL', r.stationShortCode, r.scheduledTime, r.actualTime);
    if (t.cancelled && m.has(String(t.trainNumber))) m.get(String(t.trainNumber)).c = true;
  }
  return m;
}
function exactSe(js, day) {
  const m = new Map(), iso = day.slice(0, 4) + '-' + day.slice(4, 6) + '-' + day.slice(6);
  for (const x of ((((js || {}).RESPONSE || {}).RESULT || [{}])[0] || {}).TrainAnnouncement || []) {
    if (!String(x.ScheduledDepartureDateTime || '').startsWith(iso) || !x.LocationSignature) continue;
    exactPut(m, String(x.AdvertisedTrainIdent), !!x.Canceled, x.ActivityType === 'Ankomst', x.LocationSignature, x.AdvertisedTimeAtLocation, x.TimeAtLocation);
  }
  return m;
}
// una corsa dell'orario → { c, d: ritardo all'arrivo, dl: ritardo a ogni fermata } dalla fonte; null = la fonte non ha (ancora) l'arrivo: vale il registro
function exactOf(r, ex) {
  const e = ex.get(String(r[0]).slice(3)); if (!e) return null;
  if (e.c) return { c: true, d: null, dl: null };
  const n = Math.floor((r.length - 4) / 3), dl = new Array(n).fill(null);
  for (let j = 0; j < n; j++) {
    const i = 4 + 3 * j, a = e.a.get(r[i] + '|' + (r[3] + r[i + 1])), d = e.d.get(r[i] + '|' + (r[3] + r[i + 2]));
    const v = j === 0 ? (d != null ? d : a) : (a != null ? a : d);
    dl[j] = v == null ? null : v;
  }
  // Corsa troncata (dal 20.12.2026): l'arrivo al capolinea è soppresso ma il treno ha circolato per un tratto. Non è arrivato, quindi niente ritardo all'arrivo;
  // prima si ripiegava sul registro e risultava «arrivato» (Finlandia IC 1 del 18.12: 16 fermate soppresse, archiviato +4 a Joensuu).
  if (dl[n - 1] == null && e.x && e.x.has(r[r.length - 3] + '|' + (r[3] + r[r.length - 2])) && dl.some((v) => v != null)) return { c: false, d: null, dl, cut: true };
  return dl[n - 1] == null ? null : { c: false, d: dl[n - 1], dl };
}
async function exactDay(cc, day, dir) {
  if (dir) { const f = path.join(dir, 'exact-' + cc + '.json'); if (!fs.existsSync(f)) return null; const j = JSON.parse(fs.readFileSync(f, 'utf8')); return cc === 'fi' ? exactFi(j) : exactSe(j, day); }
  if (cc === 'fi') {
    const r = await fetch('https://rata.digitraffic.fi/api/v1/trains/' + day.slice(0, 4) + '-' + day.slice(4, 6) + '-' + day.slice(6), { headers: { 'Digitraffic-User': 'railpulse', 'Accept-Encoding': 'gzip' } });
    if (!r.ok) throw new Error('Digitraffic ' + r.status);
    return exactFi(await r.json());
  }
  // tre parti: Trafikverket dà al massimo un certo numero di annunci per richiesta (con il giorno intero insieme i notturni restavano tagliati, 16.12.2026)
  const all = [];
  for (const p of [1, 2, 3]) { const j = await (await get(SITE + '/api/se/day?d=' + day + '&rt=1&p=' + p, true)).json(); all.push(...(j && j.RESPONSE && j.RESPONSE.RESULT && j.RESPONSE.RESULT[0] && j.RESPONSE.RESULT[0].TrainAnnouncement || [])); }
  return exactSe({ RESPONSE: { RESULT: [{ TrainAnnouncement: all }] } }, day);
}
// Norvegia: Entur non conserva le corse concluse, quindi il registro resta; ma dal 25.11.2026 ogni valore porta anche le ultime fermate già fatte con
// l'orario REALE ([marciapiede, minuti], quarto campo: tools/no_rt.py). Unendo tutti i valori di una corsa → Map stazione → minuti; null se non ce ne sono.
async function noqOf() {
  const f = path.join(__dirname, '..', 'js', 'no-stations.js');
  const js = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/js/no-stations.js')).text();
  return new Map(Object.entries(JSON.parse((/TB_NOQ\s*=\s*(\{[^}]*\})/.exec(js) || [])[1] || '{}')));
}
function noStops(r, reg) {
  const m = new Map();
  for (const k of keysOf('no', r)) for (const [, v] of reg.get(k) || []) if (v && Array.isArray(v[3])) for (const c of v[3]) { const st = reg.noq.get(String(c[0])); if (st && typeof c[1] === 'number' && c[1] >= -60 && c[1] <= 600) m.set(st, c[1]); }
  return m.size ? m : null;
}
// Gran Bretagna (dal 25.11.2026): orari reali a ogni fermata dalle istantanee orarie Darwin di tutto il giorno, uniti da tools/uk_at.py nel file
// exact-uk.json ({ day, t: { rid: [[minuti del giorno dell'orario pubblico (Londra), ritardo, 1 arrivo | 0 partenza, 1 reale | 0 previsto]] } }).
// Un treno arrivato esce dall'istantanea entro mezz'ora: le fermate fatte dopo l'ultima istantanea che l'ha visto hanno solo la previsione. Quindi per
// ogni fermata: orario reale se c'è, altrimenti il registro (bacheche delle 60 stazioni, più fresche), altrimenti la previsione dell'istantanea.
const lonFmt = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const lonMin = (sec) => { const p = lonFmt.format(sec * 1000).split(':'); return +p[0] * 60 + +p[1]; };
function exactUk(j) {
  const m = new Map();
  for (const rid in (j && j.t) || {}) {
    // ad: minuto di PARTENZA → ritardo all'ARRIVO nella stessa fermata (l'orario del giorno ha la sola partenza per le fermate intermedie)
    const e = { a: new Map(), d: new Map(), ad: new Map() }; let p = null;
    for (const x of j.t[rid]) { (x[2] ? e.a : e.d).set(x[0], [x[1], x[3]]); if (!x[2] && p && p[2] && x[0] - p[0] >= 0 && x[0] - p[0] <= 30) e.ad.set(x[0], [p[1], p[3]]); p = x; }
    m.set(rid, e);
  }
  return m;
}
// una corsa → per ogni fermata [minuti di ritardo, 1 reale | 0 previsto] o null; null se il treno non è nel file
function ukStops(r, reg) {
  const e = reg.ukat && reg.ukat.get(String(r[0]).replace(/^uk:/, '')); if (!e) return null;
  const n = Math.floor((r.length - 4) / 3), out = new Array(n).fill(null);
  for (let j = 0; j < n; j++) {
    const i = 4 + 3 * j, t = lonMin(r[3] + r[i + 1]), a = e.a.get(t) || e.ad.get(t), d = e.d.get(lonMin(r[3] + r[i + 2]));
    out[j] = (j === 0 ? d || a : a || d) || null;
  }
  return out;
}
// registro + fonte diretta dove c'è: reg.exact (se la fonte non risponde resta il solo registro, e lo si scrive nel log)
async function regOf(cc, text, day, dir) {
  const reg = parseReg(text);
  if (cc === 'no') { try { reg.noq = await noqOf(); } catch (e) { console.log('no: tabella dei marciapiedi non letta (' + e.message + ')'); } return reg; }
  if (cc === 'uk') {
    try {
      const f = dir ? path.join(dir, 'exact-uk.json') : process.env.UK_AT || 'exact-uk.json';
      if (!fs.existsSync(f)) { console.log('uk: manca', f + ': solo registro'); return reg; }
      const j = JSON.parse(fs.readFileSync(f, 'utf8'));
      if (j.day !== day) console.log('uk: il file degli orari reali è del', j.day + ': solo registro'); else { reg.ukat = exactUk(j); console.log('uk: orari reali di', reg.ukat.size, 'treni da', (j.hours || []).length, 'istantanee'); }
    } catch (e) { console.log('uk: orari reali non letti (' + e.message + '): solo registro'); }
    return reg;
  }
  if (SRC[cc]) try { const ex = await exactDay(cc, day, dir); if (ex && ex.size) reg.exact = ex; else console.log(cc, 'fonte diretta vuota: solo registro'); } catch (e) { console.log(cc, 'fonte diretta non letta (' + e.message + '): solo registro'); }
  return reg;
}
// una corsa: { d: ritardo all'arrivo | null, c: soppressa } (x: 1 = orario reale dalla fonte, 2 = previsione dell'istantanea britannica)
// ---- Ritardo «portato» oltre il confine (dal 22.12.2026, deciso dal titolare dopo il caso ES 453 Bruxelles–Praga: in archivio +180 «all'arrivo», che era il
// ritardo all'ultima stazione tedesca; a Praga, due ore dopo, il treno aveva +100). Il feed di un paese sa del treno finché è in casa: dopo l'ultima fermata
// nel paese il valore è solo l'ultimo letto. Misura sul 18.12 (treni che finiscono all'estero oltre un'ora e mezza dopo l'ultima fermata in casa, contro la
// copia nel paese d'arrivo): sbagliato di 5+ minuti in circa un caso su tre (nl 28 su 71, pl 9 su 17, fr 6 su 19, de 2 su 6); entro un'ora e mezza l'errore è basso.
// Che il valore cambi ancora dopo il confine non lo rende più giusto (nl: 16 su 35 contro 12 su 36), quindi nessuna eccezione.
// Regola: a una fermata ESTERA che per orario viene più di OWN_CARRY minuti dopo la partenza dall'ultima fermata in casa che la precede, il ritardo proprio
// non vale (null): lì vale la copia nel paese vicino, se c'è, altrimenti niente. Le fermate estere PRIMA della prima fermata in casa non si toccano (non
// misurato). Non per i paesi con gli orari reali dalla fonte (SRC), con il ritardo dalla posizione (GPS) e per la Svizzera. OWN_CARRY=0 (ambiente) = spenta.
const OWN_CARRY = process.env.OWN_CARRY != null ? +process.env.OWN_CARRY : 90, CUT = new WeakMap();
function cutRows(cc, rows, pos, OUT) {
  if (!OWN_CARRY || SRC[cc] || GPS[cc] || cc === 'ch' || !rows || !pos || !OUT || !OUT[cc]) return 0; let n = 0; const where = new Map();
  for (const r of rows) {
    if (!Array.isArray(r) || r.length < 10) continue;
    const m = Math.floor((r.length - 4) / 3); let home = null, c = null;
    for (let j = 0; j < m; j++) {
      const p = pos.get(xbSid(r[4 + 3 * j])); if (!p) continue;   // posizione ignota: non si taglia (mai togliere un dato a un treno interno per un elenco incompleto)
      const id = xbSid(r[4 + 3 * j]); let w = where.get(id); if (w === undefined) { w = inOut(OUT, cc, p) ? 1 : abroad(OUT, cc, p) ? 2 : 0; where.set(id, w); }   // 1 in casa, 2 all'estero, 0 né l'uno né l'altro (mare, paese senza contorno): non si taglia
      if (w === 1) { home = r[4 + 3 * j + 2]; continue; }
      if (w === 2 && home != null && r[4 + 3 * j + 1] - home > OWN_CARRY * 60) (c || (c = new Uint8Array(m)))[j] = 1;
    }
    if (c) { CUT.set(r, c); n++; }
  }
  return n;
}
const cutAt = (r, j) => { const c = CUT.get(r); return !!(c && c[j]); };
function finalOf(cc, r, reg, pos) {
  const f = finalOwn(cc, r, reg, pos), c = CUT.get(r);
  return c && c[c.length - 1] && !f.c && (f.d != null || f.seen) ? { d: null, c: false, seen: f.seen, cut: 1 } : f;   // cut: il treno ha circolato, l'arrivo non lo sappiamo
}
function finalOwn(cc, r, reg, pos) {
  if (cc === 'uk' && reg.ukat) {
    const u = ukStops(r, reg), last = u && u[u.length - 1];
    if (last && last[1]) return { d: last[0], c: false, seen: true, x: 1 };
    const f = finalReg(cc, r, reg, pos);
    return f.d == null && !f.c && last ? { d: last[0], c: false, seen: true, x: 2 } : f;
  }
  return finalReg(cc, r, reg, pos);
}
// Il registro scrive solo i CAMBIAMENTI: lo stato di un treno all'inizio della finestra (un'ora prima della partenza) è l'ultimo evento precedente.
// Fino al 26.11.2026 quegli eventi si scartavano: una soppressione annunciata più di un'ora prima (quasi tutte) e mai cambiata non si vedeva, e così un ritardo
// rimasto uguale. Ora l'ultimo evento delle 12 ore prima della finestra vale come stato iniziale (oltre 12 ore no: sarebbe la corsa del giorno prima).
// Picco di una sola lettura: il ritardo salta di un'ora o più e alla lettura dopo (entro 20 minuti) torna dov'era (Croazia 2022 del 18.12: 4, 288, 5; il 288
// restava scritto a una fermata e il treno finiva tra i ritardi più grandi). Solo valori semplici [minuti, stato]; l'evento in mezzo si toglie (dal 20.12.2026).
function despike(ev) {
  if (ev.length < 3) return ev;
  const num = (e) => (e && e[1] && typeof e[1][0] === 'number' && e[1][1] !== 'C' ? e[1][0] : null); let out = null;
  for (let i = 1; i + 1 < ev.length; i++) {
    const a = num(ev[i - 1]), b = num(ev[i]), c = num(ev[i + 1]);
    if (a == null || b == null || c == null || Math.abs(b - a) < 60 || Math.abs(c - a) > 15 || ev[i + 1][0] - ev[i][0] > 1200000) continue;
    if (!out) out = ev.slice(); out[i] = null;
  }
  return out ? out.filter(Boolean) : ev;
}
// Stato iniziale: l'ultimo evento delle 12 ore prima della partenza. Paesi Bassi 40 ore (dal 21.12.2026): il feed di OVapi elenca i treni di tutto il giorno
// (e di parte di domani) con 0 minuti e li tiene tra una corsa e l'altra, quindi un treno sempre in orario ha nel registro un solo «0», scritto anche più
// di 12 ore prima (di solito quando lo stato del registro riparte): la quota dei treni olandesi col dato cambiava ogni giorno secondo l'ora di quell'evento
// (18.12: 82 %, 20.12: 63 %; con 40 ore 89 e 90 %, tutti i recuperati a 0 o soppressi in anticipo). Dal 21.12 il registro riscrive lo stato olandese ogni
// 6 ore (HEART in log/index.js), quindi le 40 ore servono solo ai giorni prima. Non per tutti i paesi: in Gran Bretagna le chiavi delle bacheche si ripetono
// ogni giorno e con 48 ore lo stato di ieri copriva il treno di oggi (18.12: 14 valori abbassati, uno da +94 a 0). PRE_H (ambiente) per misurare.
const PRE_CC = { nl: 40 };
const preMs = (cc) => (process.env.PRE_H != null ? +process.env.PRE_H : PRE_CC[cc] || 12) * 3600000;
function winEv(ev, dep0, cc) {
  const PRE_MS = preMs(cc);
  let pre = null, i = 0;
  while (i < ev.length && ev[i][0] < dep0 - 3600000) { pre = ev[i][0] >= dep0 - PRE_MS ? ev[i] : null; i++; }
  const rest = despike(i ? ev.slice(i) : ev);
  return pre && pre[1] ? [[dep0 - 3600000, pre[1]]].concat(rest) : rest;
}
// Un treno TOLTO dal feed («-» nel registro) e mai più rivisto: l'ultimo ritardo letto vale ancora per GONE_MS, non oltre. Lo Snälltåget 307 Stoccolma–Amburgo
// stava nel feed danese solo prima della partenza (previsione +4) e ne usciva appena partito: quel +4 diventava il ritardo all'arrivo ad Amburgo, 11 ore dopo,
// mentre il treno arrivava con +77 (segnalazione di Seat61, 19.12.2026). GONE_MS=0 (ambiente) = regola di prima, per misurare la differenza.
// 90 minuti confermati dal titolare il 20.12.2026 (revisione dei ritardi, voce A2): con 30 resterebbero senza dato ~900 treni italiani al giorno, perché il feed
// di BusOne copre metà dei treni e solo quelli vicini ad «adesso». DA MIGLIORARE quando ci sarà un feed ufficiale italiano: accorciare o usare l'arrivo reale.
const GONE_MS = process.env.GONE_MS != null ? +process.env.GONE_MS : 90 * 60000;
const LATE_MS = 10 * 3600000;   // un ritardo può arrivare nel registro fino a 10 ore dopo l'arrivo previsto (tetto dei ritardi)
// Ritardo che «insegue l'orologio» dopo l'arrivo (dal 20.12.2026, deciso dal titolare: «se sono arrivati prendiamo il dato all'arrivo»). Alcuni feed, arrivato
// il treno, continuano a spostarne in avanti l'arrivo previsto insieme all'ora: il ritardo cresce di un minuto al minuto finché il treno viene tolto
// (Cercanías C3 per Alicante del 18.12: 3 prima dell'arrivo, poi 6, 12, 18, 33, 39 … 57, tolto → in archivio +57). Si riconosce così: le ULTIME letture, tutte
// dopo l'arrivo previsto, hanno «arrivo previsto − ora della lettura» costante (entro 3 minuti) e vicino a zero (entro 10), sono almeno 3 e crescono di 8+
// minuti. Quelle letture non contano: vale l'ultima prima di loro. Un treno fermo lontano dal capolinea ha l'arrivo previsto ben oltre «adesso»; uno che poi
// riparte smette di crescere e la coda non c'è. Limite: un treno fermo davvero a pochi minuti dal capolinea fino a quando viene tolto ha lo stesso aspetto.
// CHASE=0 (ambiente) = regola spenta. Restituisce l'indice del primo evento da scartare (0 = nessuno).
const CHASE = process.env.CHASE !== '0';
function chaseCut(ev, M, arr) {
  if (!CHASE) return 0;
  let end = ev.length, cutAt = 0;
  for (let pass = 0; pass < 4; pass++) {
    const idx = []; for (let i = 0; i < end; i++) if (M[i] != null) idx.push(i);
    let j = idx.length - 1; if (j < 2) break;
    const off = (i) => (arr + M[i] * 60000 - ev[i][0]) / 60000;
    let lo = off(idx[j]), hi = lo, k = j;
    if (ev[idx[j]][0] <= arr || Math.abs(lo) > 10) break;
    while (k > 0) { const i = idx[k - 1], o = off(i); if (ev[i][0] <= arr || Math.abs(o) > 10 || Math.max(hi, o) - Math.min(lo, o) > 3 || M[i] > M[idx[k]]) break; lo = Math.min(lo, o); hi = Math.max(hi, o); k--; }
    if (j - k + 1 < 3 || M[idx[j]] - M[idx[k]] < 8) break;
    // la prima lettura della coda è l'ultima credibile solo se prima non ce n'è nessuna
    cutAt = k > 0 ? idx[k] : idx[k] + 1; end = cutAt; if (k === 0) break;
  }
  return cutAt;
}
function finalReg(cc, r, reg, pos) {
  if (reg.exact) { const x = exactOf(r, reg.exact); if (x) return { d: x.d, c: x.c, seen: true, x: 1 }; }
  if (cc === 'no' && reg.noq) { const m = noStops(r, reg), last = r[r.length - 3]; if (m && m.has(last)) return { d: m.get(last), c: false, seen: true, x: 1 }; }   // arrivo reale al capolinea
  const dep0 = (r[3] + r[6]) * 1000, arr = (r[3] + r[r.length - 2]) * 1000;
  let d = null, dT = 0, canc = false, seen = false, gone = 0, run = 0, out = 0, amb = false, ranT = 0, cut = false;   // run = ultimo istante (dopo l'arrivo previsto) in cui il treno risultava ancora in viaggio
  for (const k of keysOf(cc, r)) {
    const ev0 = reg.get(k); if (!ev0) continue;
    const ev = winEv(ev0, dep0, cc);
    out = 0; amb = false; run = 0; dT = 0; ranT = 0; cut = false;
    // ritardi calcolati una volta sola, e senza la coda che «insegue l'orologio» dopo l'arrivo (chaseCut)
    const M = ev.map(([t, v]) => (v && v[1] !== 'C' && t >= dep0 - 3600000 && t <= arr + LATE_MS ? delayOf(cc, r, v, t, pos) : null)), drop = chaseCut(ev, M, arr);
    for (let q = 0; q < ev.length; q++) {
      const t = ev[q][0], v = ev[q][1];
      if (t < dep0 - 3600000) continue;
      if (t > arr + LATE_MS) break;   // oltre: è la corsa di un altro giorno con la stessa chiave
      if (drop && q >= drop) break;
      // Dopo l'arrivo previsto (dal 20.12.2026, revisione dei ritardi). Prima la finestra si chiudeva a «arrivo + ultimo ritardo + 15 min» e valeva l'ULTIMO valore:
      // molti feed, arrivato il treno, lo rimettono a 0 prima di toglierlo (Bulgaria EXP 203 del 18.12: +144, 0, +146, tolto → in archivio 0), e dopo uno 0 la
      // finestra si stringeva e un valore vero arrivato dopo si perdeva. Ora: (1) un valore letto dopo «arrivo + 15 min» conta solo se sta in piedi da solo, cioè
      // se con quel ritardo il treno a quell'ora poteva essere ancora in viaggio o appena arrivato; (2) un treno che alle `run` risultava ancora in viaggio non può
      // essere arrivato prima di `run`: un valore più basso di così è l'azzeramento del feed, non un recupero, e non conta.
      const after = t > arr + 900000;
      // (4) tolto dal feed dopo l'arrivo previsto e ricomparso più di mezz'ora dopo: è un'altra corsa con la stessa chiave (Cechia Os 4757: tolto alle 22:00,
      // a mezzanotte la stessa chiave con +249); una sparizione di pochi minuti invece capita (Francia) e non conta
      if (!v) { if (t > arr) out = t; else gone = t; continue; }
      if (out && t - out > 1800000) break;
      if (v[1] === 'C') { if (!after) { gone = 0; seen = true; canc = true; if (ranT) cut = true; } continue; }
      const m = M[q];
      if (m == null) { if (!after) { gone = 0; seen = true; } continue; }
      if (after && m * 60000 + 1800000 < t - arr) continue;         // (1) mezz'ora di margine: un treno arrivato resta nel feed per un po'
      if (run && arr + m * 60000 < run) continue;                   // (2)
      // (5) vicino all'arrivo (dagli ultimi 15 minuti d'orario in poi) un ritardo di 10+ minuti non si dimezza di colpo: è l'azzeramento del feed o
      // l'altra fonte che sovrascrive (Germania RE7: +19, +21, +22, 0, +20, +20), non un recupero
      if (t >= arr - 900000 && d != null && d >= 10 && m <= d / 2) continue;   // il registro scrive solo i cambiamenti: un recupero vero passa per valori intermedi
      // (3) dopo l'arrivo, un salto di oltre un'ora in meno della metà di quel tempo (+4 e mezz'ora dopo +184: Italia FR 8527; 0 a due minuti dall'arrivo e
      // poi +121: Polonia IC 83174/5) può essere un treno fermo davvero oppure un'altra corsa o un feed che insegue l'orologio: non si può sapere, e un valore
      // sbagliato in archivio è peggio di nessun valore. Il treno resta SENZA DATO. Una crescita a gradini (TGV 4071: 10, 20, 40 … 240) invece passa.
      if (after && d != null && m - d > 60 && (t - dT) / 60000 < (m - d) / 2) { amb = true; continue; }
      gone = 0; seen = true; d = m; dT = t; canc = false; cut = false; if (t >= dep0 + 600000) ranT = t;
      if (t > arr && arr + m * 60000 >= t - 120000) run = t;
    }
    if (amb) d = null;
    // «Soppresso» DOPO che il treno ha comunicato ritardi in viaggio (10+ minuti dopo la partenza) è una corsa limitata, non soppressa (regola di sempre: una
    // corsa accorciata non conta come soppressione). Prima finiva tra le soppresse (Germania: 57 corse il 18.12, RB26 per Mainz: +20, +30, C). Non è arrivata
    // al capolinea, quindi non ha nemmeno un ritardo all'arrivo: senza dato (dal 20.12.2026).
    if (cut && canc) { canc = false; d = null; }
    if (d != null || canc) break;   // trovato con questo codice: gli altri non servono
  }
  // L'ULTIMO stato vale (dal 26.11.2026): un treno letto «in orario» prima della partenza e poi soppresso è soppresso (prima contava come arrivato in orario:
  // in Polonia 9 soppressi contati contro ~70 nel feed); un ritardo arrivato DOPO la soppressione la annulla, come prima.
  if (GONE_MS && d != null && gone && gone < arr - GONE_MS) d = null;   // uscito dal feed troppo prima dell'arrivo: il ritardo all'arrivo non lo sappiamo
  return { d: canc ? null : d, c: canc, seen };
}
// ritardo (minuti) a ogni fermata di una corsa del formato comune; null dove non c'è ancora nessun dato
function perStop(cc, r, reg, pos) {
  const dl = perStopOwn(cc, r, reg, pos), c = dl && CUT.get(r);
  return c ? dl.map((v, j) => (c[j] ? null : v)) : dl;   // oltre il confine da più di OWN_CARRY: il valore portato non vale (cutRows)
}
function perStopOwn(cc, r, reg, pos) {
  const dl = perStopReg(cc, r, reg, pos);
  if (cc === 'uk' && reg.ukat) {   // Gran Bretagna: orario reale dell'istantanea Darwin, altrimenti il registro, altrimenti la previsione dell'istantanea (tools/uk_at.py)
    const u = ukStops(r, reg); if (!u) return dl;
    return u.map((x, j) => (x && x[1] ? x[0] : dl && dl[j] != null ? dl[j] : x ? x[0] : null));
  }
  if (cc !== 'no' || !reg.noq) return dl;
  // Norvegia: dove il registro ha l'orario reale di una fermata (tools/no_rt.py) vale quello, altrove l'ultimo ritardo visto prima del passaggio
  const m = noStops(r, reg); if (!m) return dl;
  const out = dl || new Array(Math.floor((r.length - 4) / 3)).fill(null);
  for (let j = 0; j < out.length; j++) { const v = m.get(r[4 + 3 * j]); if (v != null) out[j] = v; }
  return out;
}
function perStopReg(cc, r, reg, pos) {
  if (reg.exact) { const x = exactOf(r, reg.exact); if (x && x.dl) return x.dl; }   // Finlandia, Svezia: orario reale di ogni stazione dalla fonte (tools/dl_day.js)
  const n = Math.floor((r.length - 4) / 3), dep0 = (r[3] + r[6]) * 1000; let first = null;
  for (const k of keysOf(cc, r)) {
    const ev0 = reg.get(k); if (!ev0) continue;
    const ev = winEv(ev0, dep0, cc);
    const dl = new Array(n).fill(null); let cur = null, e = 0, seen = false, gone = 0;
    for (let j = 0; j < n; j++) {
      const i = 4 + 3 * j, sched = (r[3] + (j === 0 ? r[i + 2] : r[i + 1])) * 1000;
      const lim = sched + Math.max(0, cur || 0) * 60000 + 120000;   // passaggio previsto (con il ritardo noto) + 2 minuti
      while (e < ev.length && ev[e][0] <= lim) {
        const [t, v] = ev[e++];
        if (t < dep0 - 3600000) continue;
        if (!v) { gone = t; continue; }
        gone = 0; seen = true; if (v[1] === 'C') continue;
        const m = delayOf(cc, r, v, t, pos); if (m != null) cur = m;
      }
      dl[j] = GONE_MS && gone && gone < sched - GONE_MS ? null : cur;   // tolto dal feed da troppo tempo: a questa fermata non lo sappiamo
    }
    if (seen && dl.some((v) => v != null)) return dl;   // come finalReg: la prima chiave che ha un valore (prima: la prima chiave vista, anche vuota)
    if (seen && !first) first = dl;
  }
  return first;
}
// ---- Treni di confine (dal 25.11.2026): lo stesso treno nell'orario di due paesi. Un treno senza dato prende il ritardo dalla copia nel paese vicino. ----
// Stesso treno = fermate in comune (stessa cella di ~5 km, stesso minuto ±1) LONTANE tra loro (celle non vicine, o almeno 4 fermate) e almeno metà di quelle
// del treno più corto: due fermate vicine non bastano (un railjet Salisburgo–Monaco e la S8 di Monaco passano negli stessi minuti da due stazioni della stessa cella).
const xbSid = (s) => { s = String(s); const h = s.indexOf('#'); return h < 0 ? s : s.slice(0, h); };
const xbCell = (p) => Math.round(p[0] / 0.05) + '|' + Math.round(p[1] / 0.05);
// Una S-Bahn e un treno a lunga percorrenza non sono mai lo stesso treno, anche se fanno le stesse due fermate nello stesso minuto (RJ 88 e la S2 di Monaco
// tra Ostbahnhof e Hauptbahnhof: 85 coppie false su 3308 il 18.12.2026). Stessa regola in sameTrain di js/eu-app.js.
const xbLab = (n) => String(n == null ? '' : n).split('|').pop().trim();
const xbIsS = (n) => /^(S ?\d|S-?Bahn)/i.test(xbLab(n));
const xbIsL = (n) => /^(ICE|ICN|ICL|IC|ECE|EC|EN|NJ|RJX|RJ|TGV|THA|EST|FR|FA|FB|AVE|IR|FLX|ES|D|WB|Eurostar|Railjet|Nightjet|OUIGO|Intercity|Westbahn)\b/i.test(xbLab(n));   // WB dal 23.12.2026: la Westbahn Vienna–Monaco era appaiata alla S-Bahn di Monaco
const xbOdd = (a, b) => (xbIsS(a) && xbIsL(b)) || (xbIsL(a) && xbIsS(b));
// Ricerca in una mappa «cella|minuto» → valore: prima la cella della fermata, poi le otto accanto. La stessa stazione ha coordinate un po' diverse negli
// elenchi di due paesi e può cadere di là dal bordo della cella di ~5 km (Biasca e Castione negli elenchi svizzero e di Trenord, 20.12.2026): prima quella
// fermata non contava come «in comune» e il treno non riceveva, o non confrontava, il ritardo del vicino lì.
function xbNear(m, p, minute) {
  const gx = Math.round(p[0] / 0.05), gy = Math.round(p[1] / 0.05); let v = m.get(gx + '|' + gy + '|' + minute); if (v != null) return v;
  for (let ax = -1; ax <= 1; ax++) for (let ay = -1; ay <= 1; ay++) { if (!ax && !ay) continue; v = m.get((gx + ax) + '|' + (gy + ay) + '|' + minute); if (v != null) return v; }
  return null;
}
function far(cs) {
  if (cs.length < 2) return false;
  if (cs.length >= 4) return true;
  const p = cs.map((c) => c.split('|').map(Number));
  for (let i = 0; i < p.length; i++) for (let j = i + 1; j < p.length; j++) if (Math.abs(p[i][0] - p[j][0]) >= 2 || Math.abs(p[i][1] - p[j][1]) >= 2) return true;
  return false;
}
// rows: { cc: [righe] }, pos: { cc: Map stazione → [lat, lon] } → Map riga → [{ cc, r }] (le copie negli altri paesi)
// treni tenuti senza dato anche con la regola dei due archivi: il valore «vincente» non è credibile (RB56 Bad Bentheim–Coevorden: +40 fisso nel feed olandese su più treni)
// Treni per cui il feed del paese non ha informazioni e scrive sempre 0 (21.12.2026): «DB Stoptrein» nel feed olandese (RB51 Dortmund–Enschede e RB64
// Münster–Enschede; sul 18.12 70 treni, mai un valore diverso da 0, mentre l'archivio tedesco li ha tutti, 16 con 3+ minuti, uno con +24). Il loro ritardo
// olandese si toglie (la soppressione resta): restano senza dato proprio e prendono quello del paese vicino (bor).
const NOINFO = { nl: /^DB Stoptrein / };
function noInfo(cc, rows, reg) {
  const re = NOINFO[cc]; if (!re || !reg || !reg.get) return 0; let n = 0;
  for (const r of rows) { if (!Array.isArray(r) || !re.test(String(r[2]))) continue; for (const k of keysOf(cc, r)) { const ev = reg.get(k); if (!ev || ev.noinfo) continue; reg.set(k, Object.assign(ev.map((e) => (e[1] && e[1][1] !== 'C' ? [e[0], [null].concat(e[1].slice(1))] : e)), { noinfo: true })); n++; } }
  return n;
}
// contorni dei paesi (js/eu-outlines.js), letti una volta: in che paese sta una fermata
let OUTL; async function outl() { if (OUTL !== undefined) return OUTL; try { const f = path.join(__dirname, '..', 'js', 'eu-outlines.js'), js = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/js/eu-outlines.js')).text(); OUTL = JSON.parse(js.slice(js.indexOf('{', js.indexOf('TB_EUOUT')), js.lastIndexOf('}') + 1)); } catch (e) { OUTL = null; console.log('contorni dei paesi non letti: ' + e.message); } return OUTL; }
const pipR = (x, y, r) => { let c = false; for (let i = 0, j = r.length - 2; i < r.length; j = i, i += 2) { const xi = r[i], yi = r[i + 1], xj = r[j], yj = r[j + 1]; if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c; } return c; };
// dentro il paese = dentro UNO QUALSIASI dei suoi anelli (dal 22.12.2026; prima a parità pari/dispari: le città-regione, che nei contorni sono un anello dentro
// l'anello del paese, risultavano fuori: Vienna, Praga, Berlino, Brema)
const inOut = (OUT, cc, p) => { const o = OUT && OUT[cc]; if (!o || !p) return false; const rings = Array.isArray(o[0]) ? o : [o]; for (const r of rings) if (pipR(p[1], p[0], r)) return true; return false; };
// all'estero = fuori dal proprio paese E dentro il contorno di un altro: una stazione sulla costa che il contorno semplificato lascia in mare (Lisboa Oriente)
// non è estera
const abroad = (OUT, cc, p) => { if (!OUT || !p || inOut(OUT, cc, p)) return false; for (const c2 in OUT) if (c2 !== cc && inOut(OUT, c2, p)) return true; return false; };
// «Zero fisso» dopo il confine (22.12.2026, European Sleeper 401 Bruxelles–Milano: «100 % puntuale, 0 minuti» con +17 e +27 nei Paesi Bassi). Il feed olandese
// a volte segue un treno fino all'estero con ritardi veri (lo stesso 401 del 20.12: +74 a Como, valori che cambiano ogni ora), altre volte dopo il confine
// lascia uno 0 che non cambia più fino all'arrivo: è «non lo so». Misura sul 18.12: 11 treni su 91 che finiscono all'estero; dei 7 con una copia in un altro
// archivio 5 avevano 10+ minuti (ICE 141 per Berlino +157, ES 453 per Praga +103); tra quelli seguiti davvero 8 su 60. Regola: il treno finisce fuori dal
// paese, l'ultimo valore prima dell'arrivo è 0 e non è cambiato per FLAT_H ore contate dall'ultima fermata nel paese → dopo 90 minuti da lì è senza dato
// (si scrive nel registro un'uscita dal feed: vale la regola GONE_MS, e il treno può prendere il ritardo dal paese vicino).
const FLATZ = { nl: 1 }, FLAT_H = process.env.FLAT_H != null ? +process.env.FLAT_H : 1.5;   // 1,5 ore dal 22.12 sera (prima 3): tra 1 e 2 ore dal confine lo zero fisso era sbagliato in 3 casi su 7 con una copia, tra 2 e 3 ore in 4 su 25, entro un'ora mai (0 su 33)
function flatZero(cc, rows, reg, pos, OUT) {
  if (!FLATZ[cc] || !FLAT_H || !reg || !reg.get || !pos || !OUT || !OUT[cc]) return 0; let n = 0;
  for (const r of rows) {
    if (!Array.isArray(r) || r.length < 10) continue;
    const m = Math.floor((r.length - 4) / 3), pl = pos.get(xbSid(r[4 + 3 * (m - 1)])); if (!pl || inOut(OUT, cc, pl)) continue;
    let home = null; for (let j = m - 1; j >= 0; j--) { const p = pos.get(xbSid(r[4 + 3 * j])); if (p && inOut(OUT, cc, p)) { home = (r[3] + r[4 + 3 * j + 2]) * 1000; break; } }
    const arr = (r[3] + r[r.length - 2]) * 1000, dep = r[3] * 1000; if (home == null) home = dep;
    for (const k of keysOf(cc, r)) {
      const ev = reg.get(k); if (!ev || !ev.length || ev.fz) continue;
      let lastI = -1, chg = 0, prev;   // ultimo evento prima dell'arrivo e ora dell'ultimo CAMBIO di valore (il battito riscrive lo stesso valore)
      for (let i = 0; i < ev.length && ev[i][0] <= arr + 15 * 60000; i++) { if (ev[i][0] < dep - 40 * 3600000) continue; const v = ev[i][1] ? JSON.stringify(ev[i][1]) : '-'; if (v !== prev) { chg = ev[i][0]; prev = v; } lastI = i; }
      if (lastI < 0) break; const lv = ev[lastI][1]; if (!lv || lv[0] !== 0 || lv[1] === 'C') break;
      const base = Math.max(chg, home); if (arr - base < FLAT_H * 3600000) break;
      const cut = base + 90 * 60000, keep = ev.filter((e) => e[0] <= base || e[0] > arr + 6 * 3600000);
      keep.push([Math.max(cut - GONE_MS, base + 1), null]); keep.sort((a, b) => a[0] - b[0]);
      reg.set(k, Object.assign(keep, { fz: 1 })); n++; break;
    }
  }
  return n;
}
const HOLD = [[['de', 'nl'], /^RB ?56\b|Bentheimer/]];
const xbHold = (cc, r, cc2, r2) => HOLD.some(([cs, re]) => cs.includes(cc) && cs.includes(cc2) && (re.test(String(r[2])) || re.test(String(r2[2]))));
// Tratto in comune tra il treno r e la sua copia r2: [partenza dalla fermata prima della prima in comune, arrivo all'ultima in comune] sul treno r, ore d'orario in secondi;
// null se non ce n'è. Stessa regola di bor (cella di ~5 km e minuto ±1). Serve al prestito dal vivo (tools/xb_build.js, worker/xb.js): il ritardo del
// vicino vale dalla prima fermata in comune fino a 45 minuti d'orario dopo l'ultima, come nel calcolo notturno (BOR_CARRY).
function xbWin(r, pa, r2, pb) {
  if (!pa || !pb) return null;
  const m = new Set(); for (let i = 4; i + 2 < r2.length; i += 3) { const p = pb.get(xbSid(r2[i])); if (!p) continue; const c = xbCell(p); m.add(c + '|' + Math.floor((r2[3] + r2[i + 1]) / 60)); m.add(c + '|' + Math.floor((r2[3] + r2[i + 2]) / 60)); }
  let t0 = null, t1 = null;
  // anche le celle accanto: la stessa stazione ha coordinate un po' diverse nei due elenchi e può cadere di là dal bordo della cella (Biasca e Castione
  // nell'elenco di Trenord: il treno S50 25589 restava senza prestito nei primi 10 minuti, 20.12.2026)
  for (let i = 4; i + 2 < r.length; i += 3) { const p = pa.get(xbSid(r[i])); if (!p) continue; const gx = Math.round(p[0] / 0.05), gy = Math.round(p[1] / 0.05); let hit = false; for (const t of [r[3] + r[i + 1], r[3] + r[i + 2]]) for (let d = -1; d <= 1 && !hit; d++) for (let ax = -1; ax <= 1 && !hit; ax++) for (let ay = -1; ay <= 1; ay++) if (m.has((gx + ax) + '|' + (gy + ay) + '|' + (Math.floor(t / 60) + d))) { hit = true; break; } if (hit) { if (t0 == null) t0 = i > 4 ? r[3] + r[i - 1] : 0; t1 = r[3] + r[i + 1]; } }   // inizio: la partenza dalla fermata PRIMA (da lì la prossima fermata è già in comune); 0 se è in comune già il capolinea di partenza (una partenza in ritardo resta dentro)
  return t0 == null ? null : [t0, t1];
}
/* Stessa STAZIONE nei due orari = due fermate a meno di XB_SAME km (gli elenchi di due paesi hanno coordinate un po' diverse). Dal 23.12.2026 serve a:
 * (a) VERSO: due treni che passano dalle stesse stazioni in ordine opposto si incrociano, non sono lo stesso treno. Le fermate «in comune» per cella e
 *     minuto hanno sempre lo stesso ordine nei due treni (sono abbinate sul minuto), quindi il verso si legge dalle stazioni, qualunque sia l'ora:
 *     S27 Baden→Bad Zurzach e la S Bad Zurzach→Waldshut si incrociano a Koblenz, e nei minuti attorno una è a Döttingen e Klingnau, l'altra a Koblenz
 *     Dorf, nella stessa cella: quattro «fermate in comune» e 22 coppie false al giorno tra Svizzera e Germania.
 * (b) treni corti con le stesse stazioni agli stessi minuti, che nei due elenchi cadono in celle diverse (S65 Sciaffusa–Jestetten: quattro fermate in 5 km,
 *     le celle in comune erano due e vicine): le fermate si ricontano per stazione, e con almeno 4 è lo stesso treno. Solo se la regola delle celle non basta. */
const XB_SAME = 0.4;
const xbKm = (a, b) => Math.hypot((a[0] - b[0]) * 111.2, (a[1] - b[1]) * 111.2 * Math.cos(a[0] * Math.PI / 180));
// coppie di fermate «stessa stazione» [[i, j]] in ordine di i; ogni fermata dell'altro treno una volta sola, la più vicina (a parità la prima)
function xbSame(ea, eb) {
  const out = [], used = new Set();
  for (let i = 0; i < ea.length; i++) { let best = -1, bd = XB_SAME; for (let j = 0; j < eb.length; j++) { if (used.has(j)) continue; const d = xbKm(ea[i][3], eb[j][3]); if (d < bd || (best < 0 && d <= bd)) { bd = d; best = j; } } if (best >= 0) { used.add(best); out.push([i, best]); } }
  return out;
}
// versi opposti: almeno due stazioni in comune e l'altro treno le fa TUTTE in ordine inverso (un giro ad anello o una sola stazione: non si decide)
function xbReversed(ea, eb) { const s = xbSame(ea, eb); if (s.length < 2) return false; for (let k = 1; k < s.length; k++) if (s[k][1] > s[k - 1][1]) return false; return true; }
// fermate alla stessa stazione nello stesso minuto ±1 (arrivo o partenza)
function xbSameMin(ea, eb) { let n = 0; for (const [i, j] of xbSame(ea, eb)) { const a = ea[i], b = eb[j]; if ([a[1], a[2]].some((m) => Math.abs(m - b[1]) <= 1 || Math.abs(m - b[2]) <= 1)) n++; } return n; }
function matchPairs(rows, pos) {
  const all = [], cells = new Map(), out = new Map();
  for (const cc in rows) for (const r of rows[cc] || []) {
    if (!Array.isArray(r) || r.length < 10) continue;
    const ev = [];
    for (let i = 4; i + 2 < r.length; i += 3) { const p = pos[cc] && pos[cc].get(xbSid(r[i])); if (p) ev.push([xbCell(p), Math.floor((r[3] + r[i + 1]) / 60), Math.floor((r[3] + r[i + 2]) / 60), p]); }
    if (ev.length < 2) continue;
    all.push({ cc, r, ev });
    for (const e of ev) (cells.get(e[0]) || cells.set(e[0], new Set()).get(e[0])).add(cc);
  }
  const idx = new Map();   // solo le celle servite dagli orari di almeno due paesi
  all.forEach((x, n) => { x.n = n; for (const e of x.ev) if (cells.get(e[0]).size > 1) for (const m of e[1] === e[2] ? [e[1]] : [e[1], e[2]]) { const k = e[0] + '|' + m; (idx.get(k) || idx.set(k, []).get(k)).push(n); } });
  const put = (a, b) => { (out.get(a.r) || out.set(a.r, []).get(a.r)).push({ cc: b.cc, r: b.r }); };
  for (const x of all) {
    const hit = new Map();   // altro treno → celle delle fermate in comune
    for (const e of x.ev) {
      if (cells.get(e[0]).size < 2) continue;
      const seen = new Set();
      for (const m of e[1] === e[2] ? [e[1]] : [e[1], e[2]]) for (let d = -1; d <= 1; d++) for (const n of idx.get(e[0] + '|' + (m + d)) || []) if (n > x.n && all[n].cc !== x.cc && !seen.has(n)) { seen.add(n); (hit.get(n) || hit.set(n, []).get(n)).push(e[0]); }
    }
    for (const [n, cs] of hit) {
      const y = all[n], need = 0.5 * Math.min(x.ev.length, y.ev.length);
      if (cs.length < need || xbOdd(x.r[2], y.r[2])) continue;
      let ok = far(cs);
      if (!ok && cs.length >= 2) { const m = xbSameMin(x.ev, y.ev); ok = m >= 4 && m >= need; }   // (b)
      if (ok && !xbReversed(x.ev, y.ev)) { put(x, y); put(y, x); }                                 // (a)
    }
  }
  return out;
}
// Numero del treno dalla copia nel paese vicino (bor.num nel calcolo notturno, tools/xb_build.js per la mappa dal vivo)
const pairShared = (r, pa, r2, pb) => {
    const m = new Set(); for (let i = 4; i + 2 < r2.length; i += 3) { const p = pb.get(xbSid(r2[i])); if (!p) continue; const c = xbCell(p); m.add(c + '|' + Math.floor((r2[3] + r2[i + 1]) / 60)); m.add(c + '|' + Math.floor((r2[3] + r2[i + 2]) / 60)); }
    let n = 0;
    for (let i = 4; i + 2 < r.length; i += 3) { const p = pa.get(xbSid(r[i])); if (!p) continue; const gx = Math.round(p[0] / 0.05), gy = Math.round(p[1] / 0.05); let hit = false; for (const t of [r[3] + r[i + 1], r[3] + r[i + 2]]) for (let d = -1; d <= 1 && !hit; d++) for (let ax = -1; ax <= 1 && !hit; ax++) for (let ay = -1; ay <= 1; ay++) if (m.has((gx + ax) + '|' + (gy + ay) + '|' + (Math.floor(t / 60) + d))) { hit = true; break; } if (hit) n++; }
    return n;
  };
const pairSpan = (r) => [r[3] + r[6], r[3] + r[r.length - 2]];
function pairNum(pairs, posOf, cc, r, numFn) {
    const pa = posOf(cc), f = numFn || ((c, name) => { const m = String(name || '').replace(/^[^|]*\|/, '').match(/(\d+)(?:\/\d+)?\D*$/); return m ? +m[1] : null; });
    let n = null; const [a0, a1] = pairSpan(r);
    for (const o of pairs.get(r) || []) {
      if (o.cc === 'ch' || o.cc === 'de' || o.cc === cc) continue;
      const v = f(o.cc, o.r[2]); if (!v) continue;
      const pb = posOf(o.cc);
      const sib = (pairs.get(o.r) || []).filter((q) => q.cc === cc && q.r !== r && Math.min(a1, pairSpan(q.r)[1]) - Math.max(a0, pairSpan(q.r)[0]) > 300);
      if (sib.length) { if (!pa || !pb) return null; const mine = pairShared(r, pa, o.r, pb); if (sib.some((q) => pairShared(q.r, pa, o.r, pb) >= mine)) continue; }
      if (n != null && n !== v) return null; n = v;
    }
    return n;
  }
// tutto il giorno in memoria: per ogni paese orario, registro e posizioni delle stazioni; poi le coppie di confine.
// → { S: { cc: { tt, text, rows, reg, pos, err } }, bor(cc, riga) → { d: ritardo all'ultima fermata, dl: per fermata, from: paese vicino } | null }
// Svizzera come FONTE del prestito (dal 25.11.2026 sera): i treni svizzeri verso Italia, Germania, Austria e Francia danno il loro ritardo alla copia nell'orario
// del paese vicino (gli EC Milano–Zurigo, che il feed italiano non ha). Il contrario non serve: il feed svizzero copre già i suoi treni.
// Orario ?c=2 → righe del formato comune: codice «ch:<trip_id>», stazione = numero UIC, e r.seq = stop_sequence di ogni fermata (i ritardi svizzeri sono per sequenza).
function chMid(day) { const utc = Date.UTC(+day.slice(0, 4), +day.slice(4, 6) - 1, +day.slice(6, 8)); return (utc - +new Date(utc).toLocaleString('en-GB', { timeZone: 'Europe/Zurich', hour: '2-digit', hour12: false }) * 3600000) / 1000; }
function chRows(tt, day) {
  const S = tt.stops || [], mid = chMid(day), rows = [], pos = new Map();
  for (const s of S) if (s && s[2] != null) pos.set(String(s[0]), [+s[2], +s[3]]);
  for (const t of tt.trips || []) {
    if (t[1] === 'BAT') continue;
    const f = t[4] || []; if (f.length < 8) continue;
    const t0 = mid + f[2], r = ['ch:' + t[3], String(t[2] || ''), String(t[0] || t[1] || ''), t0], seq = [];
    for (let i = 0; i + 3 < f.length; i += 4) { const s = S[f[i]]; r.push(String(s ? s[0] : f[i]), mid + f[i + 1] - t0, mid + f[i + 2] - t0); seq.push(f[i + 3]); }
    r[5] = 0; Object.defineProperty(r, 'seq', { value: seq });
    rows.push(r);
  }
  return { rows, pos };
}
// registro degli arrivi (rta:) → ultimo stato di ogni corsa del giorno: Map trip_id → [chiave, ora, soppressa, [[sequenza, ritardo s]]]
// Tra due versioni dell'orario lo stesso trip_id può indicare un ALTRO treno (21.12.2026: 5998 id in comune tra la versione del 15 e quella del 19.12 con
// un treno diverso, 1215 con lo stesso). Con più versioni nello stesso giorno (tt.old = fetta di prima del cambio, tt.next = domani) ogni riga del
// registro va quindi al treno di oggi il cui orario contiene l'ora della riga: il treno con quell'id nella fetta di oggi, oppure il treno di oggi con la
// stessa firma del treno che ha quell'id nell'altra versione. Va fatto riga per riga, PRIMA di tenere l'ultima per id (le due righe sono treni diversi).
function chResolve(tt, rows, day) {
  const mid = chMid(day), own = new Map((tt.trips || []).map((t) => [String(t[3]), t]));
  const sig = (T, t) => { const f = t[4] || [], S = T.stops || [], u = (i) => String(S[f[i]] ? S[f[i]][0] : f[i]); return f.length < 8 ? '' : u(0) + '|' + f[2] + '|' + u(f.length - 4) + '|' + f[f.length - 3] + '|' + f.length / 4; };
  const bySig = new Map(); for (const t of tt.trips || []) { const k = sig(tt, t); if (k) bySig.set(k, bySig.has(k) ? null : t); }
  const alts = [tt.old, tt.next].filter((n) => n && n.trips).map((n) => [n, new Map(n.trips.map((t) => [String(t[3]), t]))]);
  // distanza (s) dell'ora della riga dall'intervallo in cui il treno può uscire dal feed: da mezz'ora prima della partenza a due ore dopo l'arrivo
  const off = (t, ts) => { const f = t[4] || []; if (f.length < 8) return Infinity; const a = mid + f[2] - 1800, z = mid + f[f.length - 3] + 7200; return ts < a ? a - ts : ts > z ? ts - z : 0; };
  let n = 0;
  for (const r of rows) {
    const id = r[0], x = r[1]; if (Array.isArray(x[4]) || !(x[1] > 1e9)) continue;
    const o = own.get(id); let best = null, bd = o ? off(o, x[1]) : Infinity, bn = null;
    if (o && bd === 0) continue;
    for (const [nx, byId] of alts) { const m = byId.get(id); if (!m) continue; const t = bySig.get(sig(nx, m)); if (!t || t === o) continue; const d = off(t, x[1]); if (d < bd) { bd = d; best = t; bn = m; } }
    if (!best) continue;
    const fn = bn[4], ft = best[4], sq = new Map(); for (let i = 3; i < fn.length; i += 4) sq.set(fn[i], ft[i]);
    const tid = String(best[3]); r[0] = tid; r[1] = [tid + '|' + day, x[1], x[2], (x[3] || []).filter((q) => sq.has(q[0])).map((q) => [sq.get(q[0]), q[1]])]; n++;
  }
  return n;
}
function chLast(text, day, tt) {
  const last = new Map(), rows = [];
  for (const l of String(text || '').split('\n')) {
    if (!l || l[0] !== '[') continue;
    let x; try { x = JSON.parse(l); } catch (e) { continue; }
    const k = String(x[0]), b = k.lastIndexOf('|'); if (b < 0 || k.slice(b + 1) !== day) continue;
    rows.push([k.slice(0, b), x]);
  }
  if (tt && (tt.old || tt.next)) chResolve(tt, rows, day);
  for (const [id, x] of rows) { const o = last.get(id); if (!o || x[1] >= o[1]) last.set(id, x); }
  if (tt) { chAlias(tt, last, day); chAdded(tt, last, day); }
  // Come negli altri paesi (GONE_MS): un treno visto l'ultima volta più di 90 minuti prima del suo arrivo (contando il ritardo) non ha un ritardo noto
  // all'arrivo. Il 18.12 erano 173 con 30 minuti, 125 dei quali visti solo PRIMA della partenza e contati in orario (IR90 per Genève-Aéroport: partenza 05:22,
  // arrivo 08:05, ultimo stato 07:07). Dal 20.12.2026.
  if (tt && GONE_MS) {
    const utc = Date.UTC(+day.slice(0, 4), +day.slice(4, 6) - 1, +day.slice(6, 8)), mid = (utc - +new Date(utc).toLocaleString('en-GB', { timeZone: 'Europe/Zurich', hour: '2-digit', hour12: false }) * 3600000) / 1000;
    for (const t of tt.trips || []) {
      const id = String(t[3]), x = last.get(id), f = t[4] || []; if (!x || x[2] || f.length < 8 || !(x[1] > 1e9)) continue;   // x[1] = ora del feed (epoch s)
      const st = x[3] || [], d = st.length ? Math.max(0, st[st.length - 1][1] || 0) : 0;
      if (x[1] < mid + f[f.length - 3] + d - GONE_MS / 1000) last.delete(id);
    }
  }
  return last;
}
// Cambio di versione dell'orario a metà giornata (visto il 3.12.2026 alle 14:50: da quel momento il feed usa i trip_id della nuova versione, due
// terzi diversi): le corse del pomeriggio stanno nel registro con un id che l'orario del giorno non ha. Lo stesso id sta però nell'orario del
// giorno DOPO (tt.next, costruito dalla versione nuova): da lì si prendono fermate e orari e si ritrova il treno di oggi con la stessa firma
// (prima fermata, ora di partenza, ultima fermata, ora d'arrivo, numero di fermate). I ritardi passano a lui, fermata per fermata.
// Dal 8.12.2026 il lavoro ch-tt rifà SUBITO la fetta di oggi con la versione nuova: allora è il registro del MATTINO ad avere id che la fetta non ha
// (17 e 21.12.2026: Svizzera al 53 %). La fetta di prima resta come «<giorno>o» (tt.old, worker/live.js ?keep=1) e si usa allo stesso modo.
function chAlias(tt, last, day) { let n = 0; for (const nx of [tt.old, tt.next]) n += chAlias1(tt, last, day, nx); return n; }
function chAlias1(tt, last, day, nx) {
  if (!nx || !nx.trips) return 0;
  const have = new Set((tt.trips || []).map((t) => String(t[3])));
  const miss = []; for (const [id, x] of last) if (!have.has(id) && !Array.isArray(x[4])) miss.push(id);
  if (!miss.length) return 0;
  const sig = (T, t) => { const f = t[4] || [], S = T.stops || [], u = (i) => String(S[f[i]] ? S[f[i]][0] : f[i]); return f.length < 8 ? '' : u(0) + '|' + f[2] + '|' + u(f.length - 4) + '|' + f[f.length - 3] + '|' + f.length / 4; };
  const bySig = new Map(); for (const t of tt.trips || []) { const k = sig(tt, t); if (k) bySig.set(k, bySig.has(k) ? null : t); }   // firma doppia: non si sa quale, niente
  const byId = new Map(nx.trips.map((t) => [String(t[3]), t]));
  let done = 0;
  for (const id of miss) {
    const n = byId.get(id); if (!n) continue;
    const t = bySig.get(sig(nx, n)); if (!t) continue;
    const tid = String(t[3]), x = last.get(id), own = last.get(tid);
    if (own && !(x[1] > own[1])) continue;                     // il treno ha già uno stato più recente col suo id
    const fn = n[4], ft = t[4], sq = new Map(); for (let i = 3; i < fn.length; i += 4) sq.set(fn[i], ft[i]);   // stop_sequence della versione nuova → di oggi (stessa posizione)
    last.set(tid, [tid + '|' + day, x[1], x[2], (x[3] || []).filter((q) => sq.has(q[0])).map((q) => [sq.get(q[0]), q[1]])]); last.delete(id); done++;
  }
  return done;
}
// Corse AGGIUNTE dal feed (non nell'orario statico: treni di orari modificati per lavori, straordinari): il registro le scrive con il loro id
// («…sjyid…») e, dal 5.12.2026, con le fermate nel quinto campo [[UIC, ora programmata s, ritardo d'arrivo s|null]]. Il treno dell'orario che
// sostituiscono non compare nel feed, quindi restava senza dato. Qui ogni corsa aggiunta si riporta al treno dell'orario con le stesse fermate
// allo stesso minuto (almeno 2 e il 60 %, come js/rt-added.js), se quel treno non ha già una sua riga: i ritardi vanno alle sue fermate.
// Una corsa aggiunta senza treno dell'orario (treno straordinario), o che affianca un treno dell'orario che ha già la sua riga con un percorso
// diverso (treno in due parti), finisce in last.extra = [{ id, n: nome, s: [[UIC, ora s, ritardo s|null]] }]: riepilogo e storico la contano come treno a sé.
function chAdded(tt, last, day) {
  const add = []; for (const [id, x] of last) if (Array.isArray(x[4]) && x[4].length > 1 && !x[2]) add.push([id, x]);
  if (!add.length) return 0;
  const S = tt.stops || [], mid = chMid(day), idx = new Map(), list = [];
  const put = (k, n) => { const v = idx.get(k); if (v) { if (v[v.length - 1] !== n) v.push(n); } else idx.set(k, [n]); };
  for (const t of tt.trips || []) {
    const f = t[4] || []; if (t[1] === 'BAT' || f.length < 8) continue;
    const n = list.length; list.push(t);
    for (let k = 0; k + 3 < f.length; k += 4) { const u = String(S[f[k]] ? S[f[k]][0] : f[k]); put(u + ':' + Math.floor((mid + f[k + 1]) / 60), n); put(u + ':' + Math.floor((mid + f[k + 2]) / 60), n); }
  }
  let done = 0; const mapped = new Set(), known = new Set(S.map((q) => String(q[0]))), extra = last.extra = [];
  const more = (id, x, nm) => { const s = x[4].filter((q) => known.has(String(q[0]))); if (s.length > 1 && s.some((q) => q[2] != null)) { const num = /:(\d+)-\d+_\d{8}$/.exec(id); extra.push({ id, n: nm || (num ? 'EXT ' + num[1] : 'EXT'), s }); } };
  for (const [aid, x] of add) {
    const s = x[4], cnt = new Map();
    for (const q of s) { const v = idx.get(q[0] + ':' + Math.floor(q[1] / 60)); if (v) for (const n of v) cnt.set(n, (cnt.get(n) || 0) + 1); }
    let best = -1, bc = 0; for (const [n, c] of cnt) if (c > bc) { bc = c; best = n; }
    if (best < 0) { more(aid, x); continue; }
    const t = list[best], f = t[4], nM = f.length / 4;
    if (bc < 2 || bc < 0.6 * Math.min(nM, s.length)) { more(aid, x); continue; }
    if (mapped.has(String(t[3]))) continue;                                   // un'altra corsa aggiunta ha già dato i ritardi a questo treno
    // il treno dell'orario ha già la sua riga: se la corsa aggiunta copre gran parte del suo percorso è lo stesso treno con un nuovo id (il feed lo ha
    // sostituito durante il giorno) e vale lo stato più recente; se ne copre solo un pezzo è la seconda parte di un treno diviso: treno a sé
    const own = last.get(String(t[3]));
    if (own && bc < 0.6 * nM) { more(aid, x, String(t[0] || t[1] || '')); continue; }
    if (own && !(x[1] > own[1])) continue;
    const dl = [];
    for (let k = 0; k + 3 < f.length; k += 4) { const u = String(S[f[k]] ? S[f[k]][0] : f[k]), q = s.find((y) => String(y[0]) === u); if (q && q[2] != null) dl.push([f[k + 3], q[2]]); }
    if (!dl.length) continue;
    last.set(String(t[3]), [t[3] + '|' + day, x[1], 0, dl]); mapped.add(String(t[3])); done++;
  }
  return done;
}
function chStops(r, last) {
  const x = last && last.get(String(r[0]).slice(3)); if (!x || x[2] || !r.seq) return null;
  const bySeq = new Map((x[3] || []).map((q) => [q[0], Math.round(q[1] / 60)])), dl = []; let cur = null;
  for (const q of r.seq) { if (bySeq.has(q)) cur = bySeq.get(q); dl.push(cur != null && cur >= -60 && cur <= 600 ? cur : null); }
  return dl;
}
const XB_NO = { uk: 1, ie: 1 };   // fuori dal prestito: nessun confine con una copia. La Svizzera entra solo come fonte (chi la riceve è il paese vicino)
async function dayData(ccs, day, dir, noreg) {
  const S = {}; pzOn(day);
  if (ccs.includes('pl') && !PLX.size) try { await plxLoad(); } catch (e) { console.log('ATTENZIONE: elenco delle fermate estere polacche non letto (' + e.message + '): vale solo la regola della Lituania'); }
  for (const cc of ccs) {
    const s = S[cc] = {};
    try {
      s.tt = dir ? JSON.parse(fs.readFileSync(path.join(dir, 'tt-' + cc + '.json'), 'utf8')) : await (await get(SITE + '/api/live/tt/' + (cc === 'ch' ? day + '?c=2' : cc + '-' + day + '?v=1'))).json();
      s.text = noreg ? '' : dir ? fs.readFileSync(path.join(dir, 'reg-' + cc + '.txt'), 'utf8') : await (await get(SITE + '/api/social/dl/' + cc + '/day/' + day + '?to=' + toHour(day), true)).text();
      if (cc !== 'ch') {
        s.rows = realRows(cc, s.tt.t);
        // altri codici dello stesso treno nel feed dei ritardi (campo «alt» della fetta: Spagna, gemelli e parti di Cercanías/Rodalies, tools/tt_dups.py)
        if (s.tt.alt) { let na = 0; for (const r of s.rows) { const a = Array.isArray(r) && s.tt.alt[r[0]]; if (a && a.length) { r.alt = (r.alt || []).concat(a.map(String)); na++; } } if (na) console.log(cc, 'corse con altri codici dello stesso treno:', na); }
        // fetta di prima, se l'orario del giorno è stato rifatto a giornata iniziata (aliasOld)
        try { let old = null; if (dir) { const f = path.join(dir, 'tt-' + cc + '-old.json'); if (fs.existsSync(f)) old = JSON.parse(fs.readFileSync(f, 'utf8')); } else { const r3 = await fetch(SITE + '/api/live/tt/' + cc + '-' + day + 'o?v=1', { headers: { 'User-Agent': 'railpulse-dl-day' } }); if (r3.ok) old = await r3.json(); } if (old && old.t) console.log(cc, 'fetta di prima: corse ritrovate col codice di prima', aliasOld(s.rows, realRows(cc, old.t)), 'su', old.t.length); } catch (e) { /* senza: restano i codici di oggi */ }
        s.reg = await regOf(cc, s.text, day, dir); noInfo(cc, s.rows, s.reg); try { s.pos = await stationsOf(cc); } catch (e) { s.pos = null; } s.flat = flatZero(cc, s.rows, s.reg, s.pos, await outl()); if (s.flat) console.log(cc, 'zero fisso dopo il confine: tolto a', s.flat, 'treni'); s.cut = cutRows(cc, s.rows, s.pos, await outl()); }
      else {
        // orario del giorno dopo: serve a ritrovare i treni quando il feed cambia versione dell'orario a metà giornata (chAlias)
        if (!dir) try { const nd = new Date(Date.UTC(+day.slice(0, 4), +day.slice(4, 6) - 1, +day.slice(6, 8)) + 86400000).toISOString().slice(0, 10).replace(/-/g, ''); const r2 = await get(SITE + '/api/live/tt/' + nd + '?c=2'); s.tt.next = await r2.json(); } catch (e) { /* senza: resta l'abbinamento per id */ }
        // fetta di prima del cambio di versione (se c'è stato): i treni del mattino hanno i suoi id
        try { if (dir) { const f = path.join(dir, 'tt-ch-old.json'); if (fs.existsSync(f)) s.tt.old = JSON.parse(fs.readFileSync(f, 'utf8')); } else { const r3 = await fetch(SITE + '/api/live/tt/' + day + 'o?c=2', { headers: { 'User-Agent': 'railpulse-dl-day' } }); if (r3.ok) s.tt.old = await r3.json(); } } catch (e) { /* senza: come prima */ }
        const c = chRows(s.tt, day); s.rows = c.rows; s.pos = c.pos; s.last = chLast(s.text, day, s.tt);
      }
    } catch (e) { s.err = e; }
  }
  const rows = {}, pos = {};
  for (const cc of ccs) if (!XB_NO[cc] && S[cc].rows && S[cc].pos) { rows[cc] = S[cc].rows; pos[cc] = S[cc].pos; }
  const pairs = Object.keys(rows).length > 1 ? matchPairs(rows, pos) : new Map();
  // 45 minuti dal 20.12.2026 (prima 30). Misurato sul 18.12 dove il treno ha anche il dato proprio: tra 30 e 45 minuti d'orario dopo l'ultima fermata in comune
  // l'errore è lo stesso che sotto i 30 (84 % entro 3 minuti, 7 % oltre 10); tra 45 e 60 sale (60 % e 17 %). Con 45 hanno un ritardo 110 treni in più al giorno
  // (Øresundståg fino a Østerport, EC dalla Svizzera fino a Milano).
  const BOR_CARRY = process.env.BOR_CARRY != null ? +process.env.BOR_CARRY : 45 * 60;   // 0 = senza limite (regola di prima)
  const bor = (cc, r) => {
    const list = pairs.get(r), pa = S[cc] && S[cc].pos; if (!list || !pa) return null;
    for (const o of list) {
      const s2 = S[o.cc]; if (!s2 || !s2.pos || (o.cc === 'ch' ? !s2.last : !s2.reg)) continue;
      const fx = bor.fix ? bor.fix(o.cc, o.r) : null; if (fx && fx.hold) continue;   // la copia da cui si presta è già corretta con il terzo archivio (prima: se in disaccordo non si prestava)
      const dlB = fx ? fx.dl : o.cc === 'ch' ? chStops(o.r, s2.last) : perStop(o.cc, o.r, s2.reg, GPS[o.cc] ? s2.pos : null); if (!dlB || dlB.every((v) => v == null)) continue;
      const m = new Map();   // «cella|minuto» della copia → ritardo lì
      for (let i = 4, j = 0; i + 2 < o.r.length; i += 3, j++) { const p = s2.pos.get(xbSid(o.r[i])); if (!p || dlB[j] == null) continue; const c = xbCell(p); m.set(c + '|' + Math.floor((o.r[3] + o.r[i + 1]) / 60), dlB[j]); m.set(c + '|' + Math.floor((o.r[3] + o.r[i + 2]) / 60), dlB[j]); }
      const n = Math.floor((r.length - 4) / 3), dl = new Array(n).fill(null); let cur = null, curT = 0;
      for (let i = 4, j = 0; j < n; i += 3, j++) {
        const p = pa.get(xbSid(r[i]));
        if (p) { for (const t of [r[3] + r[i + 1], r[3] + r[i + 2]]) for (let d = -1; d <= 1; d++) { const v = xbNear(m, p, Math.floor(t / 60) + d); if (v != null) { cur = v; curT = t; } } }
        // dopo l'ultima fermata in comune l'ultimo ritardo noto vale solo per BOR_CARRY secondi d'orario (stima): oltre non lo sappiamo. Senza questo limite lo
        // Snälltåget 307 nell'archivio danese prendeva ad Amburgo il ritardo di Malmö, ultima fermata della copia svedese (visto il 19.12.2026 rifacendo il 17.12)
        dl[j] = cur != null && (!BOR_CARRY || r[3] + r[i + 1] - curT <= BOR_CARRY) ? cur : null;
      }
      if (dl[n - 1] != null) return { d: dl[n - 1], dl, from: o.cc };   // senza il ritardo all'arrivo il prestito non vale: il treno resta senza dato
    }
    return null;
  };
  /* Due archivi che danno per lo STESSO treno, alla stessa fermata, ritardi propri diversi di CLASH_MIN minuti o più: uno dei due è sbagliato e non si può
   * sapere quale (il feed del paese in cui il treno sta per entrare scrive spesso uno 0 di comodo: ICE 146 del 18.12.2026, Paesi Bassi 0 e Germania +84),
   * quindi quel treno resta SENZA DATO in tutti e due. Misura sul 18.12: 109 treni su 106'545. CLASH_MIN=0 (ambiente) = regola spenta. */
  const CLASH_MIN = process.env.CLASH_MIN != null ? +process.env.CLASH_MIN : 10, ownDl = new Map();
  const own = (cc, r) => { if (!ownDl.has(r)) { const q = S[cc]; ownDl.set(r, cc === 'ch' ? (q.last ? chStops(r, q.last) : null) : (q.reg ? perStop(cc, r, q.reg, GPS[cc] ? q.pos : null) : null)); } return ownDl.get(r); };
  bor.clash = (cc, r) => {
    const list = pairs.get(r), pa = S[cc] && S[cc].pos; if (!CLASH_MIN || !list || !pa) return false;
    const da = own(cc, r); if (!da) return false;
    for (const o of list) {
      const s2 = S[o.cc]; if (!s2 || !s2.pos) continue; const db = own(o.cc, o.r); if (!db) continue;
      const m = new Map(); for (let i = 4, j = 0; i + 2 < o.r.length; i += 3, j++) { const p = s2.pos.get(xbSid(o.r[i])); if (p && db[j] != null) m.set(xbCell(p) + '|' + Math.floor((o.r[3] + o.r[i + 1]) / 60), db[j]); }
      for (let i = 4, j = 0; i + 2 < r.length; i += 3, j++) { const p = pa.get(xbSid(r[i])); if (!p || da[j] == null) continue; for (let d = -1; d <= 1; d++) { const v = xbNear(m, p, Math.floor((r[3] + r[i + 1]) / 60) + d); if (v != null && Math.abs(v - da[j]) >= CLASH_MIN) return true; } }
    }
    return false;
  };
  // ── Due archivi con il dato per lo stesso treno (dal 20.12.2026, deciso dal titolare dopo aver visto i 63 treni Germania–Paesi Bassi del 18.12, uno per uno:
  // tools/revisione-confine-de-nl-2026-12-18.md). Prima, con 10+ minuti di differenza a una fermata in comune, il treno restava SENZA DATO in tutti e due
  // gli archivi (432 righe al giorno). Ma dove tutti e due danno un ritardo concordano; il disaccordo è quasi sempre «uno dice 0, l'altro un ritardo», e lo 0
  // è il feed che il treno non lo vede ancora o non lo vede più (ICE 146 per Hengelo: tedesco +84, olandese 0 anche in casa, alla prima fermata dopo il
  // confine). Regola, fermata per fermata: differenza sotto 10 minuti → il proprio valore; uno a zero (≤ 1) e l'altro con 10+ → vale il ritardo; due ritardi
  // diversi → vale il feed del paese in cui sta la fermata. Dopo l'ultima fermata in comune il valore preso dal vicino vale per BOR_CARRY, poi niente.
  let OUT = null;
  try { const f = path.join(__dirname, '..', 'js', 'eu-outlines.js'), js = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/js/eu-outlines.js')).text(); OUT = JSON.parse(js.slice(js.indexOf('{', js.indexOf('TB_EUOUT')), js.lastIndexOf('}') + 1)); } catch (e) { console.log('contorni dei paesi non letti: tra due ritardi diversi vale il proprio (' + e.message + ')'); }
  const pipR = (x, y, r) => { let c = false; for (let i = 0, j = r.length - 2; i < r.length; j = i, i += 2) { const xi = r[i], yi = r[i + 1], xj = r[j], yj = r[j + 1]; if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c; } return c; };
  const inCc = (cc, p) => { const o = OUT && OUT[cc]; if (!o || !p) return false; const rings = Array.isArray(o[0]) ? o : [o]; for (const r of rings) if (pipR(p[1], p[0], r)) return true; return false; };   // uno qualsiasi degli anelli (città-regione)
  // treni tenuti senza dato anche con la regola nuova: il valore «vincente» non è credibile (RB56 Bad Bentheim–Coevorden: +40 fisso nel feed olandese su più treni)
  const fixed = new Map();
  bor.fix = (cc, r) => {
    if (fixed.has(r)) return fixed.get(r);
    let res = null;
    const list = pairs.get(r), pa = S[cc] && S[cc].pos, da = list && pa && CLASH_MIN ? own(cc, r) : null;
    if (da) for (const o of list) {
      const s2 = S[o.cc]; if (!s2 || !s2.pos) continue; const db = own(o.cc, o.r); if (!db) continue;
      // Polonia: oltre la prima fermata estera il feed non sa niente e il valore è solo l'ultimo polacco portato avanti: qui non conta (RB93 a Cottbus: tedesco 0,
      // polacco +32 «portato» dal confine → vinceva il +32)
      const plc = (c2, row, i, ps) => c2 === 'pl' && (inLt(ps.get(String(row[i]))) || (PLX.has(String(row[i])) && (i === 4 || PLX.has(String(row[i - 3])))));
      const m = new Map(); for (let i = 4, j = 0; i + 2 < o.r.length; i += 3, j++) { const p = s2.pos.get(xbSid(o.r[i])); if (p && db[j] != null && !plc(o.cc, o.r, i, s2.pos)) m.set(xbCell(p) + '|' + Math.floor((o.r[3] + o.r[i + 1]) / 60), db[j]); }
      const n = da.length, dl = da.slice(); let ch = false, cur = null, curT = 0;
      for (let i = 4, j = 0; j < n; i += 3, j++) {
        const p = pa.get(xbSid(r[i])), t = r[3] + r[i + 1]; let b = null;
        if (p) for (let d = -1; d <= 1 && b == null; d++) { const v = xbNear(m, p, Math.floor(t / 60) + d); if (v != null) b = v; }
        const a = plc(cc, r, i, pa) ? null : da[j];
        if (b == null) {   // fermata non in comune: se alla fermata prima ha vinto il vicino e qui il proprio feed è ancora a zero, il valore del vicino vale per BOR_CARRY
          if (cur != null && (a == null || a <= 1)) { dl[j] = !BOR_CARRY || t - curT <= BOR_CARRY ? cur : null; ch = true; }
          continue;
        }
        if (a == null) { dl[j] = b; cur = b; curT = t; ch = true; continue; }
        if (Math.abs(a - b) < CLASH_MIN) { cur = null; continue; }
        let take;
        if (a <= 1 && b >= CLASH_MIN) take = 'b'; else if (b <= 1 && a >= CLASH_MIN) take = 'a';
        else take = inCc(o.cc, p) && !inCc(cc, p) ? 'b' : 'a';
        if (take === 'b') { dl[j] = b; cur = b; curT = t; ch = true; } else cur = null;
      }
      if (ch) { res = { dl, d: dl[n - 1], end: dl[n - 1] !== da[n - 1], from: o.cc, hold: xbHold(cc, r, o.cc, o.r) }; break; }
    }
    fixed.set(r, res); return res;
  };
  // Numero del treno dalla copia nel paese vicino (dal 22.12.2026): in Germania l'orario ha solo la linea («RJ», «ECE 75») e il numero arriva da DB; quando DB non
  // abbina la corsa (RJ 382 Praga–Copenaghen, nell'orario tedesco a pezzi) vale il numero dell'altro archivio, se tutte le copie che ne hanno uno dicono lo stesso.
  // Non dalla Svizzera né dalla Germania: lì il numero nel nome è la linea.
  // Treni accoppiati (RE19 per Arnhem e per Bocholt, insieme fino a Wesel, sono due righe tedesche abbinate allo stesso treno olandese): tra le righe dello stesso
  // paese abbinate alla stessa copia che viaggiano nelle stesse ore, il numero va solo a quella con più fermate in comune; a parità a nessuna. I pezzi di un treno
  // spezzato (RJ 382) vengono uno dopo l'altro e lo prendono tutti. numFn(paese, nome) → numero: chi chiama può passare quello dei nomi ripuliti (trnShow).
  bor.num = (cc, r, numFn) => pairNum(pairs, (c) => S[c] && S[c].pos, cc, r, numFn);
  return { S, bor, pairs };
}
// Lo stesso treno negli orari di due paesi (Leo Express 414: Polonia e Cechia) sta una volta sola tra i ritardi più grandi: resta la voce col ritardo maggiore.
// ROWOF: voce dell'elenco → riga dell'orario (non si salva); pairs: le copie di confine di matchPairs. top deve essere già in ordine di ritardo.
const ROWOF = new WeakMap();
function dedupeTop(top, pairs) {
  // 28.11.2026: anche lo stesso treno spezzato in due pezzi nell'orario di UN paese (RJX 60 «→ Freilassing» e «→ München» nell'orario austriaco, tutti e due +162):
  // stesso paese e stesso nome, un pezzo finisce nella stazione in cui l'altro comincia, entro 30 minuti. Resta il primo (ritardo più grande).
  const taken = new Set(), kept = [];
  const first = (r) => [String(r[4]), r[3] + (r[6] || 0)], last = (r) => [String(r[r.length - 3]), r[3] + r[r.length - 2]];
  const joined = (a, b) => { const e = last(a), f = first(b); return e[0] === f[0] && Math.abs(e[1] - f[1]) <= 1800; };
  return top.filter((t) => {
    const r = ROWOF.get(t); if (!r) return true;
    if ((pairs.get(r) || []).some((o) => taken.has(o.r))) return false;
    if (kept.some((k) => k[0][0] === t[0] && k[0][1] === t[1] && (joined(k[1], r) || joined(r, k[1])))) return false;
    taken.add(r); kept.push([t, r]); return true;
  });
}
function add(s, top, d, item, key) {   // top = [paese, treno, destinazione, minuti, chiave per /train]
  s[1]++; s[d < 2 ? 3 : d <= 5 ? 4 : 5]++;
  if (d <= 1) s[6]++; if (d <= 3) s[7]++; if (d <= 5) s[8]++; if (d <= 15) s[9]++;
  s[10] += Math.max(0, d);
  if (d >= 30) top.push(key ? [...item, d, key] : [...item, d]);
}
// Gran Bretagna (dal 25.11.2026): gli eventi delle bacheche («b:<operatore>|<capolinea>|<arrivo>», log/index.js) si uniscono a quelli
// dell'istantanea oraria (rid) della stessa corsa, in ordine di tempo: per ogni fermata vale l'ultimo ritardo visto, da qualunque fonte.
function boardKey(r) { return 'b:' + String(r[2]).split('|')[0] + '|' + r[r.length - 3] + '|' + (r[3] + r[r.length - 2]); }   // r[2] = «GR» o, dal 25.11.2026, «GR|1S12» (impresa e headcode)
function joinUk(rows, reg) {
  // La chiave delle bacheche («impresa|capolinea|arrivo») è in comune tra treni diversi (939 su 23'000 il 18.12: LM 1Y19 da Euston e LM 2E16 da Kings
  // Norton arrivano a Birmingham alla stessa ora): prima i ritardi di UNO finivano su tutti e due. Ora una chiave in comune non si usa: a quei treni resta
  // l'istantanea oraria, che è per treno (dal 20.12.2026).
  const cnt = new Map(); for (const r of rows) if (Array.isArray(r) && r.length >= 10) { const k = boardKey(r); cnt.set(k, (cnt.get(k) || 0) + 1); }
  for (const r of rows) {
    if (!Array.isArray(r) || r.length < 10) continue;
    const bk = boardKey(r), b = cnt.get(bk) === 1 ? reg.get(bk) : null; if (!b) continue;
    const rid = String(r[0]).replace(/^uk:/, ''), a = reg.get(rid);
    // Dove le bacheche hanno il treno valgono solo loro (dal 20.12.2026): l'istantanea è lo stato dell'inizio dell'ora, letto 10–15 minuti dopo, e unita
    // per ora di lettura copriva una bacheca più recente. Misurato sul 18.12 contro 7873 arrivi reali: errore di 5+ minuti 2,2 % con l'unione, 1,8 % così
    // (sole bacheche 0,9 %, sola istantanea 12,5 %). L'istantanea resta per i treni che le bacheche non hanno.
    reg.set(rid, b.some((e) => e[1]) || !a ? b.slice() : a.concat(b).sort((x, y) => x[0] - y[0]));
  }
  return reg;
}
function summarize(cc, rows, reg, pos, bor) {
  const top = []; let nx = 0, nb = 0, nc = 0, nf = 0, ncut = 0, ncb = 0, npz = 0, npc = 0;
  if (cc === 'uk') joinUk(rows, reg);
  // l'arrivo di UNA corsa: null = tenuta fuori (due archivi che dissentono), altrimenti { d: minuti | null, c: soppressa }
  const one = (r) => {
    let f = finalOf(cc, r, reg, pos); if (f.x === 1) nx++;
    if (f.d != null && bor && bor.fix) { const x = bor.fix(cc, r); if (x) { if (x.hold || (x.end && x.d == null)) { nc++; return null; } if (x.end) { nf++; f = { d: x.d, c: false, seen: true, x: 4 }; } } }   // due archivi per lo stesso treno: fermata per fermata vale il più informato (dayData, bor.fix); senza dato solo i casi tenuti fuori
    const wasCut = !!f.cut; if (wasCut) ncut++;   // arrivo oltre il confine: il valore proprio non vale (cutRows)
    if (f.d == null && !f.c && bor) { const b = bor(cc, r); if (b) { f = { d: b.d, c: false, seen: true, x: 3 }; nb++; if (wasCut) ncb++; } }   // treno di confine senza dato: dal paese vicino
    return f;
  };
  // Un treno a pezzi con lo stesso numero conta UNA volta (pzRows, dal 24.12.2026): vale l'arrivo dell'ultimo pezzo; soppresso solo se lo sono tutti.
  // Ultimo pezzo senza dato: vale l'arrivo del pezzo prima se l'ultimo finisce entro PZ_CARRY (90 minuti d'orario) da lì; altrimenti il treno è senza dato.
  const list = pzDay(rows, cc), s = [list.length, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
  for (const M of list) {
    if (!Array.isArray(M) || M.length < 10) continue;
    const P = M.pz ? M.pz.map((p) => p.r) : [M], F = P.map(one), end = (r) => r[3] + r[r.length - 2]; let f = F[F.length - 1]; npz += P.length - 1;
    if (F.every((x) => x && x.c)) { s[2]++; continue; }
    if (f && !f.c && f.d == null) for (let i = F.length - 2; i >= 0; i--) { const g = F[i]; if (!g || g.c) break; if (g.d == null) continue; if (end(P[P.length - 1]) - end(P[i]) <= PZ_CARRY) { f = { d: g.d, c: false }; npc++; } break; }
    if (!f || f.c || f.d == null) continue;
    const n0 = top.length;
    add(s, top, f.d, [cc, String(P[0][2] || '').replace(/^[^|]*\|/, ''), String(M[1] || '')], keyOf(cc, M));
    if (top.length > n0) ROWOF.set(top[n0], P[P.length - 1]);
  }
  return { s, top, nx, nb, nc, nf, ncut, ncb, npz, npc };
}
// Svizzera: orario del giorno (/api/live/tt/<giorno>?c=2: trips [linea, categoria, destinazione, trip_id, fermate]) e registro degli arrivi
//  (righe JSON ["trip_id|AAAAMMGG", ora del feed, soppressa, [[stop_sequence, ritardo di arrivo in s], …]]): ritardo = quello dell'ultima fermata nell'ultimo stato
// bor, rows (dal 22.12.2026): un treno che il feed svizzero non ha (TER francesi a Ginevra e Basilea, RB tedeschi a Sciaffusa, ICE e TGV: ~650 al giorno)
// prende il ritardo dalla copia nell'orario del paese vicino, come gli altri paesi (dayData, bor). Solo se manca il dato svizzero.
function summarizeCh(tt, text, day, bor, rows) {
  const last = chLast(text, day, tt);   // con le corse aggiunte riportate al treno dell'orario (chAdded)
  const trips = (tt.trips || []).filter((t) => t[1] !== 'BAT');   // battelli fuori: sono statistiche dei treni
  const s = [trips.length, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], top = [];
  const rowOf = bor && rows ? new Map(rows.map((r) => [String(r[0]).slice(3), r])) : null; let nb = 0;
  for (const t of trips) {
    const x = last.get(String(t[3]));
    if (x && x[2]) { s[2]++; continue; }
    const st = (x && x[3]) || []; let d;
    if (st.length) d = Math.round(st[st.length - 1][1] / 60);
    else { const r = rowOf && rowOf.get(String(t[3])), b = r ? bor('ch', r) : null; if (!b) continue; d = b.d; nb++; }
    if (d < -60 || d > 600) continue;
    const f = t[4] || [], S = tt.stops || [], sid = (q) => String(S[q] ? S[q][0] : q);
    let key = '';
    if (TRN && f.length >= 8) { const utc = Date.UTC(+day.slice(0, 4), +day.slice(4, 6) - 1, +day.slice(6, 8)), mid = utc - +new Date(utc).toLocaleString('en-GB', { timeZone: 'Europe/Zurich', hour: '2-digit', hour12: false }) * 3600000; key = TRN.key(sid(f[0]), TRN.hm('ch', mid + f[2] * 1000), sid(f[f.length - 4])); }
    const n0 = top.length; add(s, top, d, ['ch', String(t[0] || t[1] || ''), String(t[2] || '')], key);
    if (top.length > n0 && rowOf && rowOf.get(String(t[3]))) ROWOF.set(top[n0], rowOf.get(String(t[3])));   // per togliere i doppioni di confine dai ritardi più grandi (dedupeTop)
  }
  if (last.extra && last.extra.length) {   // treni straordinari senza treno dell'orario: contati come treni in più
    const nm = new Map((tt.stops || []).map((q) => [String(q[0]), q[1]]));
    for (const e of last.extra) {
      let d = null; for (const q of e.s) if (q[2] != null) d = Math.round(q[2] / 60);
      s[0]++; if (d == null || d < -60 || d > 600) continue;
      const o = String(e.s[0][0]), z = String(e.s[e.s.length - 1][0]);
      add(s, top, d, ['ch', e.n, String(nm.get(z) || '')], TRN ? TRN.key(o, TRN.hm('ch', e.s[0][1] * 1000), z) : '');
    }
  }
  return { s, top, nb };
}
// fermate di un paese (js/<paese>-stations.js: «id|nome|lat|lon»): dalla cartella del sito se c'è, altrimenti da railpulse.ch
async function stationsOf(cc) {
  const f = path.join(__dirname, '..', 'js', cc + '-stations.js');
  const js = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/js/' + cc + '-stations.js')).text();
  const m = new Map(), body = (/=\s*"([\s\S]*)"/.exec(js) || [])[1] || '';
  for (const l of body.split('\\n')) { const p = l.split('|'); if (p.length >= 4) m.set(p[0], [+p[2], +p[3]]); }
  return m;
}
// Destinazione col nome unico nei «ritardi più grandi» (dal 23.12.2026): la STESSA regola del sito (js/st-dest.js con i nomi del feed di js/st-raw.js),
// eseguita qui com'è, sul codice del capolinea della riga. Solo il testo mostrato cambia. Se un file non si legge resta il testo del feed: mai un errore.
// rowOf: voce → riga dell'orario; rd(percorso) → testo del file (dalla cartella del sito se c'è, altrimenti da railpulse.ch)
async function destNames(top, rowOf, rd) {
  let n = 0;
  try {
    rd = rd || (async (rel) => { const f = path.join(__dirname, '..', rel); return fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/' + rel + '?x=' + Math.floor(Date.now() / 3600000))).text(); });
    const todo = top.filter((t) => rowOf.get(t) && t[0] !== 'ch' && t[0] !== 'uk' && t[2]); if (!todo.length) return 0;
    const vm = require('vm'), sb = { window: {} }; sb.window.window = sb.window; vm.createContext(sb);
    vm.runInContext('var window = this.window;' + (await rd('js/st-raw.js')) + '\n' + (await rd('js/st-dest.js')), sb);
    const D = sb.window.TB && sb.window.TB.stDest; if (!D || !(await D.load())) return 0;
    const F = new Map();
    for (const t of todo) {
      const cc = t[0], r = rowOf.get(t);
      if (!F.has(cc)) { let f = null; try { const w = {}; new Function('window', await rd('js/' + cc + '-stations.js'))(w); f = D.make(cc, String(w.TB_UK || '').split('\n').map((l) => l.split('|')).filter((q) => q.length >= 4).map((q) => ({ crs: q[0], name: q[1] }))); } catch (e) { f = null; } F.set(cc, f); }
      const f = F.get(cc); if (!f) continue;
      const out = f(t[2], r[r.length - 3]); if (out && out !== t[2]) { t[2] = out; n++; }
    }
  } catch (e) { console.log('destinazioni col nome unico: non applicate (' + e.message + ')'); }
  return n;
}
// ultima ora del registro da leggere: adesso (ora UTC), al massimo le 23 UTC del giorno dopo. Dal 25.11.2026 il lavoro gira due volte: di notte (provvisorio, dati
// fino a quell'ora) e a mezzogiorno con --final (anche i treni notturni arrivati in mattinata). Così ogni treno ha il suo arrivo vero, non l'ultima previsione.
function toHour(day, now = Date.now()) {
  const nx = new Date(Date.UTC(+day.slice(0, 4), +day.slice(4, 6) - 1, +day.slice(6, 8)) + 86400000).toISOString().slice(0, 10).replace(/-/g, '') + '23';
  const h = new Date(now).toISOString().slice(0, 13).replace(/[-T]/g, '');
  return h < nx ? h : nx;
}
// Norvegia: fino al 25.11.2026 l'orario del giorno conteneva anche gli autobus sostitutivi («no:VYG:ServiceJourney:BUS-1923_…», 500 su 2029): non sono treni
// Svezia (1.12.2026): i treni SJ 98/99 nell'orario arrivano a Narvik (fermate «No.*» da Trafiklab, senza dati di Trafikverket): nel riepilogo e nello storico
// si fermano a Riksgränsen come prima (stessa chiave del treno, arrivo con l'ora reale). Lo storico mostra la corsa intera (r.full), senza ritardi per le fermate norvegesi.
function trimNo(r) {
  if (!Array.isArray(r)) return r;
  const st = []; for (let i = 4; i + 2 < r.length; i += 3) st.push(i);
  let a = 0, b = st.length - 1;
  while (a <= b && String(r[st[a]]).startsWith('No.')) a++;
  while (b >= a && String(r[st[b]]).startsWith('No.')) b--;
  if (a === 0 && b === st.length - 1) return r;
  if (b - a < 1) return [];
  const off = a ? r[st[a] + 1] : 0, out = [r[0], r[1], r[2], r[3] + off];
  for (let j = a; j <= b; j++) out.push(r[st[j]], r[st[j] + 1] - off, r[st[j] + 2] - off);
  out.full = r; out.cut = [a, st.length - 1 - b];   // lo storico (tools/trn_build.js) mostra comunque tutta la corsa, fino a Narvik
  return out;
}
const realRows = (cc, t) => (cc === 'no' ? (t || []).filter((r) => !String(r[0]).includes(':BUS-')) : cc === 'se' ? (t || []).map(trimNo).filter((r) => r.length) : t || []);
const usable = (s) => !(s[0] >= 50 && s[1] + s[2] < 0.15 * s[0]);   // [corse, con ritardo, soppresse, …]
async function get(url, auth) {
  const r = await fetch(url, { headers: { 'User-Agent': 'railpulse-tools', ...(auth ? { Authorization: 'Bearer ' + KEY } : {}) } });
  if (!r.ok) { const e = new Error(url + ' → HTTP ' + r.status); e.status = r.status; throw e; }
  return r;
}
async function main() {
  const args = process.argv.slice(2), dirI = args.indexOf('--dir'), dir = dirI >= 0 ? args[dirI + 1] : '';
  const day = args.find((a) => /^\d{8}$/.test(a)) || dateIn(Date.now() - 86400000, 'Europe/Zurich').replace(/-/g, '');
  const res = {}, top = [], onlyI = args.indexOf('--only'), noreg = args.includes('--noreg');   // --only uk --noreg: prova di un paese senza il registro (non carica)
  const ccs = onlyI >= 0 ? args[onlyI + 1].split(',') : CC, DAY = await dayData(ccs, day, dir, noreg);   // prima tutto in memoria: servono le copie dei treni di confine negli altri paesi
  let nbor = 0, nclash = 0;
  for (const cc of ccs) {
    try {
      const q = DAY.S[cc]; if (q.err) throw q.err;
      const x = cc === 'ch' ? summarizeCh(q.tt, q.text, day, DAY.bor, q.rows) : summarize(cc, q.rows, q.reg, GPS[cc] ? q.pos : null, DAY.bor);
      nbor += x.nb || 0; nclash += x.nc || 0;
      // meno del 15 % dei treni dell'orario con un dato = orario o feed rotti quel giorno (23.11: Spagna 6 su 3267, Irlanda e Grecia 0): il paese non entra, numeri sbagliati no
      if (!usable(x.s)) { console.log(cc, 'escluso: solo', x.s[1] + x.s[2], 'treni con un dato su', x.s[0]); continue; }
      res[cc] = x.s; top.push(...x.top);
      const pc = (n) => (x.s[1] ? Math.round((100 * n) / x.s[1]) : 0) + '%';
      console.log(cc, 'corse', x.s[0], 'con ritardo', x.s[1], 'soppresse', x.s[2], 'in orario', pc(x.s[3]), '2-5', pc(x.s[4]), '>5', pc(x.s[5]), 'minuti', x.s[10], SRC[cc] ? '| orario reale dalla fonte ' + (x.nx || 0) + ', altri ' + (x.s[1] + x.s[2] - (x.nx || 0)) : '', x.ncut ? '| arrivo oltre il confine ' + x.ncut + ' (dalla copia ' + (x.ncb || 0) + ')' : '', x.nb ? '| dal paese vicino ' + x.nb : '', x.npz ? '| pezzi uniti ' + x.npz + (x.npc ? ' (arrivo dal pezzo prima ' + x.npc + ')' : '') : '');
    } catch (e) { console.log(cc, 'saltato:', e.message); }
  }
  top.sort((a, b) => b[3] - a[3]);
  const top1 = dedupeTop(top, DAY.pairs); if (top1.length < top.length) console.log('ritardi più grandi: tolti', top.length - top1.length, 'doppioni di confine'); top.length = 0; top.push(...top1);
  { const nd = await destNames(top.slice(0, 60), ROWOF); if (nd) console.log('ritardi più grandi: destinazioni col nome unico', nd); }
  const tot = Object.values(res).reduce((a, s) => [a[0] + s[0], a[1] + s[1], a[2] + s[10]], [0, 0, 0]);
  console.log('totale: corse', tot[0], 'con ritardo', tot[1], 'minuti', tot[2], '| treni di confine col ritardo dal paese vicino', nbor, '| senza dato perché due archivi dissentono', nclash);
  if (!args.includes('--upload') || onlyI >= 0 || noreg) return;
  if (!KEY) throw new Error('manca SOCIAL_CRON_KEY');
  if (Object.keys(res).length < 10 || tot[1] < 5000) throw new Error('troppo pochi dati, non carico');
  let all = { v: 1, days: {}, top: {} };
  // solo «non trovato» vuol dire primo giorno: con qualunque altro errore ci si ferma, altrimenti un errore di rete cancellerebbe i 120 giorni salvati
  try { const j = await (await get(SITE + '/api/live/tt/dlday?x=' + Date.now())).json(); if (j && j.days) all = j; else throw new Error('dlday senza giorni'); }
  catch (e) { if (e.status !== 404) throw new Error('riepilogo salvato non leggibile (' + e.message + '): non carico'); }
  // un paese saltato in questo passaggio (errore passeggero) tiene i numeri del passaggio prima
  const was = all.days[day] || {}, keep = (all.top[day] || []).filter((t) => !(t[0] in res) && was[t[0]]);
  all.days[day] = Object.assign({}, was, res); all.top[day] = top.concat(keep).sort((a, b) => b[3] - a[3]).slice(0, 30); all.upd = Date.now();
  all.prov = (all.prov || []).filter((d) => d !== day && all.days[d]); if (!args.includes('--final')) all.prov.push(day);   // giorni ancora provvisori (manca il passaggio di mezzogiorno)
  const ks = Object.keys(all.days).sort(); for (const k of ks.slice(0, Math.max(0, ks.length - KEEP_DAYS))) { delete all.days[k]; delete all.top[k]; }
  const body = require('zlib').gzipSync(JSON.stringify(all));
  const r = await fetch(SITE + '/api/live/tt/dlday', { method: 'PUT', body, headers: { Authorization: 'Bearer ' + KEY, 'Content-Type': 'application/octet-stream', 'User-Agent': 'railpulse-tools' } });
  console.log('caricato:', r.status, await r.text());
  if (!r.ok) throw new Error('caricamento fallito');
}
module.exports = { pzRows, pzNum, pzDay, pzOn, PZ_CARRY, aliasOld, destNames, cutRows, cutAt, OWN_CARRY, noInfo, flatZero, chResolve, chAlias, chAdded, parseReg, keysOf, delayOf, finalOf, joinUk, summarize, summarizeCh, gpsDelay, stationsOf, usable, toHour, exactFi, exactSe, exactOf, exactDay, regOf, noStops, exactUk, ukStops, realRows, perStop, perStopReg, far, matchPairs, xbSame, xbReversed, xbSameMin, xbIsL, winEv, plx, setPlx, plxLoad, dedupeTop, ROWOF, dayData, chRows, chLast, chStops, SRC, xbHold, xbWin, pairNum };
if (require.main === module) main().catch((e) => { console.error(e.message); process.exit(1); });
