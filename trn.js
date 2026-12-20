// Storico per treno (dal 24.11.2026): funzioni comuni a train.html (pagina del treno), alle mappe (link dalla scheda del treno) e a tools/trn_build.js.
// Un treno si riconosce da un giorno all'altro da: fermata di partenza | ora di partenza programmata (HHMM, ora locale del paese) | fermata d'arrivo.
// Gli archivi sono divisi in «fette» per paese (trnShard: dipende solo da partenza e arrivo, così un'ora spostata di qualche minuto si ritrova nella stessa fetta).
// Il blocco tra /*TRN*/ e /*/TRN*/ è copiato IDENTICO in tools/trn_build.js (una prova controlla che siano uguali).
(function () {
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
  const T = { N: TRN_N, TZ: TRN_TZ, hm: trnHm, sid: trnSid, key: trnKey, shard: trnShard, num: trnNum, bucket: trnBucket, sb: trnSB, slug: trnSlug, show: trnShow, PB: TRN_PB };
  // link alla pagina del treno da una corsa della mappa: o/d = id delle fermate di partenza e arrivo, ms = partenza programmata
  T.url = (cc, o, d, ms, name, lang) => '/train?c=' + cc + '&k=' + encodeURIComponent(trnKey(o, trnHm(cc, ms), d)) + (name ? '&n=' + encodeURIComponent(name) : '') + (lang ? '&l=' + lang : '');
  T.page = (cc, name, lang) => '/train/' + cc + '/' + trnSlug(trnShow(cc, name)) + (lang ? '?l=' + lang : '');   // pagina del treno con indirizzo proprio (worker/train-page.js)
  if (typeof window !== 'undefined') { window.TB = window.TB || {}; window.TB.trn = T; }
  if (typeof module !== 'undefined') module.exports = T;
})();
