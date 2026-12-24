// Storico per treno (dal 24.11.2026): per ogni treno di un giorno il ritardo a OGNI fermata e all'arrivo, dal registro dei ritardi
// (log/index.js, D1 «dl:<paese>:<ora>»; Svizzera: registro degli arrivi «rta:») unito all'orario del giorno, come tools/dl_day.js.
// Ritardo a una fermata = l'ultimo ritardo comunicato prima del passaggio (orario + ritardo noto); il registro legge ogni paese ogni ~7 minuti,
// quindi la precisione è di qualche minuto. Svizzera: il ritardo di ogni fermata dall'ultimo stato del feed ufficiale.
//   node tools/trn_build.js [AAAAMMGG] [--upload] [--only de,fr] [--dir cartella]   (giorno predefinito: ieri a Zurigo; serve SOCIAL_CRON_KEY)
// Archivio in D1 (tabella trn, PUT/GET /api/live/trn/<paese>/<fetta>), una fetta = JSON gzip:
//   { v: 1, cc, days: [giorni già elaborati (numero di giorno dal 1970)], t: { chiave: treno } }
//   treno = { n: nome, ids: [fermate], nm: [nomi], tm: [HHMM programmati], d0: primo giorno di f, f: [ritardo all'arrivo per giorno | null | -999 = soppresso],
//             td: [HHMM di partenza da ogni fermata] (dal 15.12.2026), a: { fermata: [[AAAAMM, somma, osservazioni, massimo, oltre 5 min], …] } (6 mesi),
//             r: [[giorno, [ritardo per fermata], ids se diverse], …] (14 giorni) }
// Memoria lunga (dal 15.12.2026): trn/h<paese>/<fetta> = { v: 1, cc, t: { chiave: [come r, ma 180 giorni] } }, a parte perché /train non la scarichi
// (la pagina la legge solo per «ritardo a una fermata», ?at=). Indice per stazione: trn/s<paese>/<secchio> = { v: 1, cc, day, B, st: { fermata: [voce, …] } },
// voce = [chiave, nome, posizione della fermata, HHMM partenza, HHMM arrivo, misurati, entro 5 min, somma dei ritardi, soppressi, corse, giorni della settimana (bit 0 = domenica), ultimo giorno, primo giorno];
// elenco dei nomi trn/n/0 = { v: 1, day, c: { paese: { B, s: [[nome, [fermate], treni], …] } } } (ricerca «da A a B» su /train).
// Chiave del treno = js/trn.js (fermata di partenza | HHMM locale | fermata d'arrivo). Indice di ricerca i:<00..99> = [[paese, chiave, nome, da, a, HHMM, numero], …].
// Una copia identica sta nel repository pubblico trainGB (workflow dl-day.yml, dopo dl_day.js): se cambia, ricopiarla insieme a dl_day.js.
const fs = require('fs'), path = require('path'), zlib = require('zlib');
const D = require('./dl_day.js');
const SITE = process.env.SITE || 'https://railpulse.ch', KEY = process.env.SOCIAL_CRON_KEY || '';
const KEEP = 180, RECENT = 14, MONTHS = 6;
/*TRN*/
const TRN_N = { de: 128, uk: 64, fr: 48, it: 32, cz: 32, ch: 32, es: 24, pl: 24, nl: 24, be: 16, dk: 16, hu: 16, sk: 16, se: 16, no: 16, fi: 8, ro: 8, pt: 8, ie: 8, bg: 8, si: 8, lu: 8, lv: 8, gr: 8, ee: 8, at: 16, hr: 8 };   // NON cambiare i numeri esistenti: le fette gia scritte finirebbero nel posto sbagliato
const TRN_TZ = { uk: 'Europe/London', ie: 'Europe/Dublin', pt: 'Europe/Lisbon', fi: 'Europe/Helsinki', ee: 'Europe/Tallinn', lv: 'Europe/Riga', lt: 'Europe/Vilnius', ro: 'Europe/Bucharest', bg: 'Europe/Sofia', gr: 'Europe/Athens', ua: 'Europe/Kyiv', md: 'Europe/Chisinau', tr: 'Europe/Istanbul' };
const trnFmt = {};
function trnHm(cc, ms) {   // ora locale HHMM di un istante (ms)
  const tz = TRN_TZ[cc] || 'Europe/Zurich';
  const f = trnFmt[tz] || (trnFmt[tz] = new Intl.DateTimeFormat('en-GB', { timeZone: tz, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }));
  return f.format(new Date(ms)).replace(':', '');
}
function trnSid(s) { s = String(s); const h = s.indexOf('#'); return h < 0 ? s : s.slice(0, h); }
function trnKey(o, hm, d) { return trnSid(o) + '|' + hm + '|' + trnSid(d); }
function trnShard(cc, o, d) {
  const s = trnSid(o) + '|' + trnSid(d); let h = 2166136261;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
  return (h >>> 0) % (TRN_N[cc] || 8);
}
function trnNum(name) { const m = String(name || '').replace(/^[^|]*\|/, '').match(/(\d+)\D*$/); return m ? +m[1] : null; }   // numero del treno: le ultime cifre del nome
function trnBucket(n) { return n == null ? '' : String(n % 100).padStart(2, '0'); }   // indice di ricerca: per le ultime due cifre
function trnSB(sid, B) { const s = trnSid(sid); let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return (h >>> 0) % (B || 1); }   // secchio dell'indice per stazione (trn/s<paese>/<secchio>; B dall'elenco dei nomi trn/n/0)
const TRN_PB = 64;   // secchi delle pagine dei treni (trn/p<paese>/<secchio>, dal 17.12.2026): NON cambiare, gli indirizzi dei secchi dipendono da qui
function trnSlug(name) {   // indirizzo della pagina di un treno, /train/<paese>/<slug>: «FR 9612» → fr-9612, «ČD|Os 4777» → os-4777, «SJ|Tåg 98» → sj-98
  let s = String(name || ''); const i = s.indexOf('|');
  if (i >= 0) { const r = s.slice(i + 1); s = /^Tåg /.test(r) ? s.slice(0, i) + ' ' + r.slice(4) : r; }
  return s.normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/ß/g, 'ss').replace(/[øØ]/g, 'o').replace(/[æÆ]/g, 'ae').replace(/[łŁ]/g, 'l').replace(/[đĐ]/g, 'd').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 80);
}
function trnShow(cc, name) {   // nome del treno come lo si cerca e lo si mostra. Regole per paese (controllo di tutti i nomi dell'archivio, 21.12.2026):
  // Germania «ICE 42 920» (linea e numero) → «ICE 920», «THA 9411» → «Eurostar 9411»; Polonia senza il nome ripetuto in maiuscolo né il codice tra parentesi
  // («IC 3810/1 Malinowski MALINOWSKI», «IC 146 Wigry (Px04) WIGRY (PX04)»); Ungheria con le sigle («xpress 67» = railjet xpress → «RJX 67», «InterCity» → «IC»);
  // Danimarca senza zeri davanti e senza il codice interno di tre cifre («ICL 000067» → «ICL 67», «083 000306» → «306»); Belgio «OTC» = OUIGO Train Classique;
  // Paesi Bassi senza il gestore ripetuto («GoVolta GoVolta 327»); Slovenia senza la tratta nel nome («Ž3500 Celje - Velenje»)
  const s = String(name || ''), i = s.indexOf('|'), op = i >= 0 ? s.slice(0, i + 1) : '', r = i >= 0 ? s.slice(i + 1) : s;
  if (cc === 'de') { const m = s.match(/^(ICE|ECE|IC|EC)(?:\d+| \d+| IC| EC)? (\d+)$/); return m ? m[1] + ' ' + m[2] : s.replace(/^THA (\d+)$/, 'Eurostar $1'); }
  if (cc === 'pl') {
    let t = s.replace(/ \((?:P|Px|Ex|EX|PX)?\d+\)/g, ''); const w = t.split(' ');
    for (let k = Math.floor((w.length - 2) / 2); k >= 1; k--) if (w.slice(-k).join(' ') === w.slice(-2 * k, -k).join(' ').toUpperCase() && /[A-ZĄĆĘŁŃÓŚŹŻ]{2}/.test(w.slice(-k).join(' '))) { t = w.slice(0, -k).join(' '); break; }
    return t.replace(/( [A-ZĄĆĘŁŃÓŚŹŻ.-]{2,})+$/, '') || s;
  }
  if (cc === 'hu') { const H = { xpress: 'RJX', railjet: 'RJ', InterCity: 'IC', EuroNight: 'EN', EuroCity: 'EC' }, m = r.match(/^(\S+) (.+)$/); return m && H[m[1]] ? op + H[m[1]] + ' ' + m[2] : s; }
  if (cc === 'dk') return op + r.replace(/^\d{3} (\d+)$/, '$1').replace(/(^| )0+(\d)/g, '$1$2');
  if (cc === 'be') return s.replace(/^OTC (\d+)$/, 'OUIGO $1');
  if (cc === 'nl') return s.replace(/^(.+?) \1 (\d+)$/, '$1 $2');
  if (cc === 'si') return s.replace(/^(\S*\d+) .+ - .+$/, '$1');
  return s;
}
/*/TRN*/
const dayNum = (d) => Date.UTC(+d.slice(0, 4), +d.slice(4, 6) - 1, +d.slice(6, 8)) / 86400000;

// ritardo (minuti) a ogni fermata: in tools/dl_day.js (perStop), perché serve anche al prestito dal paese vicino
const perStop = D.perStop;
// Germania: l'orario di gtfs.de ha solo la linea («RE17»); il numero del treno arriva da DB OpenBoards (tools/de_rt.py) come terzo campo del valore nel registro
// numero del treno dal nome di un altro archivio, ripulito («IC 54110/1 Heweliusz (P03)» → 54110): per il numero preso dal paese vicino (D.pairNum)
const nbNum = (c2, nm) => { const m = String(trnShow(c2, nm) || '').replace(/^[^|]*\|/, '').match(/(\d+)(?:\/\d+)?\D*$/); return m ? +m[1] : null; };
function numOf(cc, r, reg) {
  if (cc === 'no') { const m = /^no:(VYG|GOA|SJN):ServiceJourney:(\d+)[-_]/.exec(String(r[0])); return m ? +m[2] : null; }   // Norvegia: il nome è la linea («F4»), il numero sta nel codice → «F4 601» (dal 25.11.2026)
  if (cc === 'pt') { const m = /^(\d{1,6})$/.exec(String(r[0]).trim()); return m ? +m[1] : null; }   // Portogallo: il codice della corsa è il numero del treno CP («AP 120»; dal 17.12.2026), nel nome c'è solo la categoria
  if (cc !== 'de') return null;
  // Il numero più frequente negli eventi DELLA corsa (da un'ora prima della partenza a tre ore dopo l'arrivo). Fino al 20.12.2026 valeva il PRIMO numero mai
  // visto per la chiave, anche di un altro giorno o di una voce abbinata male («S6 195»: il numero dell'ECE 195).
  const t0 = (r[3] + r[6]) * 1000 - 3600000, t1 = (r[3] + r[r.length - 2]) * 1000 + 3 * 3600000, c = new Map();
  for (const k of D.keysOf(cc, r)) for (const [t, v] of reg.get(k) || []) if (t >= t0 && t <= t1 && v && typeof v[2] === 'number' && v[2] > 0) c.set(v[2], (c.get(v[2]) || 0) + 1);
  let best = null, bn = 0; for (const [n, q] of c) if (q > bn) { best = n; bn = q; }
  return best;
}
// tutti i treni di un giorno, formato comune: [{ k, sh, n, ids, tm, f, c, dl }]
// UNK nel ritardo all'arrivo f[] (dal 22.12.2026): il treno ha circolato e ha ritardi alle fermate, ma l'arrivo non lo sappiamo (finisce all'estero, oltre il
// punto fino a cui il feed del paese ne sa qualcosa: D.cutRows). Conta come corsa (giorni, «in circolazione»); MAI in medie, puntualità, massimi, elenchi.
const UNK = -998, isNum = (v) => v != null && v !== -999 && v !== UNK;
function trainsDay(cc, rows, reg, pos, bor) {
  const out = [], nod = []; trainsDay.nod = nod;   // nod: treni dell'orario del giorno rimasti senza dato
  if (cc === 'uk') D.joinUk(rows, reg);   // bacheche + istantanea oraria, in ordine di tempo (tools/dl_day.js)
  // la voce di UNA corsa: null = tenuta fuori, { nod } = senza dato, altrimenti la voce dello storico
  const one = (r) => {   // Svezia: fermate norvegesi della linea di Narvik già tolte da realRows (tools/dl_day.js)
    if (!Array.isArray(r) || r.length < 10) return null;
    let fin = D.finalOf(cc, r, reg, pos), bdl = null;
    // due archivi per lo stesso treno (dal 20.12.2026, tools/dl_day.js bor.fix): fermata per fermata vale il più informato; senza dato solo i treni tenuti fuori
    if (fin.d != null && bor && bor.fix) { const x = bor.fix(cc, r); if (x) { if (x.hold || (x.end && x.d == null)) return null; bdl = x.dl.slice(); if (x.end) fin = { d: x.d, c: false }; } }
    // arrivo oltre il confine (D.cutRows, dal 22.12.2026): i ritardi propri alle fermate di casa restano; oltre vale la copia nel paese vicino, altrimenti
    // il treno resta nello storico con l'arrivo sconosciuto (UNK) invece di uscirne
    const cut = !!fin.cut; let ownDl = cut ? D.perStop(cc, r, reg, pos) : null;
    // anche qui vale il confronto tra archivi alle fermate in comune (uno dice 0, l'altro un ritardo → il ritardo): prima per i treni tagliati si saltava
    if (cut && bor && bor.fix) { const x = bor.fix(cc, r); if (x) { if (x.hold) return null; ownDl = x.dl.slice(); if (x.d != null) { fin = { d: x.d, c: false }; bdl = ownDl; } } }
    if (fin.d == null && !fin.c && bor) { const b = bor(cc, r); if (b) { fin = { d: b.d, c: false }; bdl = ownDl ? ownDl.map((v, j) => (v != null ? v : b.dl[j])) : b.dl; } }   // treno di confine senza dato: ritardo a ogni fermata dalla copia nel paese vicino (tools/dl_day.js)
    if (fin.d == null && !fin.c && cut && ownDl && ownDl.some((v) => v != null)) { fin = { d: UNK, c: false }; bdl = ownDl; }
    const nodata = fin.d == null && !fin.c;   // nessun dato: non entra (ma la chiave serve alla pulizia: trainsDay.nod)
    const ids = [], tm = [], td = [];
    for (let i = 4; i + 2 < r.length; i += 3) { ids.push(trnSid(r[i])); tm.push(trnHm(cc, (r[3] + (i === 4 ? r[i + 2] : r[i + 1])) * 1000)); td.push(trnHm(cc, (r[3] + r[i + 2]) * 1000)); }
    const o = ids[0], d = ids[ids.length - 1];
    if (nodata) return { nod: { k: trnKey(o, tm[0], d), sh: trnShard(cc, o, d) } };
    let n = String(r[2] || ''); const jn = numOf(cc, r, reg) || (cc === 'de' && bor && bor.num ? bor.num(cc, r, nbNum) : null); if (jn && trnNum(n) !== jn) n += ' ' + jn;   // «RE17 10429»: si cerca per numero
    // all'ultima fermata vale il ritardo all'arrivo (anche i dati comunicati subito dopo l'arrivo, come in dl_day.js): prima l'ultima fermata mostrava
    // l'ultima previsione prima del passaggio (REG 12590 del 23.11: +15 a Roma Termini, arrivo +13)
    const dl = fin.c ? null : bdl || perStop(cc, r, reg, pos); if (dl && fin.d != null && fin.d !== UNK) dl[dl.length - 1] = fin.d;
    const x = { k: trnKey(o, tm[0], d), sh: trnShard(cc, o, d), n, ids, tm, td, f: fin.c ? -999 : fin.d, c: fin.c, dl };
    if (r.full) {   // Svezia, linea di Narvik: chiave e ritardo fino a Riksgränsen, ma fermate e orari di tutta la corsa (le norvegesi senza ritardo)
      const f = r.full; x.ids = []; x.tm = []; x.td = [];
      for (let i = 4; i + 2 < f.length; i += 3) { x.ids.push(trnSid(f[i])); x.tm.push(trnHm(cc, (f[3] + (i === 4 ? f[i + 2] : f[i + 1])) * 1000)); x.td.push(trnHm(cc, (f[3] + f[i + 2]) * 1000)); }
      if (dl) x.dl = new Array(r.cut[0]).fill(null).concat(dl, new Array(r.cut[1]).fill(null));
    }
    return x;
  };
  for (const M of D.pzDay(rows, cc)) {
    if (!M || !M.pz) { const x = one(M); if (x) { if (x.nod) nod.push(x.nod); else out.push(x); } continue; }
    // Treno a pezzi con lo stesso numero (D.pzRows, dal 24.12.2026): UNA voce, dalla prima partenza all'ultimo arrivo, con i ritardi di ogni pezzo alle sue
    // fermate. Un pezzo senza dato prende il ritardo all'arrivo del pezzo prima se finisce entro D.PZ_CARRY (90 minuti d'orario) da lì. All'arrivo vale
    // l'ultimo pezzo; se resta senza dato (o è soppresso) e un altro pezzo ne ha, l'arrivo è sconosciuto (UNK); soppresso solo se lo sono tutti.
    const P = M.pz.map((p) => p.r), R = P.map(one), ids = [], tm = [], td = [], end = (r) => r[3] + r[r.length - 2];
    for (let i = 4; i + 2 < M.length; i += 3) { ids.push(trnSid(M[i])); tm.push(trnHm(cc, (M[3] + (i === 4 ? M[i + 2] : M[i + 1])) * 1000)); td.push(trnHm(cc, (M[3] + M[i + 2]) * 1000)); }
    const o = ids[0], d = ids[ids.length - 1], k = trnKey(o, tm[0], d), sh = trnShard(cc, o, d);
    if (!R.some((x) => x && !x.nod)) { if (R.some((x) => x && x.nod)) nod.push({ k, sh }); continue; }
    let dl = [], src = null, lastF = UNK;
    P.forEach((r, i) => {
      const n = Math.floor((r.length - 4) / 3), x = R[i]; let a = new Array(n).fill(null), f = UNK;
      if (x && !x.nod) { if (x.dl) a = x.dl.slice(); f = x.f; src = !x.c && x.f > -900 ? { v: x.f, end: end(r) } : null; }
      else if (x && x.nod && src && end(r) - src.end <= D.PZ_CARRY) { a = a.fill(src.v); f = src.v; }
      else src = null;
      if (!i) dl = a; else { if (dl[dl.length - 1] == null && a[0] != null) dl[dl.length - 1] = a[0]; dl = dl.concat(a.slice(1)); }
      lastF = f;
    });
    const allC = R.every((x) => x && !x.nod && x.c), f = allC ? -999 : lastF === -999 ? UNK : lastF;
    out.push({ k, sh, n: R[0] && !R[0].nod ? R[0].n : String(P[0][2] || ''), ids, tm, td, f, c: allC, dl: allC ? null : dl });
  }
  return out;
}
// Svizzera: orario ?c=2 (stops [uic, nome, lat, lon]; trips [linea, categoria, destinazione, trip_id, [indice fermata, arrivo, partenza, seq …]] in secondi
// dalla mezzanotte di Zurigo) e registro degli arrivi (righe ["trip_id|AAAAMMGG", ora del feed, soppressa, [[seq, ritardo s], …]])
function trainsCh(tt, text, day, bor, rows) {
  const rowOf = bor && rows ? new Map(rows.map((r) => [String(r[0]).slice(3), r])) : null;   // treni che il feed svizzero non ha: ritardo dalla copia nel paese vicino (dal 22.12.2026)
  const last = D.chLast(text, day, tt);   // con le corse aggiunte riportate al treno dell'orario (tools/dl_day.js, chAdded)
  const utc = Date.UTC(+day.slice(0, 4), +day.slice(4, 6) - 1, +day.slice(6, 8));
  const mid = utc - +new Date(utc).toLocaleString('en-GB', { timeZone: 'Europe/Zurich', hour: '2-digit', hour12: false }) * 3600000;
  const S = tt.stops || [], out = [];
  for (const t of tt.trips || []) {
    if (t[1] === 'BAT') continue;
    let x = last.get(String(t[3])), nb = null;
    if (!x || (!x[2] && !(x[3] || []).length)) { const r = rowOf && rowOf.get(String(t[3])); nb = r ? bor('ch', r) : null; if (!nb) continue; x = null; }
    const f = t[4] || [], ids = [], tm = [], td = [], seqs = [];
    for (let i = 0; i + 3 < f.length; i += 4) { const s = S[f[i]]; ids.push(String(s ? s[0] : f[i])); tm.push(trnHm('ch', mid + (i === 0 ? f[i + 2] : f[i + 1]) * 1000)); td.push(trnHm('ch', mid + f[i + 2] * 1000)); seqs.push(f[i + 3]); }
    if (ids.length < 2) continue;
    const o = ids[0], d = ids[ids.length - 1], base = { k: trnKey(o, tm[0], d), sh: trnShard('ch', o, d), n: String(t[0] || t[1] || ''), ids, tm, td };
    if (nb) { if (nb.dl.length === ids.length && nb.d >= -60 && nb.d <= 600) out.push({ ...base, f: nb.d, c: false, dl: nb.dl }); continue; }
    if (x[2]) { out.push({ ...base, f: -999, c: true, dl: null }); continue; }
    const bySeq = new Map((x[3] || []).map((q) => [q[0], Math.round(q[1] / 60)])), dl = []; let cur = null;
    for (const q of seqs) { if (bySeq.has(q)) cur = bySeq.get(q); dl.push(cur); }
    const fin = dl[dl.length - 1]; if (fin == null || fin < -60 || fin > 600) continue;
    out.push({ ...base, f: fin, c: false, dl });
  }
  for (const e of last.extra || []) {   // treni straordinari senza treno dell'orario (tools/dl_day.js, chAdded): un treno a sé, «EXT numero»
    const ids = e.s.map((q) => String(q[0])), tm = e.s.map((q) => trnHm('ch', q[1] * 1000)), dl = []; let cur = null;
    for (const q of e.s) { if (q[2] != null) cur = Math.round(q[2] / 60); dl.push(cur); }
    const fin = dl[dl.length - 1]; if (fin == null || fin < -60 || fin > 600) continue;
    const o = ids[0], d = ids[ids.length - 1];
    out.push({ k: trnKey(o, tm[0], d), sh: trnShard('ch', o, d), n: e.n, ids, tm, f: fin, c: false, dl });
  }
  return out;
}
// toglie da una fetta il contributo di un giorno (ritardo all'arrivo, medie per fermata del mese, corsa recente): serve a rifare un giorno provvisorio.
// Il ritardo massimo per fermata del mese (m[3]) non si può togliere e resta.
function unmerge(shard, dn, mon, hist) {
  for (const [k, t] of Object.entries(shard.t)) {
    if (hist && hist.t && hist.t[k]) hist.t[k] = hist.t[k].filter((x) => x[0] !== dn);   // memoria lunga: lo stesso giorno esce anche da lì
    if (dn >= t.d0 && dn < t.d0 + t.f.length) t.f[dn - t.d0] = null;
    const q = (t.r || []).find((x) => x[0] === dn); if (!q) continue;
    (q[2] || t.ids).forEach((id, j) => {
      const v = q[1][j], m = v == null ? null : (t.a[id] || []).find((z) => z[0] === mon); if (!m) return;
      m[1] -= Math.max(0, v); m[2]--; if (v > 5) m[4]--;
    });
    t.r = t.r.filter((x) => x[0] !== dn);
  }
}
// unisce i treni del giorno a una fetta dell'archivio (funzione pura: provata in tests/run.js)
// final = passaggio di mezzogiorno (dal 25.11.2026): un giorno entrato di notte come provvisorio (shard.prov) viene tolto e rimesso con i dati completi
// hist = memoria lunga della fetta (trn/h<paese>/<fetta>): stesso formato di r, 180 giorni; facoltativa (senza, come prima del 15.12.2026)
function merge(shard, list, day, final = true, redo = false, hist = null, nod = []) {   // redo: rifà anche un giorno definitivo (correzioni a mano dei dati, --redo)
  const dn = dayNum(day), mon = +day.slice(0, 6);
  shard.prov = shard.prov || [];
  const H = hist ? hist.t || (hist.t = {}) : null;
  if (H) for (const [k, t] of Object.entries(shard.t)) if (!H[k] && t.r && t.r.length) H[k] = t.r.map((q) => q.slice());   // primo giro: la memoria lunga parte dalle corse recenti (14 giorni)
  // PURGE_LOST=1 con --redo (pulizia dopo una correzione delle regole, 19.12.2026: GONE_MS e BOR_CARRY in dl_day.js). nod = treni dell'orario di QUESTO
  // giorno rimasti senza dato. Uno di loro che nello storico ha ancora dei valori li aveva per una regola che non vale più: la prima volta si segna («bl»),
  // e al giorno rifatto successivo esce dallo storico per intero se non ha di nuovo un dato (anche se quel giorno non circola). Un treno con il dato perde
  // il segno. Se i treni così sono più di un quarto della fetta non si tocca niente (registro o orario non letti).
  const purge = redo && process.env.PURGE_LOST === '1';
  if (shard.days.includes(dn)) {   // giorno già elaborato: le medie per fermata non vanno contate due volte
    if (!final || !(redo || shard.prov.includes(dn))) return false;
    unmerge(shard, dn, mon, hist);
  }
  shard.days = shard.days.concat(dn).filter((x, i, a) => x > dn - KEEP && a.indexOf(x) === i).sort((a, b) => a - b);
  shard.prov = shard.prov.filter((x) => x !== dn && shard.days.includes(x)); if (!final) shard.prov.push(dn);
  const seen = new Set();
  for (const x of list) {
    if (seen.has(x.k)) continue; seen.add(x.k);   // due righe d'orario con la stessa chiave (partenza|ora|arrivo): una sola, o le medie per fermata contano doppio
    let t = shard.t[x.k];
    if (!t) t = shard.t[x.k] = { n: x.n, ids: x.ids, nm: [], tm: x.tm, d0: dn, f: [], a: {}, r: [] };
    if (dn >= t.d0 + t.f.length - 1 || !t.f.length) {   // orario più recente
      if (t.ids.join() !== x.ids.join()) {
        for (const q of (t.r || []).concat(H && H[x.k] || [])) if (!q[2]) q[2] = t.ids;   // le corse scritte senza fermate valevano per le fermate di prima
        // i nomi seguono le fermate (prima restavano per posizione: una fermata senza nome nell'elenco prendeva quello della fermata che stava lì prima; «Whitechapel» per TCR, 15.12.2026)
        t.nm = x.ids.map((id) => { const i = t.ids.indexOf(id); return i >= 0 ? (t.nm || [])[i] || '' : ''; });
      }
      t.n = x.n; t.ids = x.ids; t.tm = x.tm; if (x.td) t.td = x.td;
    }
    if (dn < t.d0) { t.f = new Array(t.d0 - dn).fill(null).concat(t.f); t.d0 = dn; }
    while (t.f.length <= dn - t.d0) t.f.push(null);
    t.f[dn - t.d0] = x.f;
    if (x.dl) {
      x.ids.forEach((id, j) => {
        const v = x.dl[j]; if (v == null) return;
        const a = t.a[id] || (t.a[id] = []); let m = a.find((q) => q[0] === mon);
        if (!m) { m = [mon, 0, 0, -999, 0]; a.push(m); a.sort((p, q) => p[0] - q[0]); while (a.length > MONTHS) a.shift(); }
        m[1] += Math.max(0, v); m[2]++; if (v > m[3]) m[3] = v; if (v > 5) m[4]++;   // un anticipo conta 0, come nel ritardo medio all'arrivo (dal 20.12.2026: prima la media per fermata aveva il segno e non tornava con quella all'arrivo)
      });
      const same = x.ids.join() === t.ids.join();
      const e = same ? [dn, x.dl] : [dn, x.dl, x.ids];
      t.r = t.r.filter((q) => q[0] !== dn).concat([e]).sort((p, q) => p[0] - q[0]).slice(-RECENT);
      if (H) H[x.k] = (H[x.k] || []).filter((q) => q[0] !== dn).concat([e.slice()]).sort((p, q) => p[0] - q[0]);
    }
  }
  if (purge) {
    // con il treno escono le sue varianti d'orario più vecchie (stesso nome, stessa partenza e stesso arrivo, altra ora: la chiave di prima del cambio d'orario)
    const drop = (k) => { const t0 = shard.t[k]; if (!t0) return; const sig = (t) => t.n + '|' + t.ids[0] + '|' + t.ids[t.ids.length - 1], g = sig(t0);
      for (const [k2, t2] of Object.entries(shard.t)) if (k2 === k || (sig(t2) === g && !seen.has(k2))) { delete shard.t[k2]; if (H) delete H[k2]; merge.purged = (merge.purged || 0) + 1; } };
    const cand = [...new Set(nod)].filter((k) => !seen.has(k) && shard.t[k] && shard.t[k].f.some(isNum));
    if (cand.length > Math.max(3, Object.keys(shard.t).length * 0.25)) console.log('pulizia saltata: senza dato', cand.length, 'treni su', Object.keys(shard.t).length);
    else {
      for (const k of seen) if (shard.t[k]) delete shard.t[k].bl;
      for (const [k, t] of Object.entries(shard.t)) if (t.bl && t.bl !== dn && !seen.has(k)) drop(k);
      for (const k of cand) if (shard.t[k]) { shard.t[k].bl = dn; merge.marked = (merge.marked || 0) + 1; }
    }
  }
  for (const [k, t] of Object.entries(shard.t)) {   // fuori dalla finestra di 180 giorni
    const cut = dn - KEEP + 1;
    if (t.d0 < cut) { t.f = t.f.slice(cut - t.d0); t.d0 = cut; }
    while (t.f.length && t.f[0] == null) { t.f.shift(); t.d0++; }
    if (!t.f.length) delete shard.t[k];
  }
  if (H) for (const k of Object.keys(H)) {   // memoria lunga: stessa finestra di 180 giorni, via i treni usciti dall'archivio
    if (!shard.t[k]) { delete H[k]; continue; }
    H[k] = H[k].filter((q) => q[0] > dn - KEEP); if (!H[k].length) delete H[k];
  }
  return true;
}
// memoria lunga troppo grande per una riga di D1 (1,9 MB compressi): via i giorni più vecchi, una settimana alla volta (meglio che non scriverla)
function fitHist(hist, maxBytes = 1800000) {
  let cut = 0;
  for (;;) {
    const size = zlib.gzipSync(JSON.stringify(hist)).length; if (size <= maxBytes) return cut;
    let min = Infinity; for (const a of Object.values(hist.t)) for (const q of a) if (q[0] < min) min = q[0];
    if (!isFinite(min)) return cut;
    cut = min + 7; for (const k of Object.keys(hist.t)) { hist.t[k] = hist.t[k].filter((q) => q[0] >= cut); if (!hist.t[k].length) delete hist.t[k]; }
  }
}
// ---- indice per stazione (dal 15.12.2026): per ogni fermata i treni che ci passano, con la puntualità misurata proprio lì ----
// Solo i treni che hanno circolato negli ultimi 8 giorni: dopo un cambio d'orario la chiave vecchia (partenza|ora|arrivo) smette e non deve comparire due volte.
// Numeri a ogni fermata (corse misurate, entro 5 min, minuti, soppresse) dalle STESSE corse che la pagina del treno mostra nei riquadri «all'arrivo a …»
// (stopDays: memoria lunga hist, o le corse recenti r; dal 15.12.2026, prima dalle medie mensili a[], che contavano anche corse senza riquadro);
// corse e giorni della settimana dal ritardo all'arrivo f[].
// Uguale a showAt di js/train.js: per ogni giorno il valore alla fermata; dal primo giorno misurato i giorni soppressi di f[] (-999)
function stopDays(t, runsArr, id) {
  const days = new Map();
  for (const q of runsArr) { const i = (q[2] || t.ids).indexOf(id); const v = i < 0 ? null : q[1][i]; if (v != null) days.set(q[0], v); }
  if (days.size) { const first = Math.min(...days.keys()); (t.f || []).forEach((v, i) => { if (v === -999 && t.d0 + i >= first) days.set(t.d0 + i, -999); }); }
  return days;
}
function stEntries(k, t, dn, runsArr) {
  let recent = false;
  for (let i = Math.max(0, dn - 7 - t.d0); i < t.f.length; i++) if (t.f[i] != null) { recent = true; break; }
  if (!recent || !t.ids || t.ids.length < 2) return [];
  let runs = 0, mask = 0, last = 0, first = 0;
  t.f.forEach((v, i) => { if (v == null) return; runs++; last = t.d0 + i; if (!first) first = t.d0 + i; if (t.d0 + i > dn - 35) mask |= 1 << new Date((t.d0 + i) * 86400000).getUTCDay(); });
  const R = runsArr || t.r || [];
  return t.ids.map((id, j) => {
    let n = 0, ok = 0, sum = 0, canc = 0;
    for (const v of stopDays(t, R, id).values()) { if (v === -999) { canc++; continue; } n++; if (v <= 5) ok++; sum += Math.max(0, v); }
    return [id, [k, t.n, j, (t.td || [])[j] || t.tm[j], t.tm[j], n, ok, Math.round(sum), canc, runs, mask, last, first]];
  });
}
// secchi di un paese: entries = [[fermata, voce], …]; B scelto perché un secchio resti sotto ~400 kB di JSON (il browser ne scarica due).
// prevB = B di ieri: si tiene finché i secchi restano tra ~150 kB e ~1 MB, così l'indirizzo dei secchi non cambia a ogni giro (le risposte restano un'ora in cache)
function stIndex(cc, entries, day, prevB) {
  let size = 0; for (const [id, v] of entries) size += id.length + JSON.stringify(v).length + 4;
  const keep = prevB > 0 && size / prevB >= 150000 && size / prevB <= 1000000;
  const B = keep ? prevB : Math.max(1, Math.min(999, Math.ceil(size / 400000))), out = Array.from({ length: B }, () => ({ v: 1, cc, day, B, st: {} }));
  for (const [id, v] of entries) { const b = out[trnSB(id, B)].st; (b[id] || (b[id] = [])).push(v); }
  for (const b of out) for (const a of Object.values(b.st)) a.sort((p, q) => (p[3] < q[3] ? -1 : p[3] > q[3] ? 1 : 0));
  return out;
}
// elenco dei nomi per la ricerca: fermate con lo stesso nome unite (Svizzera, Germania: più id per una stazione), ordine per numero di treni
// Il nome di una fermata è quello più frequente tra i treni che la servono (nomi vecchi rimasti per posizione in alcuni treni non contano).
/* La stessa stazione in più archivi (München Hbf nell'orario tedesco, «München Hauptbahnhof» in quello austriaco, «Munich» in quello francese) = un LUOGO:
 * sesto campo delle voci dell'elenco dei nomi = numero del luogo (0 = una voce sola). Serve alla ricerca tra due stazioni di /train: un elenco solo per
 * tutti i paesi, treni cercati in ogni archivio che ha tutte e due le stazioni.
 * Dal 23.12.2026 decide il REGISTRO delle stazioni (reg = Map 'paese:codice' → numero del luogo, da js/st-reg.js: loadReg): il luogo di una voce è quello
 * del suo codice più servito. Non servono posizioni, quindi vale anche per i paesi non rifatti in questo giro, e i numeri non cambiano da un giro all'altro.
 * Anche due voci dello STESSO archivio possono essere un luogo solo (Frankfurt Hbf e «Hbf tief», un nome vecchio e uno nuovo della stessa stazione).
 * Senza registro (non letto) la regola di prima: due voci sono lo stesso luogo se stanno entro 300 m e sono di archivi diversi, oppure hanno lo stesso
 * nome; si ricalcola solo se ci sono le posizioni di tutti i paesi (posAll = { paese: Map id → [lat, lon] }), altrimenti i paesi rifatti riprendono per
 * nome il numero che avevano (old = { paese: Map nome → numero }, letto PRIMA di sostituire le voci: vedi dove si chiama). */
function stPlaces(c, posAll, old, reg) {
  if (reg) {
    const cnt = new Map();
    for (const cc of Object.keys(c)) for (const z of c[cc].s) { while (z.length < 5) z.push(0); z[5] = reg.get(cc + ':' + z[1][0]) || 0; if (z[5]) cnt.set(z[5], (cnt.get(z[5]) || 0) + 1); }
    for (const cc of Object.keys(c)) for (const z of c[cc].s) if (z[5] && cnt.get(z[5]) < 2) z[5] = 0;
    // Una voce senza posizione (codice fuori dagli elenchi: le stazioni Eurostar dell'archivio britannico, righe «+» del registro) non sa in che
    // paese sta: lo prende dalle altre voci dello stesso luogo («Paris Nord» dell'archivio britannico sta in Francia, non in Gran Bretagna).
    const at = new Map(), known = (cc, z) => !posAll || !posAll[cc] || !!posAll[cc].get(z[1][0]);   // un paese non rifatto in questo giro: vale il suo campo di ieri
    for (const cc of Object.keys(c)) for (const z of c[cc].s) if (z[5] && known(cc, z)) { const m = at.get(z[5]) || at.set(z[5], new Map()).get(z[5]), k = z[4] || cc; m.set(k, (m.get(k) || 0) + 1); }
    for (const cc of Object.keys(c)) for (const z of c[cc].s) { if (!z[5] || z[4] || known(cc, z)) continue; const m = at.get(z[5]); if (!m) continue; const best = [...m].sort((p, q) => q[1] - p[1])[0][0]; if (best !== cc) z[4] = best; }
    let n = 0; for (const v of cnt.values()) if (v > 1) n++;
    return n;
  }
  const full = Object.keys(c).every((cc) => posAll[cc]);
  if (!full) {
    for (const cc of Object.keys(c)) { if (!posAll[cc]) continue; const o = (old && old[cc]) || new Map(); for (const z of c[cc].s) { while (z.length < 5) z.push(0); z[5] = o.get(z[0]) || 0; } }
    return 0;
  }
  const pts = [];
  for (const cc of Object.keys(c)) for (const z of c[cc].s) { while (z.length < 5) z.push(0); z[5] = 0; const p = posAll[cc].get(z[1][0]); if (p && isFinite(p[0]) && isFinite(p[1]) && (p[0] || p[1])) pts.push({ z, cc, p, nm: String(z[0]).toLowerCase() }); }
  const par = pts.map((_, i) => i), find = (i) => { while (par[i] !== i) { par[i] = par[par[i]]; i = par[i]; } return i; };
  const grid = new Map(), key = (a, b) => a + '|' + b, cell = (p) => [Math.floor(p[0] / 0.004), Math.floor(p[1] / 0.006)];
  pts.forEach((q, i) => { const [a, b] = cell(q.p), k = key(a, b); (grid.get(k) || grid.set(k, []).get(k)).push(i); });
  pts.forEach((q, i) => { const [a, b] = cell(q.p);
    for (let da = -1; da <= 1; da++) for (let db = -1; db <= 1; db++) for (const j of grid.get(key(a + da, b + db)) || []) {
      if (j <= i) continue; const r = pts[j];
      if ((q.cc !== r.cc || q.nm === r.nm) && sgKm(q.p, r.p) <= 0.3) par[find(i)] = find(j);
    } });
  const size = new Map(); pts.forEach((_, i) => { const r = find(i); size.set(r, (size.get(r) || 0) + 1); });
  const num = new Map(); let n = 0;
  pts.forEach((q, i) => { const r = find(i); if (size.get(r) < 2) return; if (!num.has(r)) num.set(r, ++n); q.z[5] = num.get(r); });
  return n;
}
// Registro delle stazioni per stPlaces: 'paese:codice' → numero del luogo, per i luoghi con più codici (gli altri codici stanno da soli). Dal file locale
// o dal sito; non letto o di forma inattesa = null, e stPlaces usa la regola di prima (il giro lo scrive).
let STREG = null;
function regParse(js) {
  const body = JSON.parse((/=\s*("[\s\S]*")\s*;/.exec(js || '') || [])[1] || 'null'); if (typeof body !== 'string') throw new Error('forma non riconosciuta');
  const m = new Map();
  for (const l of body.split('\n')) { const f = l.split('|'), n = +f[0]; if (f.length < 4 || !(n > 0)) continue; for (let i = 3; i < f.length; i++) m.set(f[i], n); }
  if (m.size < 1000) throw new Error('troppo corto: ' + m.size);
  return m;
}
async function loadReg() {
  const f = path.join(__dirname, '..', 'js', 'st-reg.js'); let js = null;
  if (fs.existsSync(f)) js = fs.readFileSync(f, 'utf8');
  else for (let i = 0; i < 3 && js == null; i++) {
    try { js = await (await get(SITE + '/js/st-reg.js?x=' + Math.floor(Date.now() / 3600000) + (i ? '-' + i : ''))).text(); }
    catch (e) { if (i < 2) await new Promise((r) => setTimeout(r, 4000 * (i + 1))); }
  }
  try { STREG = regParse(js); console.log('  registro delle stazioni:', STREG.size, 'codici in luoghi con più codici'); }
  catch (e) { STREG = null; console.log('  registro delle stazioni non letto (' + e.message + '): luoghi dell\'elenco dei nomi con la regola di prima'); }
}
function stNames(trains, extra = {}, cc) {   // con cc: quarto campo = treni a lunga percorrenza che fermano lì (la ricerca li pesa di più)
  const votes = new Map();
  for (const t of trains) { const ld = cc && typeOf(cc, t.n) === 'ld'; (t.ids || []).forEach((id, j) => {
    let nm = String((t.nm || [])[j] || '').trim(); if (!nm || nm === id) nm = extra[id] || id; v = votes.get(id) || votes.set(id, { n: 0, c: new Map() }).get(id);
    v.n++; v.c.set(nm, (v.c.get(nm) || 0) + 1); if (ld) v.ld = (v.ld || 0) + 1;
  }); }
  const m = new Map();
  for (const [id, v] of votes) {
    let best = id, bn = -1; for (const [nm, c] of v.c) if (c > bn) { best = nm; bn = c; }
    const z = m.get(best) || m.set(best, cc ? [best, [], 0, 0] : [best, [], 0]).get(best); z[1].push(id); z[2] += v.n; if (cc) z[3] += v.ld || 0;
  }
  // i codici di un nome in ordine di passaggi (a parità per codice): il primo è la stazione vera, e da lui nasce l'indirizzo della pagina (sgBuild)
  for (const z of m.values()) z[1].sort((x, y) => votes.get(y).n - votes.get(x).n || (x < y ? -1 : x > y ? 1 : 0));
  return [...m.values()].sort((a, b) => b[2] - a[2]);
}
// ---- pagine dei treni con indirizzo proprio (dal 17.12.2026): /train/<paese>/<slug>, worker/train-page.js ----
// Per ogni nome di treno (slug) un riassunto GIÀ calcolato, così il sito scrive i numeri nell'HTML senza leggere le fette: trn/p<paese>/<secchio> =
// { v: 1, cc, day, t: { slug: voce } }, secchio = trnSB(slug, TRN_PB). Un nome ha spesso più chiavi (orari diversi nei giorni, cambio d'orario):
// la pagina mostra la variante principale (ha circolato negli ultimi 8 giorni, poi più corse misurate) e le altre come collegamenti.
// Stesse regole di analyse in js/train.js: puntuale = al massimo 5 minuti all'arrivo al capolinea, soppresse fuori, anticipo = 0.
// Niente Svizzera ed Estonia (il nome è la linea, non il treno) né Gran Bretagna (headcode ripetuti più volte al giorno).
// trn/m/0 = { v: 2, day, c: { paese: [[slug, nome, partenza, arrivo], …] } }: le pagine in elenco (pgListed), per la sitemap dei treni e le pagine-elenco dei paesi.
const PG_SKIP = new Set(['ch']), PG_MIN = 10, PG_TOP = 150;   // PG_TOP: in elenco almeno i 150 treni più misurati di ogni paese
// Gran Bretagna, Irlanda, Estonia (dal 17.12.2026): il nome non identifica il treno (headcode ripetuti, «rail», nome della linea): la pagina è per
// ORARIO E TRATTA, «07:00 London Kings Cross → Edinburgh», slug «0700-london-kings-cross-edinburgh» (= la chiave del treno: partenza|ora|arrivo).
// In elenco quelli di almeno 90 minuti (lunga percorrenza: per questi paesi la sigla non lo dice).
const PG_TR = new Set(['uk', 'ie', 'ee']), PG_TR_MIN = 90;
function pgVariant(k, t, dn, cc) {
  const tr = PG_TR.has(cc);
  if (!t.ids || t.ids.length < 2 || (!tr && trnNum(t.n) == null)) return null;
  let okN = 0, ok5 = 0, sum = 0, max = null, maxDay = 0, cx = 0, first = 0, last = 0, mask = 0;
  (t.f || []).forEach((v, i) => {
    if (v == null) return; const d = t.d0 + i; if (!first) first = d; last = d; mask |= 1 << new Date(d * 86400000).getUTCDay();
    if (v === -999) { cx++; return; }
    if (v === UNK) return;
    okN++; if (v <= 5) ok5++; sum += Math.max(0, v); if (max == null || v > max) { max = v; maxDay = d; }
  });
  if (!last) return null;
  let ws = '', wa = 0;   // fermata con il ritardo medio più alto (almeno 2 passaggi misurati e almeno 1 minuto)
  t.ids.forEach((id, j) => { const a = (t.a || {})[id] || []; let q = 0, n = 0; for (const m of a) { q += m[1]; n += m[2]; } if (n >= 2 && q / n > wa) { wa = q / n; ws = (t.nm || [])[j] || id; } });
  const L = t.ids.length - 1, nm = (j) => (t.nm || [])[j] || t.ids[j];
  return { k, n: t.n, a: nm(0), b: nm(L), ta: t.tm[0], tb: t.tm[L], ns: t.ids.length, okN, ok5, sum: Math.round(sum), max, maxDay, cx, first, last, mask, rec: last >= dn - 7 ? 1 : 0,
    ws: wa >= 1 ? ws : '', wa: wa >= 1 ? Math.round(wa * 10) / 10 : 0, st: t.ids.map((id, j) => [nm(j), t.tm[j]]), si: t.ids.slice(),
    ...(tr ? { tr: 1, sl: trnSlug(t.tm[0] + ' ' + slugName(cc, t.ids[0], nm(0)) + ' ' + slugName(cc, t.ids[L], nm(L))), dd: t.tm[0].slice(0, 2) + ':' + t.tm[0].slice(2) + ' ' + nm(0) + ' → ' + nm(L), dur: (mOf(t.tm[L]) - mOf(t.tm[0]) + 1440) % 1440 } : {}) };   // si = id delle fermate: solo per sgFix, tolto prima di scrivere
}
// nomi che sono una linea e non un treno: niente pagina (Germania: «ICE 42», «RB46», «S2» senza il numero del treno di DB OpenBoards; Norvegia: «FLY1»)
function pgOk(cc, n) {
  const s = String(n || '');
  if (cc === 'de') return /\s\d+$/.test(s) && !/^(ICE|ECE|IC|EC|S|RE|RB|IRE|MEX|FEX|RS) ?\d+$/.test(s);
  if (cc === 'no') return /\s\d+$/.test(s);
  return true;
}
const pgListed = (e) => !!(e.rec && e.ld && e.okN >= PG_MIN);   // nella sitemap: lunga percorrenza, in circolazione, almeno 10 corse misurate
function pgIndex(cc, vars, day) {
  const by = new Map(); for (const v of vars) { const sl = v.sl || trnSlug(trnShow(cc, v.n)); if (sl && sl.length > 1 && (v.tr || pgOk(cc, v.n))) (by.get(sl) || by.set(sl, []).get(sl)).push(v); }
  const out = Array.from({ length: TRN_PB }, () => ({ v: 1, cc, day, t: {} })), list = [];
  for (const [slug, a] of by) {
    a.sort((p, q) => q.rec - p.rec || q.okN - p.okN || q.last - p.last || (p.k < q.k ? -1 : 1));
    const e = Object.assign({}, a[0], { d: a[0].dd || trnShow(cc, a[0].n), ld: (a[0].tr ? a[0].dur >= PG_TR_MIN : typeOf(cc, a[0].n) === 'ld') ? 1 : 0, o: a.slice(1).filter((v) => v.rec).slice(0, 8).map((v) => [v.k, v.a, v.b, v.ta, v.tb, v.okN, v.ok5]) });
    e.L = pgListed(e) ? 1 : 0;   // L = in elenco: solo queste pagine sono indicizzabili (le altre hanno noindex)
    out[trnSB(slug, TRN_PB)].t[slug] = e;
    if (e.L) list.push(slug);
  }
  // paesi con pochi treni a lunga percorrenza (Slovenia, Lettonia, Croazia: quasi solo regionali): in elenco anche i treni più misurati, fino a PG_TOP
  if (list.length < PG_TOP) {
    const more = []; for (const b of out) for (const [slug, e] of Object.entries(b.t)) if (!e.L && e.rec && e.okN >= PG_MIN) more.push([slug, e]);
    more.sort((a, b) => b[1].okN - a[1].okN || (a[0] < b[0] ? -1 : 1)).slice(0, PG_TOP - list.length).forEach(([slug, e]) => { e.L = 1; list.push(slug); });
  }
  return { out, list: list.sort() };
}
// lo stesso treno negli archivi di due paesi (EC, RJ, notturni: stesso slug, almeno 2 fermate con lo stesso nome): resta in elenco la pagina con più fermate,
// l'altra la indica come indirizzo principale (x = [paese, slug])
function pgDedupe(all) {
  const seen = new Map(); let n = 0;
  for (const cc of Object.keys(all)) for (const slug of all[cc].list) (seen.get(slug) || seen.set(slug, []).get(slug)).push(cc);
  for (const [slug, ccs] of seen) {
    if (ccs.length < 2) continue;
    const E = (cc) => all[cc].out[trnSB(slug, TRN_PB)].t[slug], names = (e) => new Set(e.st.map((q) => trnSlug(q[0])));
    const ord = ccs.slice().sort((p, q) => E(q).ns - E(p).ns || E(q).okN - E(p).okN || (p < q ? -1 : 1)), top = ord[0], tn = names(E(top));
    for (const cc of ord.slice(1)) {
      let c = 0; for (const x of names(E(cc))) if (tn.has(x)) c++;
      if (c < 2) continue;
      E(cc).x = [top, slug]; E(cc).L = 0; all[cc].list = all[cc].list.filter((q) => q !== slug); n++;
    }
  }
  return n;
}
// fermate svizzere con la posizione (data/ch-stops.txt: id senza «85»|nome|lat|lon|mezzi), per le pagine delle stazioni
let CHS = null;
async function chStops() {
  if (CHS) return CHS;
  const f = path.join(__dirname, '..', 'data', 'ch-stops.txt');
  const txt = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/data/ch-stops.txt')).text();
  CHS = new Map(); for (const l of txt.split('\n')) { const p = l.split('|'); if (p.length >= 4 && isFinite(+p[2])) CHS.set('85' + p[0], [+p[2], +p[3]]); }
  return CHS;
}
// ---- pagine delle stazioni (dal 17.12.2026): /station/<paese>/<slug>, worker/station-page.js ----
// Una pagina per stazione VERA, non per nome: gli id con lo stesso nome valgono come una stazione solo se stanno entro 1,5 km; lo stesso nome in due posti
// diversi («Hauptbahnhof» in Germania) NON ha pagina (nel dubbio niente). Una stazione che sta in un altro paese (Zürich HB nell'archivio italiano) non ha
// pagina qui: ce l'ha nel suo paese, col nome di quel paese; senza posizione niente pagina.
// trn/q<paese>/<secchio> = { v: 1, cc, day, t: { slug: voce } } (secchio = trnSB(slug, TRN_PB)); trn/m/1 = { v: 1, day, c: { paese: [[slug, nome, treni], …] } } = le pagine in elenco.
// Numeri = arrivi misurati a quella stazione (stEntries: al massimo 5 minuti = puntuale, soppressi a parte), sui treni che hanno circolato negli ultimi 8 giorni.
const SG_MIN_TR = 100, SG_MIN_M = 1000, SG_TOP = 150, SG_TOP_M = 300;   // in elenco: almeno 100 treni e 1000 arrivi misurati, oppure tra le 150 più grandi del paese (con almeno 300 arrivi)
const SG_GENERIC = /^(hauptbahnhof|hbf|bahnhof|zob|busbahnhof|gare|station|stazione|centrale|centraal|centrum|centre|central|nord|sud|est|ovest|ost|west|sued)$/;   // nome senza la città (fonte tedesca): niente pagina
const sgKm = (a, b) => { const dy = (a[0] - b[0]) * 111.2, dx = (a[1] - b[1]) * 111.2 * Math.cos((a[0] + b[0]) * 0.00872665); return Math.sqrt(dx * dx + dy * dy); };
// trains = [{ n, k, dest, e: [[id, voce di stEntries], …] }], names = stNames(…) = [[nome, [id], treni]], pos = Map id → [lat, lon],
// home(p) = 1 nel proprio paese, 0 in un altro, -1 in nessuno (costa, contorni semplificati: vale come proprio)
function sgBuild(cc, trains, names, pos, home, day, all) {   // all (facoltativo) = Map id → nome di TUTTO l'elenco del paese, anche dei codici senza treni
  const byId = new Map(); for (const t of trains) for (const [id, v] of t.e) (byId.get(id) || byId.set(id, []).get(id)).push([t, v]);
  const out = Array.from({ length: TRN_PB }, () => ({ v: 1, cc, day, t: {} })), list = [], foreign = [], skip = { pos: 0, dup: 0, far: 0 }, used = new Map(), places = [];
  const alias = [];   // [indirizzo di prima, indirizzo di adesso]: una stazione che aveva due pagine (due codici, due nomi nel feed) ne ha una
  for (const [name, ids] of names) {
    const clusters = [];   // gli id dello stesso nome, a gruppi di 1,5 km
    for (const id of ids) { const p = pos.get(id); if (!p || !isFinite(p[0]) || !isFinite(p[1]) || (!p[0] && !p[1])) continue; const c = clusters.find((q) => sgKm(q.p, p) <= 1.5); if (c) c.ids.push(id); else clusters.push({ p, ids: [id] }); }
    if (!clusters.length) { skip.pos++; continue; }
    if (clusters.length > 1) { skip.dup++; continue; }
    const c = clusters[0], h = home(c.p);
    if (h === 0) { foreign.push([c.ids, c.p, name]); skip.far++; continue; }
    // L'indirizzo nasce dal nome del FEED, così non cambia quando cambia il nome mostrato. Con più codici (i doppioni che l'elenco ora chiama allo
    // stesso modo: «Hamburg, Hamburg Hbf» e «Hamburg, HBF/Kirchenallee», «Leipzig Hbf» e «Leipzig Hbf (tief)») vale quello col nome più vicino al
    // nome mostrato (meno parole in più), a parità il più servito; gli altri indirizzi rimandano a questo (alias).
    const want = new Set(trnSlug(name).split('-')), cand = c.ids.map((id, i) => { const sl = trnSlug(slugName(cc, id, name)); return [new Set(sl.split('-').filter((w) => !want.has(w))).size, i, sl]; }).filter((q) => q[2] && q[2].length > 1 && !SG_GENERIC.test(q[2])).sort((x, y) => x[0] - y[0] || x[1] - y[1]);
    let slug = cand.length ? cand[0][2] : trnSlug(name);   // «Hauptbahnhof» del feed, ora «Stuttgart Hbf»: non aveva una pagina, la prende col nome nuovo
    if (!slug || slug.length < 2) continue;
    for (const q of cand.slice(1)) if (q[2] !== slug) alias.push([q[2], slug]);
    if (SG_GENERIC.test(slug)) { skip.gen = (skip.gen || 0) + 1; continue; }
    const seen = new Map();   // un treno (chiave) una volta sola, anche se la stazione ha più id
    for (const id of c.ids) for (const [t, v] of byId.get(id) || []) if (!seen.has(t.k)) seen.set(t.k, [t, v]);
    let m = 0, ok = 0, sum = 0, cx = 0; const dst = new Map(), items = [];
    for (const [t, v] of seen.values()) {
      m += v[5]; ok += v[6]; sum += v[7]; cx += v[8];
      const last = t.e[t.e.length - 1][0], ends = c.ids.includes(last);
      if (!ends) dst.set(t.dest, (dst.get(t.dest) || 0) + v[9]);
      const show = trnShow(cc, t.n), sl = !PG_SKIP.has(cc) && trnNum(t.n) != null && pgOk(cc, t.n) ? trnSlug(show) : '';
      items.push([show, sl.length > 1 ? sl : '', t.k, ends ? '' : t.dest, ends ? v[4] : v[3], v[5], v[6], v[5] ? Math.round((10 * v[7]) / v[5]) / 10 : 0, v[9], ends ? 1 : 0]);
    }
    const uniq = (a) => { const s2 = new Set(); return a.filter((q) => { const k2 = q[0] + '|' + q[3]; if (s2.has(k2)) return false; s2.add(k2); return true; }); };
    const meas = items.filter((q) => q[5] >= 5);
    const e = { n: name, ids: c.ids.slice(0, 6), lat: Math.round(c.p[0] * 1e4) / 1e4, lon: Math.round(c.p[1] * 1e4) / 1e4, tr: seen.size, m, ok, sum, cx,   // ids: per le partenze dal vivo (js/station-board.js)
     
      dst: [...dst.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8).map((q) => q[0]),
      worst: uniq(meas.slice().sort((a, b) => b[7] - a[7] || b[5] - a[5])).slice(0, 6).filter((q) => q[7] >= 1),
      best: uniq(meas.filter((q) => q[5] >= 8).sort((a, b) => b[6] / b[5] - a[6] / a[5] || a[7] - b[7] || b[5] - a[5])).slice(0, 6),
      top: uniq(items.slice().sort((a, b) => b[8] - a[8])).slice(0, 30).sort((a, b) => (a[4] < b[4] ? -1 : a[4] > b[4] ? 1 : 0)) };
    e.L = e.tr >= SG_MIN_TR && e.m >= SG_MIN_M ? 1 : 0;
    const prev = used.get(slug);
    if (prev && prev.tr >= e.tr) continue;   // due stazioni con lo stesso slug: resta la più grande
    Object.defineProperty(e, '_seen', { value: seen, enumerable: false }); Object.defineProperty(e, '_p', { value: c.p, enumerable: false }); Object.defineProperty(e, '_ids', { value: c.ids, enumerable: false });   // per le pagine delle tratte (rtBuild), non finiscono nel JSON
    used.set(slug, e); out[trnSB(slug, TRN_PB)].t[slug] = e; places.push([c.p, name]);
  }
  // in elenco anche le più grandi del paese, se le soglie ne lasciano poche (archivi con pochi treni misurati)
  [...used.entries()].filter((q) => q[1].m >= SG_TOP_M).sort((a, b) => b[1].tr - a[1].tr).slice(0, SG_TOP).forEach((q) => { q[1].L = 1; });
  for (const [slug, e] of used) if (e.L) list.push([slug, e.n, e.tr]);
  // Codici dell'elenco senza treni in questi giorni: di solito il codice di PRIMA di un cambio d'orario (in Germania il codice nasce da nome e
  // coordinate, e il 13.12.2026 è cambiato per 386 stazioni). La loro pagina spariva (404) quando i treni uscivano dalla finestra di 8 giorni,
  // anche se la stazione ha una pagina col codice nuovo (pforzheim-hauptbahnhof e pforzheim-hbf, visto il 23.12.2026). Ora l'indirizzo che nasce
  // dal loro nome del feed rimanda alla pagina con lo stesso nome entro 1,5 km (stessa regola dei codici con i treni). Un indirizzo conteso da
  // due pagine diverse non rimanda a nessuna.
  if (all && all.size) {
    const byN = new Map(), got = new Set(), old = new Map();
    for (const [slug, e] of used) { (byN.get(e.n) || byN.set(e.n, []).get(e.n)).push([slug, e]); for (const id of e._ids || e.ids) got.add(id); }
    for (const [id, nm] of all) {
      if (got.has(id)) continue; const c = byN.get(nm), p = pos.get(id); if (!c || !p || !isFinite(p[0]) || !isFinite(p[1])) continue;
      const sl = trnSlug(slugName(cc, id, nm)); if (!sl || sl.length < 2 || SG_GENERIC.test(sl) || used.has(sl)) continue;
      const hit = c.find((q) => sgKm(q[1]._p, p) <= 1.5); if (!hit) continue;
      old.set(sl, old.has(sl) && old.get(sl) !== hit[0] ? '' : hit[0]);
    }
    const have = new Set(alias.map((q) => q[0])); for (const [sl, to] of old) if (to && !have.has(sl)) alias.push([sl, to]);
  }
  return { out, list: list.sort((a, b) => b[2] - a[2] || (a[0] < b[0] ? -1 : 1)), foreign, places, skip, used, alias: alias.filter((q) => !used.has(q[0]) && used.has(q[1])) };
}
// ---- pagine delle tratte (dal 18.12.2026): /route/<paese>/<slugA>--<slugB>, «Milano Centrale – Roma Termini», dalle voci delle stazioni in elenco ----
// Una pagina per coppia di stazioni in elenco (ordine alfabetico degli slug; l'altro verso rimanda), con i treni diretti nei due versi: partenza da A,
// arrivo a B, e i numeri DELL'ARRIVO a B (misurati, entro 5 minuti, ritardo medio, soppressi), le stesse voci delle pagine delle stazioni.
// Scelte per paese le coppie con almeno RT_MIN treni diversi e almeno RT_KM km, per punteggio treni × log(1 + km), al massimo RT_MAX(paese).
const RT_MIN = 6, RT_KM = 12, RT_LIST = 80;
const RT_MAX = (nList) => Math.max(100, Math.min(2000, Math.round(nList * 2.5)));
function rtBuild(cc, sg, day) {
  const listed = [...sg.used.entries()].filter(([, e]) => e.L && e._seen);
  const byTrain = new Map();
  for (const [slug, e] of listed) for (const [t, v] of e._seen.values()) (byTrain.get(t.k) || byTrain.set(t.k, []).get(t.k)).push([slug, v, t, e]);
  const pairs = new Map();
  for (const arr of byTrain.values()) {
    if (arr.length < 2) continue; arr.sort((p, q) => p[1][2] - q[1][2]);
    for (let i = 0; i < arr.length; i++) for (let j = i + 1; j < arr.length; j++) {
      const A = arr[i], B = arr[j]; if (A[0] === B[0]) continue;
      const fw = A[0] < B[0], key = fw ? A[0] + '--' + B[0] : B[0] + '--' + A[0];
      let p = pairs.get(key); if (!p) { const [x, y] = fw ? [A, B] : [B, A]; p = { x, y, km: sgKm(x[3]._p, y[3]._p), d: [[], []] }; pairs.set(key, p); }
      p.d[fw ? 0 : 1].push([A[2], A[1], B[1]]);
    }
  }
  const sel = [...pairs.entries()].map(([k, p]) => [k, p, new Set(p.d[0].concat(p.d[1]).map((q) => q[0].k)).size]).filter((q) => q[2] >= RT_MIN && q[1].km >= RT_KM)
    .sort((a, b) => b[2] * Math.log1p(b[1].km) - a[2] * Math.log1p(a[1].km)).slice(0, RT_MAX(listed.length));
  const out = Array.from({ length: TRN_PB }, () => ({ v: 1, cc, day, t: {} })), list = [], per = new Map();
  for (const [key, p, n] of sel) {
    const dirs = p.d.map((arr) => {
      const m = new Map();
      for (const [t, va, vb] of arr) {
        const show = trnShow(cc, t.n), sl = !PG_SKIP.has(cc) && trnNum(t.n) != null && pgOk(cc, t.n) ? trnSlug(show) : '', dep = va[3], k2 = show + '|' + dep;
        const q = m.get(k2); if (q) { q[5] += vb[5]; q[6] += vb[6]; q[7] += vb[7]; q[8] += vb[8]; q[9] += vb[9]; q[10] |= vb[10]; continue; }
        m.set(k2, [show, sl.length > 1 ? sl : '', t.k, dep, vb[4], vb[5], vb[6], vb[7], vb[8], vb[9], vb[10]]);
      }
      // lo stesso treno con la partenza spostata di pochi minuti in alcuni giorni (FR 9601 alle 05:19 e alle 05:20): una riga, quella con più corse
      const hm2 = (x) => +x.slice(0, 2) * 60 + +x.slice(2), rows2 = [...m.values()].sort((a, b) => b[9] - a[9]), kept = [];
      for (const it of rows2) { const q = kept.find((z) => z[0] === it[0] && Math.abs(hm2(z[3]) - hm2(it[3])) <= 5); if (q) { for (const i of [5, 6, 7, 8, 9]) q[i] += it[i]; q[10] |= it[10]; } else kept.push(it); }
      const tr = kept.sort((a, b) => (a[3] < b[3] ? -1 : a[3] > b[3] ? 1 : 0));
      const mn = (it) => { const a = +it[3].slice(0, 2) * 60 + +it[3].slice(2), b = +it[4].slice(0, 2) * 60 + +it[4].slice(2); return (b - a + 1440) % 1440; };
      let M = 0, ok = 0, sum = 0, cx = 0, fast = 0; for (const it of tr) { M += it[5]; ok += it[6]; sum += it[7]; cx += it[8]; const d = mn(it); if (d > 0 && (!fast || d < fast)) fast = d; }
      return { m: M, ok, sum, cx, fast, n: tr.length, tr: tr.slice(0, RT_LIST) };
    });
    const e = { a: p.x[3].n, b: p.y[3].n, as: p.x[0], bs: p.y[0], km: Math.round(p.km), n: dirs[0].n + dirs[1].n, d: dirs };
    out[trnSB(key, TRN_PB)].t[key] = e; list.push([key, e.a, e.b, e.n]);
    for (const [me, other, ot] of [[p.x[3], p.y[3], p.y[0]], [p.y[3], p.x[3], p.x[0]]]) (per.get(me) || per.set(me, []).get(me)).push([key, other.n, n, ot]);
  }
  for (const [e, arr] of per) e.rt = arr.sort((a, b) => b[2] - a[2]).slice(0, 10).map((q) => [q[0], q[1]]);   // tratte dalla stazione, nella sua pagina
  return { out, list: list.sort((a, b) => b[3] - a[3] || (a[0] < b[0] ? -1 : 1)), pairs: pairs.size };
}
// nome di una stazione estera nel suo paese: la stazione con la pagina più vicina entro 500 m (per le pagine dei treni: «Zuerich Hb» → «Zürich HB»)
function sgFix(all) {
  const fix = {}; let n = 0;
  for (const cc of Object.keys(all)) {
    const m = (fix[cc] = new Map()), byName = new Map();
    for (const [ids, p] of all[cc].foreign) {
      let best = null;
      for (const c2 of Object.keys(all)) if (c2 !== cc) for (const [q, name] of all[c2].places) { if (Math.abs(q[0] - p[0]) > 0.006 || Math.abs(q[1] - p[1]) > 0.01) continue; const d = sgKm(p, q); if (d <= 0.5 && (!best || d < best[0])) best = [d, name]; }
      if (best) { for (const id of ids) m.set(id, best[1]); n++; }
    }
    for (const [ids, , name] of all[cc].foreign) { const nn = m.get(ids[0]); if (nn && nn !== name) byName.set(name, nn); }
    if (byName.size) for (const b of all[cc].out) for (const e of Object.values(b.t)) {   // destinazioni e treni nelle pagine delle stazioni
      e.dst = e.dst.map((d) => byName.get(d) || d); for (const k of ['worst', 'best', 'top']) for (const q of e[k]) if (byName.has(q[3])) q[3] = byName.get(q[3]);
    }
  }
  return { fix, n };
}
// destinazioni principali come collegamenti: [nome, paese, slug] quando la stazione ha una pagina (prima nel proprio paese, poi in un altro se il nome è unico)
function sgLinks(all) {
  const own = {}, glob = new Map(); let n = 0;
  for (const cc of Object.keys(all)) { own[cc] = new Map(); for (const [slug, e] of all[cc].used || []) { own[cc].set(e.n, slug); const g = glob.get(e.n); glob.set(e.n, g === undefined ? [cc, slug] : null); } }
  for (const cc of Object.keys(all)) for (const b of all[cc].out) for (const e of Object.values(b.t)) {
    e.dst = e.dst.map((d) => { if (Array.isArray(d)) return d; const sl = own[cc].get(d); if (sl) { n++; return [d, cc, sl]; } const g = glob.get(d); if (g) { n++; return [d, g[0], g[1]]; } return d; });
  }
  return n;
}
// ---- curiosità e record per /stats (dal 24.11.2026): numeri di un giorno per paese, poi riassunti su 7 e 28 giorni (tt:factsraw → tt:facts) ----
const catOf = (n) => { const s = String(n || ''), i = s.indexOf('|'); if (i > 0) return s.slice(0, i); const m = s.match(/^[A-Za-zÀ-ž]+/); return m ? m[0] : ''; };   // gestore se c'è, altrimenti la categoria (TGV, RE, AVE…)
// Tipo di treno per la classifica dei paesi su /stats: 'ld' lunga percorrenza (alta velocità, intercity, notturni) o 'rg' regionali e suburbani.
// È una STIMA dalla sigla del treno (dopo «gestore|» se c'è); Svezia: dal gestore (l'orario non ha la categoria); Gran Bretagna: nessuna sigla, null.
const LDX = /^(ICE|TGV|AVE|AVLO|AVANT|OUIGO|IRYO|FR|FA|FB|ITALO|RJX?|RAILJET|EST|EUROSTAR|THA|YHT|ALVIA|EIP|EIC|LYRIA|INOUI|FRECCIAROSSA|IC|ICN|ICL|ICE|EC|ECE|IR|IRE|TLK|EX|SC|INTERCITY|INTERCIT[ÉE]S|IP|AP|NJ|EN|NIGHTJET|PE|D|INT|ICF|LYN)$/i;
const LDCC = { no: /^(F|FLY)$/i, fi: /^(S|PYO|IC)$/i, cz: /^(R|Sp)$/i, sk: /^R$/i, ro: /^IR-?N?$/i };
const CT_OLD = new Set(['de', 'fr', 'it', 'ch', 'es', 'pl', 'be', 'no', 'pt', 'ie', 'bg', 'lu', 'ee', 'at', 'fi', 'se']);   // paesi in cui la chiave di «op» dei giorni già raccolti è la sigla (o, per la Svezia, il gestore che basta)
function typeOf(cc, n) {
  if (cc === 'uk') return null;
  const s = String(n || ''), i = s.indexOf('|'), op = i > 0 ? s.slice(0, i) : '', w = (i > 0 ? s.slice(i + 1) : s).trim().split(/[\s\d]+/).filter(Boolean);
  if (cc === 'se') return /^(SJ|SNÄLL|MTRX|VY)/i.test(op || w[0] || '') ? 'ld' : 'rg';
  if (!w.length) return op ? 'rg' : null;
  const hit = (x) => !!x && (LDX.test(x) || !!(LDCC[cc] && LDCC[cc].test(x)));
  return hit(w[0]) || (!op && hit(w[1])) ? 'ld' : 'rg';   // «NS Intercity 1500»: la sigla è la seconda parola
}
const mOf = (hm) => +String(hm).slice(0, 2) * 60 + +String(hm).slice(2);
// zone dei paesi (js/eu-regions.js, tools/build_eu_regions.py): ogni fermata alla sua zona, per la mappa della puntualità
let REG = null;
async function regions() {
  if (REG) return REG;
  const f = path.join(__dirname, '..', 'js', 'eu-regions.js');
  const js = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/js/eu-regions.js')).text();
  REG = JSON.parse(js.slice(js.indexOf('{', js.indexOf('TB_EUREG')), js.lastIndexOf('};') + 1));
  return REG;
}
// contorni di tutti i paesi d'Europa (js/eu-outlines.js: paese → anelli [lon, lat, …]): per i paesi senza zone in eu-regions (Ucraina, Lituania, Serbia…)
let OUTL = null;
async function outlines() {
  if (OUTL) return OUTL;
  const f = path.join(__dirname, '..', 'js', 'eu-outlines.js');
  const js = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/js/eu-outlines.js')).text();
  OUTL = JSON.parse(js.slice(js.indexOf('{', js.indexOf('TB_EUOUT')), js.lastIndexOf('}') + 1));
  return OUTL;
}
function pip(x, y, r) { let c = false; for (let i = 0, j = r.length - 2; i < r.length; j = i, i += 2) { const xi = r[i], yi = r[i + 1], xj = r[j], yj = r[j + 1]; if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c; } return c; }
// funzione id fermata → id zona (o null) per un paese; pos = id → [lat, lon]
function zoneFinder(zones, pos) {
  const Z = (zones || []).map((z) => { const rings = z.slice(2); let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9; for (const r of rings) for (let i = 0; i < r.length; i += 2) { x0 = Math.min(x0, r[i]); x1 = Math.max(x1, r[i]); y0 = Math.min(y0, r[i + 1]); y1 = Math.max(y1, r[i + 1]); } return { id: z[0], rings, bb: [x0, y0, x1, y1] }; });
  const memo = new Map();
  const pt = (p) => { if (p) for (const z of Z) { if (p[1] < z.bb[0] || p[1] > z.bb[2] || p[0] < z.bb[1] || p[0] > z.bb[3]) continue; if (z.rings.some((r) => pip(p[1], p[0], r))) return z.id; } return null; };
  const fn = (id) => {
    if (memo.has(id)) return memo.get(id);
    const p = pos && pos.get(id); let hit = null;
    if (p) for (const z of Z) { if (p[1] < z.bb[0] || p[1] > z.bb[2] || p[0] < z.bb[1] || p[0] > z.bb[3]) continue; if (z.rings.some((r) => pip(p[1], p[0], r))) { hit = z.id; break; } }
    memo.set(id, hit); return hit;
  };
  fn.pt = pt; return fn;   // fn(id) per una fermata, fn.pt([lat, lon]) per un punto
}
// un giorno di un paese: h = 24 ore di arrivo [corse, minuti, oltre 5]; op = per gestore o tipo [corse, minuti, oltre 5, soppresse];
// st = fermate dove il ritardo cresce [id, nome, minuti guadagnati, passaggi, passaggi con +3 o più]; rg = per zona [passaggi, entro 5 min, minuti]
function dayFacts(list, names, zoneOf, cc) {
  const h = Array.from({ length: 24 }, () => [0, 0, 0]), op = {}, st = new Map(), rg = {}, ct = { ld: [0, 0, 0, 0], rg: [0, 0, 0, 0] };
  for (const x of list) {
    const c = catOf(x.n), o = c ? (op[c] || (op[c] = [0, 0, 0, 0])) : null, ty = cc ? typeOf(cc, x.n) : null, q0 = ty ? ct[ty] : null;   // per tipo: [corse, minuti, oltre 5 min, soppresse]
    if (x.f === -999) { if (o) o[3]++; if (q0) q0[3]++; continue; }
    if (x.f === UNK) {   // arrivo sconosciuto: fuori da ore, gestori e tipi; i passaggi alle fermate di casa contano per zona
      if (x.dl && zoneOf) x.dl.forEach((v, j) => { if (v == null) return; const z = zoneOf(x.ids[j]); if (z == null) return; const q = rg[z] || (rg[z] = [0, 0, 0]); q[0]++; if (v <= 5) q[1]++; q[2] += Math.max(0, v); });
      continue;
    }
    if (q0) { const d0 = Math.max(0, x.f); q0[0]++; q0[1] += d0; if (d0 > 5) q0[2]++; }
    const d = Math.max(0, x.f), hr = Math.floor(mOf(x.tm[x.tm.length - 1]) / 60) % 24;
    h[hr][0]++; h[hr][1] += d; if (d > 5) h[hr][2]++;
    if (o) { o[0]++; o[1] += d; if (d > 5) o[2]++; }
    if (x.dl && zoneOf) x.dl.forEach((v, j) => { if (v == null) return; const z = zoneOf(x.ids[j]); if (z == null) return; const q = rg[z] || (rg[z] = [0, 0, 0]); q[0]++; if (v <= 5) q[1]++; q[2] += Math.max(0, v); });
    if (x.dl) for (let j = 1; j < x.dl.length; j++) {
      const a = x.dl[j - 1], b = x.dl[j]; if (a == null || b == null) continue;
      const g = b - a, id = x.ids[j], q = st.get(id) || st.set(id, [id, names.get(id) || id, 0, 0, 0]).get(id);
      q[3]++; if (g > 0) q[2] += g; if (g >= 3) q[4]++;
    }
  }
  const stl = [...st.values()].filter((q) => q[3] >= 8).sort((a, b) => b[2] / b[3] - a[2] / a[3]).slice(0, 40);
  return cc ? { h, op, st: stl, rg, ct } : { h, op, st: stl, rg };
}
// treni della settimana: corse degli ultimi 7 giorni nella storia di un treno
function weekRuns(t, dn) { const out = []; for (let i = Math.max(0, dn - 6 - t.d0); i < t.f.length && t.d0 + i <= dn; i++) { const v = t.f[i]; if (v != null && v !== UNK) out.push(v); } return out; }
// riassunto per la pagina (funzione pura: provata in tests/run.js)
function summarizeFacts(raw, day, wk, pct) {
  const dn = dayNum(day), days = Object.keys(raw.days).filter((d) => dayNum(d) > dn - 28 && dayNum(d) <= dn).sort(), last7 = days.filter((d) => dayNum(d) > dn - 7);
  const hours = {}, ops = {}, stAll = new Map(), rgs = {}, cts = {};
  for (const d of days) for (const [cc, f] of Object.entries(raw.days[d])) {
    const H = hours[cc] || (hours[cc] = Array.from({ length: 24 }, () => [0, 0, 0]));
    f.h.forEach((v, i) => { H[i][0] += v[0]; H[i][1] += v[1]; H[i][2] += v[2]; });
    if (!last7.includes(d)) continue;
    const R = rgs[cc] || (rgs[cc] = {}); for (const [z, v] of Object.entries(f.rg || {})) { const q = R[z] || (R[z] = [0, 0, 0]); q[0] += v[0]; q[1] += v[1]; q[2] += v[2]; }
    { const C = cts[cc] || (cts[cc] = { ld: [0, 0, 0, 0], rg: [0, 0, 0, 0] });   // per tipo di treno: dal giorno (ct) o, per i giorni raccolti prima, dalle sigle di «op»
      if (f.ct) { for (const k of ['ld', 'rg']) for (let i = 0; i < 4; i++) C[k][i] += f.ct[k][i]; }
      else if (CT_OLD.has(cc)) for (const [k, v] of Object.entries(f.op)) { const ty = typeOf(cc, k); if (ty) for (let i = 0; i < 4; i++) C[ty][i] += v[i]; } }
    const O = ops[cc] || (ops[cc] = {}); for (const [k, v] of Object.entries(f.op)) { const q = O[k] || (O[k] = [0, 0, 0, 0]); for (let i = 0; i < 4; i++) q[i] += v[i]; }
    for (const q of f.st) { const key = cc + '|' + q[0], z = stAll.get(key) || stAll.set(key, [cc, q[0], q[1], 0, 0, 0]).get(key); z[3] += q[2]; z[4] += q[3]; z[5] += q[4]; }
  }
  const out = { v: 1, day, days: days.length, hours: {}, ops: {}, st: [], rg: {}, best: wk.best, worst: wk.worst, pct };
  for (const [cc, H] of Object.entries(hours)) if (H.reduce((a, v) => a + v[0], 0) >= 300) out.hours[cc] = H.map((v) => [v[0], v[0] ? Math.round((10 * v[1]) / v[0]) / 10 : null, v[0] ? Math.round((100 * v[2]) / v[0]) : null]);
  for (const [cc, O] of Object.entries(ops)) {
    const rows = Object.entries(O).filter(([, v]) => v[0] >= 50).map(([k, v]) => [k, v[0], Math.round((10 * v[1]) / v[0]) / 10, Math.round((100 * (v[0] - v[2])) / v[0]), v[3]]).sort((a, b) => b[1] - a[1]).slice(0, 8);
    if (rows.length >= 2) out.ops[cc] = rows;
  }
  for (const [cc, R] of Object.entries(rgs)) { const o = {}; for (const [z, v] of Object.entries(R)) if (v[0] >= 30) o[z] = [v[0], Math.round((100 * v[1]) / v[0]), Math.round((10 * v[2]) / v[0]) / 10]; if (Object.keys(o).length) out.rg[cc] = o; }   // per zona: passaggi, % entro 5 min, ritardo medio (7 giorni)
  out.cat = {};   // per paese e tipo: [treni arrivati, % con al massimo 5 min, ritardo medio, soppressi], ultimi 7 giorni, almeno 100 treni
  for (const [cc, C] of Object.entries(cts)) { const o = {}; for (const k of ['ld', 'rg']) { const v = C[k]; if (v[0] >= 100) o[k] = [v[0], Math.round((1000 * (v[0] - v[2])) / v[0]) / 10, Math.round((10 * v[1]) / v[0]) / 10, v[3]]; } if (Object.keys(o).length) out.cat[cc] = o; }
  out.st = [...stAll.values()].filter((z) => z[4] >= 30).map((z) => [z[0], z[1], z[2], Math.round((10 * z[3]) / z[4]) / 10, z[4], Math.round((100 * z[5]) / z[4])]).sort((a, b) => b[3] - a[3]).slice(0, 15);
  return out;
}
// fermate che mancano dall'elenco delle stazioni del paese (Gran Bretagna: stazioni centrali della Elizabeth line, fuori da NaPTAN rail; Eurostar oltre Londra)
const EXTRA_NAMES = { fi: {"NOK": "Oulu Nokela", "ILR": "Ilmala ratapiha", "VSK": "Vaskiluoto", "NM": "Nummela", "LO": "Lohja", "MSO": "Mustio", "OLLI": "Olli", "HMA": "Hamina", "HYT": "Hyvinkää tavara", "RM": "Rajamäki", "TPET": "Tampere tavara", "TMU": "Pieksämäki Temu", "IMT": "Imatra tavara"} /* punti di servizio senza traffico passeggeri dove ferma qualche treno (metadati di Digitraffic) */, uk: {"AMS": "Amsterdam Centraal", "ATE": "Attercliffe (Tram)", "BAF": "Bank Foot (Metro)", "BNO": "Benton (Metro)", "BXS": "Bruxelles-Midi", "CAE": "Carbrook (Tram)", "CAX": "Castle Square (Tram)", "CEP": "Callerton Parkway (Metro)", "CIC": "Park Lane (Metro)", "CIN": "Cricket Inn Road (Tram)", "FAW": "Fawdon (Metro)", "FEG": "Fellgate (Metro)", "FIZ": "Fitzalan Square (Tram)", "FLG": "Felling (Metro)", "GAS": "Gateshead Stadium (Metro)", "GAT": "Gateshead (Metro)", "HEZ": "Heworth (Metro)", "HMA": "Haymarket (Metro)", "HYP": "Hyde Park (Tram)", "IFR": "Ilford Road (Metro)", "JES": "Jesmond (Metro)", "KIP": "Kingston Park (Metro)", "MAB": "Tinsley Magna (Tram)", "MIF": "Millfield (Metro)", "MMS": "Monument (Metro)", "MNH": "Monument (Metro)", "NCZ": "Central Station (Metro)", "NUR": "Nunnery Square (Tram)", "PAI": "Pallion (Metro)", "PAQ": "Parkgate (Tram)", "PAW": "Pelaw (Metro)", "PBN": "Paris Nord", "REG": "Regent Centre (Metro)", "ROT": "Rotterdam Centraal", "SAI": "Sheffield Arena (Tram)", "SGH": "South Gosforth (Metro)", "SHQ": "Sheffield Cathedral (Tram)", "SHZ": "South Hylton (Metro)", "STI": "Stadium of Light (Metro)", "THN": "Thornton", "TIN": "Tinsley Meadowhall South (Tram)", "UNV": "University (Metro)", "VAE": "Valley Centertainment (Tram)", "WEJ": "West Jesmond (Metro)", "WOD": "Woodbourn Road (Tram)", "WRD": "Wansbeck Road (Metro)", "XCB": "Aberdare", "ZBK": "Barking Underground", "ZDE": "Dagenham East Underground", "ZTH": "Tower Hill Underground", "ZEL": "Elephant & Castle Underground", "ZET": "Earl's Court Underground", "ZHA": "Hammersmith Underground", "ZHS": "High Street Kensington Underground", "ZTU": "Turnham Green Underground", "ZUM": "Upminster Underground", "ZZY": "Paddington Underground"} };   // fermate che Darwin conosce ma NaPTAN (stazioni ferroviarie) no: metro di Newcastle, tram-treno di Sheffield, capolinea della metropolitana di Londra, Eurostar; nomi dal file dei riferimenti Darwin (19.12.2026)
// nomi delle fermate (js/<paese>-stations.js «id|nome|lat|lon»)
// Nome del FEED delle stazioni che gli elenchi chiamano col nome unico (js/st-raw.js, scritto da tools/st_reg.js; dal 22.12.2026 gli elenchi portano
// un nome solo per stazione: «Hamburg Hbf» e non più «Hamburg, Hamburg Hbf»). Gli indirizzi delle pagine (/station/<paese>/<slug>, e /train per uk, ie, ee)
// nascono dal nome: si calcolano ancora da quello del feed, così restano quelli di prima. Se il file non c'è vale il nome dell'elenco.
const RAWN = {}; let RAW_FAIL = false;
// Il file non c'è (404: prima della pubblicazione degli elenchi col nome unico) = nessun nome da ricordare, come prima. Ogni altro errore, dopo tre
// tentativi, ferma la scrittura delle pagine di stazioni, tratte e treni per questo giro (restano quelle di ieri): con gli elenchi rinominati e senza
// questo file migliaia di indirizzi tedeschi cambierebbero in una notte.
async function loadRaw() {
  const f = path.join(__dirname, '..', 'js', 'st-raw.js'); let js = null;
  if (fs.existsSync(f)) js = fs.readFileSync(f, 'utf8');
  else for (let i = 0; i < 3 && js == null; i++) {
    try { js = await (await get(SITE + '/js/st-raw.js?x=' + Math.floor(Date.now() / 3600000) + (i ? '-' + i : ''))).text(); }
    catch (e) { if (e.status === 404) { js = ''; console.log('  js/st-raw.js non c\'è: indirizzi dal nome dell\'elenco'); } else if (i < 2) await new Promise((r) => setTimeout(r, 4000 * (i + 1))); }
  }
  if (js == null) { RAW_FAIL = true; return; }
  try {
    const body = js ? JSON.parse((/=\s*("[\s\S]*")\s*;/.exec(js) || [])[1] || 'null') : '';
    if (body == null) throw new Error('forma non riconosciuta');
    for (const l of body.split('\n')) { const i = l.indexOf('|'), k = l.slice(0, i), c = k.indexOf(':'); if (i < 0 || c < 0) continue; (RAWN[k.slice(0, c)] = RAWN[k.slice(0, c)] || new Map()).set(k.slice(c + 1), l.slice(i + 1)); }
  } catch (e) { RAW_FAIL = true; }
}
const slugName = (cc, id, name) => (RAWN[cc] && RAWN[cc].get(id)) || name;
async function namesOf(cc) {
  const f = path.join(__dirname, '..', 'js', cc + '-stations.js');
  const js = fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : await (await get(SITE + '/js/' + cc + '-stations.js?x=' + Math.floor(Date.now() / 3600000))).text();   // ?x: il dominio tiene i js in cache 4 ore (i nomi corretti il 19.12 arrivavano vecchi)
  const m = new Map(), body = (/=\s*"([\s\S]*)"/.exec(js) || [])[1] || '';
  for (const l of body.split('\\n')) { const p = l.split('|'); if (p.length >= 4) m.set(p[0], p[1]); }
  for (const [id, nm] of Object.entries(EXTRA_NAMES[cc] || {})) if (!m.has(id)) m.set(id, nm);
  return m;
}
async function pool(n, items, fn) {   // al massimo n alla volta, nell'ordine
  let i = 0; const run = async () => { while (i < items.length) { const it = items[i++]; await fn(it); } };
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, run));
}
async function get(url, auth) {
  const r = await fetch(url, { headers: { 'User-Agent': 'railpulse-tools', ...(auth ? { Authorization: 'Bearer ' + KEY } : {}) } });
  if (!r.ok) { const e = new Error(url + ' → HTTP ' + r.status); e.status = r.status; throw e; }
  return r;
}
async function readShard(name) {
  try { const buf = Buffer.from(await (await get(SITE + '/api/live/trn/' + name + '?x=' + Date.now())).arrayBuffer()); return JSON.parse(zlib.gunzipSync(buf).toString('utf8')); }
  catch (e) { if (e.status === 404) return null; throw e; }
}
async function putShard(name, obj) {
  const body = zlib.gzipSync(JSON.stringify(obj));
  if (body.length > 1900000) throw new Error(name + ': fetta troppo grande (' + body.length + ' byte)');
  const r = await fetch(SITE + '/api/live/trn/' + name, { method: 'PUT', body, headers: { Authorization: 'Bearer ' + KEY, 'Content-Type': 'application/octet-stream', 'User-Agent': 'railpulse-tools' } });
  if (!r.ok) throw new Error(name + ' → PUT ' + r.status + ' ' + (await r.text()));
  return body.length;
}
// unisce i cassetti delle fette nell'ordine delle fette (0…N-1), qualunque sia l'ordine in cui sono state lette; dà il numero dei treni con un numero
function joinSlots(slots, into, index) {
  let ntr = 0;
  for (const B of slots) {
    if (!B) continue;
    for (const k of Object.keys(into)) for (const q of B[k] || []) into[k].push(q);
    for (const [b, e] of B.idx || []) (index[b] || (index[b] = [])).push(e);
    ntr += B.ntr || 0;
  }
  return ntr;
}
async function main() {
  await loadRaw(); await loadReg();
  const args = process.argv.slice(2), dirI = args.indexOf('--dir'), dir = dirI >= 0 ? args[dirI + 1] : '', onlyI = args.indexOf('--only');
  const day = args.find((a) => /^\d{8}$/.test(a)) || new Date(Date.now() - 86400000).toLocaleDateString('sv-SE', { timeZone: 'Europe/Zurich' }).replace(/-/g, '');
  const up = args.includes('--upload'), final = args.includes('--final') || args.includes('--redo'), redo = args.includes('--redo'); if (up && !KEY) throw new Error('manca SOCIAL_CRON_KEY');
  // --index-only: nessun giorno nuovo; legge le fette pubbliche e rifà solo l'indice per stazione e l'elenco dei nomi (con --upload li carica, con --out <cartella> li scrive su disco)
  const DROPS = String(process.env.DROP_KEYS || '').split(',').map((x) => x.trim()).filter(Boolean).map((x) => [x.slice(0, x.indexOf('~')), x.slice(x.indexOf('~') + 1)]);
  const RENAME = args.includes('--rename') || process.env.RENAME === '1';
  const idxOnly = args.includes('--index-only'), outI = args.indexOf('--out'), outDir = outI >= 0 ? args[outI + 1] : '';
  const only = onlyI >= 0 ? args[onlyI + 1].split(',') : Object.keys(TRN_N);
  let chPos = null;
  const index = {}, pgAll = {}, sgAll = {}, rtAll = {}, factsDay = {}, best = [], worst = [], pct = {}, dn = dayNum(day), stNamesAll = {}, posAll = {}; let wrote = 0, bytes = 0, shardErr = 0, stWrote = 0;
  // indice per stazione: «treni recenti» rispetto a ieri, anche quando si rifà un giorno vecchio (--redo), altrimenti tornerebbero le chiavi d'orario vecchie
  const stDn = Math.max(dn, dayNum(new Date(Date.now() - 86400000).toLocaleDateString('sv-SE', { timeZone: 'Europe/Zurich' }).replace(/-/g, '')));
  const oldNames = up || idxOnly ? await readShard('n/0').catch(() => null) : null;   // B di ieri per paese
  const DAY = idxOnly ? { S: {} } : await D.dayData(only, day, dir, false);   // prima tutto in memoria: servono le copie dei treni di confine negli altri paesi
  for (const cc of only) {
    let list = null, names = new Map(), rows = 0, nodL = [];
    if (!idxOnly) try {
      const q = DAY.S[cc]; if (q.err) throw q.err;
      const tt = q.tt;
      list = cc === 'ch' ? trainsCh(tt, q.text, day, DAY.bor, q.rows) : trainsDay(cc, q.rows, q.reg, cc === 'gr' || cc === 'ee' ? q.pos : null, DAY.bor);
      if (cc !== 'ch') nodL = trainsDay.nod || [];
      rows = cc === 'ch' ? (tt.trips || []).filter((t) => t[1] !== 'BAT').length : q.rows.length;
      // meno del 15 % dei treni con un dato = orario o feed rotti quel giorno (come in dl_day.js): quel giorno non entra
      if (!D.usable([rows, list.length, 0])) { console.log(cc, 'escluso: solo', list.length, 'treni con un dato su', rows); list = null; }
      names = cc === 'ch' ? new Map((tt.stops || []).map((s) => [String(s[0]), s[1]])) : await namesOf(cc).catch(() => new Map());
      if (cc === 'ch') chPos = new Map((tt.stops || []).map((s) => [String(s[0]), [s[2], s[3]]]));
    } catch (e) { console.log(cc, 'saltato:', e.message); }
    // anche un paese saltato oggi resta nell'indice di ricerca: le sue fette si leggono comunque
    const renN = RENAME && cc !== 'ch' ? await namesOf(cc).catch(() => null) : null;
    const by = new Map(); for (const x of list || []) (by.get(x.sh) || by.set(x.sh, []).get(x.sh)).push(x);
    const nodBy = new Map(); for (const x of nodL) (nodBy.get(x.sh) || nodBy.set(x.sh, []).get(x.sh)).push(x.k);
    if (list) {
      let zoneOf = null;
      try {
        const R = await regions(), pos = cc === 'ch' ? chPos : await D.stationsOf(cc);
        zoneOf = zoneFinder(R[cc], pos);
      } catch (e) { console.log(cc, 'zone:', e.message); }
      factsDay[cc] = dayFacts(list, names, zoneOf, cc);
    }
    let ntr = 0; const means = [], stE = [], stTr = [], pgV = [], sgT = []; let ccErr = 0;
    const readAll = up || idxOnly;   // senza --upload né --index-only: prova in locale, fette vuote
    // Le fette si leggono 4 alla volta e finiscono nell'ordine in cui risponde la rete: ogni fetta mette i suoi treni in un cassetto suo (slots[sh]) e
    // dopo si uniscono nell'ordine delle fette. Fino al 23.12.2026 finivano direttamente negli elenchi comuni, nell'ordine d'arrivo: due giri sugli
    // stessi dati davano pagine diverse dove c'erano treni a pari merito (un altro «treno più puntuale», un'altra variante sulla pagina di una tratta).
    const slots = [];
    await pool(4, Array.from({ length: TRN_N[cc] }, (_, i) => i), async (sh) => {   // 4 fette alla volta (prima una: 9 minuti per tutto il giro)
      const B = slots[sh] = { stE: [], stTr: [], sgT: [], pgV: [], means: [], best: [], worst: [], idx: [], ntr: 0 };
      try {
        const name = cc + '/' + sh; let renamedSh = false;
        const [shard0, hist0] = readAll ? await Promise.all([readShard(name), readShard('h' + name)]) : [null, null];
        const shard = shard0 || { v: 1, cc, days: [], t: {} }, hist = hist0 || { v: 1, cc, t: {} };
        const changed = list ? merge(shard, by.get(sh) || [], day, final, redo, hist, nodBy.get(sh) || []) : false;
        // DROP_KEYS="dk~chiave,it~chiave" (ambiente): toglie per intero dallo storico i treni indicati, uno per uno (dati sbagliati che non si possono rifare)
        let dropped = false; for (const d of DROPS) if (d[0] === cc && shard.t[d[1]]) { delete shard.t[d[1]]; if (hist.t) delete hist.t[d[1]]; dropped = true; console.log('tolto dallo storico:', cc, d[1]); }
        for (const [k, t] of Object.entries(shard.t)) {
          // --rename (o RENAME=1): i nomi delle fermate di TUTTI i treni si rifanno dagli elenchi di oggi, non solo di quelli con una corsa nuova
          // (dopo un cambio dei nomi negli elenchi: senza, lo storico li prende un po' alla volta)
          if (renN && t.ids) { let ch = false; const nm = t.ids.map((id, x) => { const n = renN.get(id) || (t.nm || [])[x] || id; if (n !== (t.nm || [])[x]) ch = true; return n; }); if (ch) { t.nm = nm; renamedSh = true; } }
          if (changed) t.nm = t.ids.map((id, j) => names.get(id) || t.nm[j] || id);
          { // treni della settimana (almeno 5 corse negli ultimi 7 giorni) e ritardo medio di ogni treno negli ultimi 28 giorni (almeno 3 corse) per «batte il …%»
            const w = weekRuns(t, dn), ok = w.filter((v) => v !== -999), dur = (mOf(t.tm[t.tm.length - 1]) - mOf(t.tm[0]) + 1440) % 1440;
            if (ok.length >= 5) {
              const mean = ok.reduce((a, v) => a + Math.max(0, v), 0) / ok.length, item = [cc, k, t.n, t.nm[0], t.nm[t.nm.length - 1], ok.length, Math.round(mean * 10) / 10, dur, w.length - ok.length];
              if (ok.every((v) => v <= 2) && dur >= 120) B.best.push(item);
              B.worst.push(item);
            }
            const m28 = []; for (let i = Math.max(0, dn - 27 - t.d0); i < t.f.length; i++) { const v = t.f[i]; if (isNum(v)) m28.push(Math.max(0, v)); }
            if (m28.length >= 3) B.means.push(m28.reduce((a, v) => a + v, 0) / m28.length);
          }
          { const e = stEntries(k, t, stDn, (hist.t && hist.t[k]) || t.r); if (e.length) { for (const q of e) B.stE.push(q); B.stTr.push(t); B.sgT.push({ n: t.n, k, dest: (t.nm || [])[t.ids.length - 1] || t.ids[t.ids.length - 1], e }); } }   // indice per stazione
          if (!PG_SKIP.has(cc)) { const pv = pgVariant(k, t, stDn, cc); if (pv) B.pgV.push(pv); }   // pagine dei treni
          const num = trnNum(t.n); if (num == null) continue; B.ntr++;
          B.idx.push([trnBucket(num), [cc, k, t.n, t.nm[0], t.nm[t.nm.length - 1], t.tm[0], num, t.d0 + t.f.length - 1]]);   // ottavo campo: ultimo giorno con una corsa (la ricerca tiene la variante più recente)
        }
        if (up && (changed || dropped || (renamedSh && !idxOnly))) {
          bytes += await putShard(name, shard); wrote++;
          const cut = fitHist(hist); if (cut) console.log(name, 'memoria lunga ridotta: giorni dal', new Date(cut * 86400000).toISOString().slice(0, 10));
          bytes += await putShard('h' + name, hist); wrote++;
        }
      } catch (e) { shardErr++; ccErr++; console.log(cc + '/' + sh, 'archivio:', e.message); }   // una fetta fallita non ferma le altre del paese
    });
    ntr += joinSlots(slots, { stE, stTr, sgT, pgV, means, best, worst }, index);
    // indice per stazione del paese: solo se tutte le sue fette sono state lette (con una fetta mancante i suoi treni sparirebbero dalla ricerca)
    if (ccErr) console.log(cc, 'indice per stazione non rifatto:', ccErr, 'fette con errore');
    else if (stTr.length) {
      const bk = stIndex(cc, stE, day, oldNames && oldNames.c && oldNames.c[cc] ? oldNames.c[cc].B : 0); stNamesAll[cc] = { B: bk.length, s: stNames(stTr, EXTRA_NAMES[cc], cc) };
      await pool(6, bk.map((b, i) => [b, i]), async ([b, i]) => {
        if (up) { bytes += await putShard('s' + cc + '/' + i, b); stWrote++; }
        else if (outDir) fs.writeFileSync(path.join(outDir, 's' + cc + '-' + i + '.json'), JSON.stringify(b));
      });
      try {   // pagine delle stazioni
        const R = await regions(), P = cc === 'ch' ? await chStops() : await D.stationsOf(cc), own = zoneFinder(R[cc], new Map()), oth = Object.keys(R).filter((c2) => c2 !== cc).map((c2) => zoneFinder(R[c2], new Map()));
        const home = (p) => (own.pt(p) != null ? 1 : oth.some((z) => z.pt(p) != null) ? 0 : -1);
        posAll[cc] = P;
        // elenco dei nomi: quinto campo = paese in cui la stazione STA, se non è quello dell'archivio (Kyiv nell'orario polacco compariva come «Polonia»)
        { const occ = Object.keys(R).filter((c2) => c2 !== cc), O = await outlines().catch(() => null); for (const z of stNamesAll[cc].s) { const p = P.get(z[1][0]); if (!p || own.pt(p) != null) continue; const i = oth.findIndex((f) => f.pt(p) != null); let c2 = i >= 0 ? occ[i] : null; if (!c2 && O) c2 = Object.keys(O).find((c) => c !== cc && !R[c] && O[c].some((r) => pip(p[1], p[0], r))) || null; if (c2) { while (z.length < 4) z.push(0); z[4] = c2; } } }
        sgAll[cc] = sgBuild(cc, sgT, stNamesAll[cc].s, P, home, day, cc === 'ch' ? null : await namesOf(cc).catch(() => null));
        try { rtAll[cc] = rtBuild(cc, sgAll[cc], day); console.log(cc, 'pagine delle tratte:', rtAll[cc].list.length, 'su', rtAll[cc].pairs, 'coppie'); } catch (e2) { console.log(cc, 'pagine delle tratte:', e2.message); }
        console.log(cc, 'pagine delle stazioni:', sgAll[cc].places.length, 'stazioni,', sgAll[cc].list.length, 'in elenco; senza pagina:', JSON.stringify(sgAll[cc].skip));
      } catch (e) { console.log(cc, 'pagine delle stazioni:', e.message); }
      console.log(cc, 'indice per stazione:', stTr.length, 'treni,', stNamesAll[cc].s.length, 'nomi,', bk.length, 'secchi');
    }
    if (!ccErr && pgV.length) { pgAll[cc] = pgIndex(cc, pgV, day); console.log(cc, 'pagine dei treni:', Object.keys(pgAll[cc].out.reduce((m, b) => Object.assign(m, b.t), {})).length, 'nomi,', pgAll[cc].list.length, 'in elenco'); }
    if (means.length >= 50) { means.sort((a, b) => a - b); pct[cc] = Array.from({ length: 21 }, (_, i) => Math.round(10 * means[Math.min(means.length - 1, Math.floor((i / 20) * (means.length - 1)))]) / 10); }
    console.log(cc, 'treni del giorno', list ? list.length : '-', 'su', rows, '· in archivio con numero', ntr);
  }
  // elenco dei nomi: i paesi rifatti adesso al posto dei loro vecchi, gli altri come erano (un paese con errori resta con l'indice di ieri)
  if (Object.keys(stNamesAll).length) {
    let nm = { v: 1, day, c: {} };
    // i numeri di luogo di ieri vanno letti PRIMA di mettere i paesi rifatti al posto dei vecchi: nm.c è lo stesso oggetto di oldNames.c. Fino al 23.12.2026
    // si leggevano dopo, cioè dalle voci nuove ancora senza numero: appena un paese non veniva rifatto (la Romania, senza treni negli ultimi 8 giorni)
    // tutti i luoghi andavano a zero e ogni stazione compariva una volta per archivio («Hamburg Hbf» sei volte)
    const oldPl = {}; if (oldNames && oldNames.c) for (const cc of Object.keys(oldNames.c)) oldPl[cc] = new Map((oldNames.c[cc].s || []).map((z) => [z[0], z[5] || 0]));
    if (up && oldNames && oldNames.c) nm.c = oldNames.c;
    Object.assign(nm.c, stNamesAll); nm.day = day;
    const npl = stPlaces(nm.c, posAll, oldPl, STREG);
    console.log('elenco dei nomi: luoghi con più voci', npl, STREG ? '(registro)' : '(regola di prima)');
    if (up) bytes += await putShard('n/0', nm); else if (outDir) fs.writeFileSync(path.join(outDir, 'n-0.json'), JSON.stringify(nm));
    console.log('indice per stazione: paesi', Object.keys(stNamesAll).length, ', secchi scritti', stWrote);
  }
  if (RAW_FAIL) {   // senza i nomi del feed gli indirizzi cambierebbero: per questo giro le pagine restano quelle di ieri
    console.log('ATTENZIONE js/st-raw.js non letto: pagine di stazioni, tratte e treni NON riscritte in questo giro');
    for (const o of [sgAll, rtAll, pgAll]) for (const k of Object.keys(o)) delete o[k];
  }
  // pagine delle stazioni: secchi e elenco; poi i nomi delle stazioni estere nelle pagine dei treni
  if (Object.keys(sgAll).length) {
    const { fix, n } = sgFix(sgAll); let qw = 0, tot = 0; const sl = { v: 1, day, c: {} };
    const nl = sgLinks(sgAll);   // dopo sgFix: i nomi esteri sono già quelli del loro paese
    if (up) { const old = await readShard('m/1').catch(() => null); if (old && old.c) sl.c = old.c; }
    for (const cc of Object.keys(sgAll)) {
      sl.c[cc] = sgAll[cc].list; tot += sgAll[cc].list.length;
      // gli indirizzi di prima delle stazioni che avevano due pagine: una voce { to } che la pagina trasforma in un rimando (worker/station-page.js)
      for (const [al, to] of sgAll[cc].alias || []) sgAll[cc].out[trnSB(al, TRN_PB)].t[al] = { to };
      await pool(6, sgAll[cc].out.map((b, i) => [b, i]), async ([b, i]) => {
        if (up) { bytes += await putShard('q' + cc + '/' + i, b); qw++; }
        else if (outDir) fs.writeFileSync(path.join(outDir, 'q' + cc + '-' + i + '.json'), JSON.stringify(b));
      });
      if (pgAll[cc] && fix[cc] && fix[cc].size) for (const b of pgAll[cc].out) for (const e of Object.values(b.t)) {   // «Zuerich Hb» → «Zürich HB»
        if (!e.si) continue; const nm = (j) => fix[cc].get(e.si[j]);
        e.st = e.st.map((q, j) => (nm(j) ? [nm(j), q[1]] : q)); if (nm(0)) e.a = nm(0); if (nm(e.si.length - 1)) e.b = nm(e.si.length - 1);
      }
    }
    console.log('pagine delle stazioni: destinazioni con collegamento', nl);
    if (up) bytes += await putShard('m/1', sl); else if (outDir) fs.writeFileSync(path.join(outDir, 'm-1.json'), JSON.stringify(sl));
    console.log('pagine delle stazioni: paesi', Object.keys(sgAll).length, ', in elenco', tot, ', nomi di stazioni estere corretti', n, ', secchi scritti', qw);
  }
  // pagine delle tratte: secchi e elenco (trn/r<paese>/<secchio>, trn/m/3)
  if (Object.keys(rtAll).length) {
    let rw = 0, tot = 0; const rl = { v: 1, day, c: {} };
    if (up) { const old = await readShard('m/3').catch(() => null); if (old && old.c) rl.c = old.c; }
    for (const cc of Object.keys(rtAll)) {
      rl.c[cc] = rtAll[cc].list; tot += rtAll[cc].list.length;
      await pool(6, rtAll[cc].out.map((b, i) => [b, i]), async ([b, i]) => {
        if (up) { bytes += await putShard('r' + cc + '/' + i, b); rw++; }
        else if (outDir) fs.writeFileSync(path.join(outDir, 'r' + cc + '-' + i + '.json'), JSON.stringify(b));
      });
    }
    if (up) bytes += await putShard('m/3', rl); else if (outDir) fs.writeFileSync(path.join(outDir, 'm-3.json'), JSON.stringify(rl));
    console.log('pagine delle tratte: paesi', Object.keys(rtAll).length, ', pagine', tot, ', secchi scritti', rw);
  }
  for (const cc of Object.keys(pgAll)) for (const b of pgAll[cc].out) for (const e of Object.values(b.t)) delete e.si;
  // pagine dei treni: secchi dei paesi letti per intero e l'elenco per la sitemap (un paese non rifatto resta com'era)
  if (Object.keys(pgAll).length) {
    if (only.length === Object.keys(TRN_N).length) console.log('pagine dei treni: stesso treno in due paesi,', pgDedupe(pgAll), 'tolti dall\'elenco');
    let pw = 0, tot = 0; const ml = { v: 2, day, c: {} };   // v 2 (17.12.2026): voce = [slug, nome, partenza, arrivo], per le pagine-elenco dei paesi (/train/<paese>)
    if (up) { const old = await readShard('m/0').catch(() => null); if (old && old.c) ml.c = old.c; }
    for (const cc of Object.keys(pgAll)) {
      ml.c[cc] = pgAll[cc].list.map((sl) => { const e = pgAll[cc].out[trnSB(sl, TRN_PB)].t[sl]; return [sl, e.d || e.n, e.a, e.b]; }); tot += pgAll[cc].list.length;
      await pool(6, pgAll[cc].out.map((b, i) => [b, i]), async ([b, i]) => {
        if (up) { bytes += await putShard('p' + cc + '/' + i, b); pw++; }
        else if (outDir) fs.writeFileSync(path.join(outDir, 'p' + cc + '-' + i + '.json'), JSON.stringify(b));
      });
    }
    if (up) bytes += await putShard('m/0', ml); else if (outDir) fs.writeFileSync(path.join(outDir, 'm-0.json'), JSON.stringify(ml));
    console.log('pagine dei treni: paesi', Object.keys(pgAll).length, ', in elenco', tot, ', secchi scritti', pw);
  }
  if (idxOnly) return;
  if (shardErr) console.log('ATTENZIONE:', shardErr, 'fette non lette o non scritte: indice di ricerca non riscritto');
  if (up && !shardErr && only.length === Object.keys(TRN_N).length) for (let b = 0; b < 100; b++) { const bb = String(b).padStart(2, '0'); bytes += await putShard('i/' + bb, { v: 1, day, e: index[bb] || [] }); wrote++; }
  console.log('fette scritte', wrote, 'byte', bytes);
  // curiosità e record: giorni grezzi (tt:factsraw, solo per questo lavoro) e riassunto per /stats (tt:facts)
  if (only.length === Object.keys(TRN_N).length) {
    let raw = { v: 1, days: {} };
    if (up) try { const j = await (await get(SITE + '/api/live/tt/factsraw?x=' + Date.now())).json(); if (j && j.days) raw = j; }
      catch (e) { if (e.status !== 404) throw new Error('factsraw non leggibile (' + e.message + '): non carico'); }   // solo «non trovato» = primo giorno
    raw.days[day] = Object.assign({}, raw.days[day] || {}, factsDay); for (const d of Object.keys(raw.days)) if (dayNum(d) <= dn - 28) delete raw.days[d];
    best.sort((a, b) => b[7] - a[7] || a[6] - b[6]); worst.sort((a, b) => b[6] - a[6] || b[5] - a[5]);
    const facts = summarizeFacts(raw, day, { best: best.slice(0, 10), worst: worst.slice(0, 10) }, pct);
    console.log('curiosità: ore per', Object.keys(facts.hours).length, 'paesi, gestori per', Object.keys(facts.ops).length, ', fermate', facts.st.length, ', treni migliori', facts.best.length, ', peggiori', facts.worst.length);
    if (up) for (const [nm, obj] of [['factsraw', raw], ['facts', facts]]) {
      const r = await fetch(SITE + '/api/live/tt/' + nm, { method: 'PUT', body: zlib.gzipSync(JSON.stringify(obj)), headers: { Authorization: 'Bearer ' + KEY, 'Content-Type': 'application/octet-stream', 'User-Agent': 'railpulse-tools' } });
      console.log(nm, '→', r.status, (await r.text()).slice(0, 120));
      if (!r.ok) process.exitCode = 1;
    }
  }
}
module.exports = { RAWN, UNK, rtBuild, sgBuild, sgFix, sgLinks, sgKm, pgOk, trnShow, pgVariant, pgIndex, pgDedupe, pgListed, trnSlug, trnSB, TRN_PB, stEntries, stIndex, stNames, stPlaces, regParse, joinSlots, fitHist, typeOf, zoneFinder, pip, dayFacts, summarizeFacts, weekRuns, catOf, perStop, numOf, nbNum, trainsDay, trainsCh, merge, unmerge, dayNum };
if (require.main === module) main().catch((e) => { console.error(e.message); process.exit(1); });
