"""Belgio: puntualità di un anno, linea per linea e stazione per stazione, dai file mensili di Infrabel
(«Maandelijkse bestanden met ruwe gegevens van stiptheid», CC0: https://opendata.infrabel.be/explore/dataset/stiptheid-gegevens-maandelijksebestanden/ ;
file https://fr.ftp.opendatasoft.com/infrabel/PunctualityHistory/Data_raw_punctuality_AAAAMM.csv, 250-350 MB l'uno).
  python -I -X utf8 tools/be_punct.py <cartella con i CSV e ptcar-names.json> [anno]
Prima: node tools/be_punct_geo.js <cartella>/ptcar.json  (nomi e posizioni dei punti).
Scrive js/punct-be-<anno>.js (window.TB_PUNCT, stessa forma di js/punct-2026.js della Svizzera, con cc = 'be'), js/punct-be-<anno>-stops.js
e i CSV data/belgian-train-punctuality-<anno>-*.csv.
Regole: i file hanno una riga per ogni punto toccato da ogni treno, ANCHE dove passa senza fermarsi: fermata vera = OP1_COD «=» oppure vuoto
(capolinea); «P» e «D» sono passaggi. Si contano gli arrivi alle fermate vere (DELAY_ARR in secondi). Puntuale = meno di 180 s (come la pagina
svizzera); la seconda cifra è «meno di 5 minuti» (300 s), uguale per tutti i paesi dal 3.12.2026 (la soglia belga ufficiale è 6 minuti). I treni soppressi non ci sono (il file ha solo i treni che
hanno circolato). Linea = RELATION (IC 26, S3, L 02); fuori le voci generiche (P = treni di punta, EXTRA, INT, ICE, EURST…)."""
import collections, csv, datetime as dt, glob, json, os, pickle, re, sys, urllib.request
from multiprocessing import Pool

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
MON = {m: i + 1 for i, m in enumerate('JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split())}
LINE = re.compile(r'^(IC|S|L)\s?\d')
# Fino al 2025 i file chiamano i treni S con una sigla interna: «L B1-2» = S1-2 (Bruxelles), «L A2-1» = S32-1 (Anversa), «L L1-1» = S41-1 (Liegi),
# «L G2» = S52 (Gand), «L C1-2» = S61-2 (Charleroi). Dal 2026 hanno il nome S. Qui prendono il nome di oggi, così le pagine degli anni passati
# hanno le linee S e la loro storia continua (il confronto tra anni resta protetto dal 60 % di fermate in comune).
OLD_LS = re.compile(r'^L S\d+(-\d+)?$'); OLD_S = re.compile(r'^L ([ABCGL])(\d+)(-\d+)?$'); OLD_P = {'B': '', 'A': '3', 'L': '4', 'G': '5', 'C': '6'}


def relname(rel):
    m = OLD_S.match(rel)
    if m: return 'S%s%s%s' % (OLD_P[m.group(1)], m.group(2), m.group(3) or '')
    return rel[2:] if OLD_LS.match(rel) else rel   # «L S63-1» (dicembre 2022 – settembre 2023) = S63-1
BINS = 60   # istogramma: passi di 30 s da -5 a +25 minuti


def iso(d):   # 01OCT2026 -> 2026-10-01
    return '%s-%02d-%s' % (d[5:9], MON[d[2:5]], d[0:2])


def month(path):
    A = collections.defaultdict(lambda: [0, 0, 0, 0])      # (linea, direzione, punto) -> [arrivi, <3 min, <5 min, secondi di ritardo]
    S = collections.defaultdict(lambda: [0, 0, 0, 0])      # punto
    D = collections.defaultdict(lambda: [0, 0])            # giorno
    Hh = collections.defaultdict(lambda: [0, 0])           # (ora, fine settimana)
    LH = collections.defaultdict(lambda: [0, 0])           # (linea, ora) nei giorni feriali
    O = collections.defaultdict(lambda: [0, 0, 0])         # impresa
    R = collections.defaultdict(int)                       # (linea, direzione) -> corse
    SEQ = collections.defaultdict(lambda: [0, 0])          # (linea, direzione, punto) -> [somma delle posizioni, n]
    HG = [0] * (BINS + 2)
    wk = {}
    prev = None; idx = 0; n = 0
    with open(path, encoding='utf-8', errors='replace', newline='') as fh:
        rd = csv.DictReader(fh); F = rd.fieldnames or []
        # come riconoscere una fermata vera: OP1_COD dal 2025 circa, THOP1_COD dal 2017 circa (stessi codici: «=» fermata, P/D passaggi);
        # nei file più vecchi nessun codice: fermata = sosta prevista (arrivo diverso dalla partenza) o capolinea. Perde le fermate senza sosta
        # (nel 2026 l'11 % delle fermate vere): per questo quegli anni hanno l'avviso «misurato diversamente».
        col = 'OP1_COD' if 'OP1_COD' in F else 'THOP1_COD' if 'THOP1_COD' in F else None
        for r in rd:
            key = (r['DATDEP'], r['TRAIN_NO'])
            rel = relname(r['RELATION']); di = r['RELATION_DIRECTION']
            if key != prev:
                prev = key; idx = 0
                if rel and di: R[(rel, di)] += 1
            if col:
                if r[col] not in ('=', ''): continue    # passaggio senza fermata
            elif r['PLANNED_TIME_ARR'] and r['PLANNED_TIME_DEP'] and r['PLANNED_TIME_ARR'] == r['PLANNED_TIME_DEP']: continue
            idx += 1
            d = r['DELAY_ARR']
            if d == '': continue                          # prima fermata: nessun arrivo
            try: d = int(float(d))
            except ValueError: continue
            if d < -3600 or d > 6 * 3600: continue        # valori fuori scala
            n += 1
            o3 = 1 if d < 180 else 0; o5 = 1 if d < 300 else 0; dl = d if d > 0 else 0
            pt = r['PTCAR_NO']
            day = r['DATDEP']
            if day not in wk: wk[day] = dt.date.fromisoformat(iso(day)).weekday() >= 5
            a = S[pt]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += dl
            a = D[day]; a[0] += 1; a[1] += o3
            t = r['PLANNED_TIME_ARR']; h = int(t.split(':')[0]) if t else -1
            if h >= 0: a = Hh[(h, wk[day])]; a[0] += 1; a[1] += o3
            a = O[r['TRAIN_SERV']]; a[0] += 1; a[1] += o3; a[2] += o5
            b = (d + 300) // 30; HG[0 if b < 0 else BINS + 1 if b >= BINS else b + 1] += 1
            if rel and di and LINE.match(rel):
                a = A[(rel, di, pt)]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += dl
                q = SEQ[(rel, di, pt)]; q[0] += idx; q[1] += 1
                if h >= 0 and not wk[day]: a = LH[(rel, h)]; a[0] += 1; a[1] += o3
    print(os.path.basename(path), n, 'arrivi alle fermate', flush=True)
    return dict(A=dict(A), S=dict(S), D=dict(D), H=dict(Hh), LH=dict(LH), O=dict(O), R=dict(R), SEQ=dict(SEQ), HG=HG, rule=col or 'dwell')


URL = 'https://fr.ftp.opendatasoft.com/infrabel/PunctualityHistory/Data_raw_punctuality_%s.csv'


def cube(job):
    """Un mese → <cartella>/cube/c<AAAAMM>.pkl (una volta sola). Il CSV si legge se c'è, altrimenti si scarica, si legge e si CANCELLA
    (320 MB l'uno: 35 GB per gli anni dal 2014; i CSV già presenti restano)."""
    src, ym = job
    out = os.path.join(src, 'cube', 'c%s.pkl' % ym)
    if os.path.exists(out): return out
    f = os.path.join(src, 'Data_raw_punctuality_%s.csv' % ym); tmp = None
    if not os.path.exists(f):
        tmp = f + '.dl'
        for k in range(3):
            try:
                req = urllib.request.Request(URL % ym, headers={'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch)'})
                with urllib.request.urlopen(req, timeout=600) as r, open(tmp, 'wb') as w:
                    while True:
                        b = r.read(1 << 22)
                        if not b: break
                        w.write(b)
                break
            except Exception as e:
                print(ym, 'scaricamento fallito', k + 1, e, flush=True)
                if k == 2: return None
        f = tmp
    try: q = month(f)
    finally:
        if tmp and os.path.exists(tmp): os.remove(tmp)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out + '.part', 'wb') as w: pickle.dump(q, w)
    os.replace(out + '.part', out)
    return out


def add(dst, src, n):
    for k, v in src.items():
        a = dst.get(k)
        if a is None: dst[k] = list(v) if isinstance(v, list) else v
        elif isinstance(v, list):
            for i in range(n): a[i] += v[i]
        else: dst[k] = a + v


def main():
    src = sys.argv[1]; Y = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
    NAMES = json.load(open(os.path.join(src, 'ptcar-names.json'), encoding='utf-8'))
    byUp = {v[4]: v[0] for v in NAMES.values() if v[4]}
    # i mesi dell'anno: dai cubi (tools/be_cubes.py li prepara; qui si fanno quelli che mancano dai CSV presenti)
    yms = sorted(set(os.path.basename(f)[21:27] for f in glob.glob(os.path.join(src, 'Data_raw_punctuality_%d??.csv' % Y)))
                 | set(os.path.basename(f)[1:7] for f in glob.glob(os.path.join(src, 'cube', 'c%d??.pkl' % Y))))
    if not yms: sys.exit('nessun mese per il ' + str(Y))
    with Pool(min(5, len(yms))) as p: outs = p.map(cube, [(src, ym) for ym in yms])
    parts = [pickle.load(open(o, 'rb')) for o in outs if o]
    A, S, D, Hh, LH, O, R, SEQ = {}, {}, {}, {}, {}, {}, {}, {}; HG = [0] * (BINS + 2)
    for q in parts:
        add(A, q['A'], 4); add(S, q['S'], 4); add(D, q['D'], 2); add(Hh, q['H'], 2); add(LH, q['LH'], 2); add(O, q['O'], 3); add(SEQ, q['SEQ'], 2)
        for k, v in q['R'].items(): R[k] = R.get(k, 0) + v
        for i, v in enumerate(q['HG']): HG[i] += v
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    nm = lambda pt: (NAMES.get(pt) or [None])[0] or ('#' + pt)
    nice = lambda up: byUp.get(up.strip()) or up.strip().title()
    T = [sum(v[i] for v in S.values()) for i in range(4)]
    # linee
    rels = collections.defaultdict(lambda: [0, 0, 0, 0]); dirs = collections.defaultdict(dict)
    for (rel, di, pt), v in A.items():
        a = rels[rel]
        for i in range(4): a[i] += v[i]
        dirs[rel].setdefault(di, {})[pt] = v
    lines, lstops = [], []
    for rel, v in sorted(rels.items(), key=lambda kv: kv[1][1] / kv[1][0]):
        if v[0] < 20000: continue
        dd = sorted(dirs[rel].items(), key=lambda kv: -R.get((rel, kv[0]), 0))[:2]
        m = re.match(r'^[^:]*:\s*(.+?)\s*->\s*(.+)$', dd[0][0])
        a, b = (nice(m.group(1)), nice(m.group(2))) if m else ('', '')
        kind = 'l' if rel.startswith('IC') else 'r'
        lines.append(['SNCB', rel, a, b, v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(v[3] / v[0]), kind, [pc(v[1], v[0])]])
        out = []
        for di, pts in dd:
            order = sorted(pts, key=lambda pt: SEQ[(rel, di, pt)][0] / SEQ[(rel, di, pt)][1])
            rows = [[nm(pt), pts[pt][0], pc(pts[pt][1], pts[pt][0])] for pt in order if pts[pt][0] >= 300]
            mm = re.match(r'^[^:]*:\s*(.+?)\s*->\s*(.+)$', di)
            if len(rows) >= 3: out.append([nice(mm.group(2)) if mm else rows[-1][0], R.get((rel, di), 0), rows])
        tot = sum(x[0] for (r2, h), x in LH.items() if r2 == rel)
        hours = [[h, pc(x[1], x[0])] for (r2, h), x in sorted(LH.items(), key=lambda kv: kv[0][1]) if r2 == rel and x[0] >= max(300, tot / 60)]
        lstops.append([out, hours])
    # stazioni
    st = sorted((pt for pt, v in S.items() if v[0] >= 10000 and pt in NAMES), key=lambda pt: -S[pt][0])
    stations = [[nm(pt), S[pt][0], pc(S[pt][1], S[pt][0]), pc(S[pt][2], S[pt][0]), NAMES[pt][1], NAMES[pt][2], [pc(S[pt][1], S[pt][0])]] for pt in st]
    days = sorted(D)
    cal = sorted([iso(d), pc(v[1], v[0])] for d, v in D.items())
    dl = sorted(cal, key=lambda r: r[1])
    wd = [[0, 0], [0, 0]]
    for d, v in D.items():
        k = 1 if dt.date.fromisoformat(iso(d)).weekday() >= 5 else 0; wd[k][0] += v[0]; wd[k][1] += v[1]
    mm = collections.defaultdict(lambda: [0, 0])
    for d, v in D.items(): m = MON[d[2:5]]; mm[m][0] += v[0]; mm[m][1] += v[1]
    hh = collections.defaultdict(lambda: [0, 0])
    for (h, we), v in Hh.items():
        if not we: hh[h][0] += v[0]; hh[h][1] += v[1]
    OPN = {'SNCB/NMBS': 'SNCB', 'THI-FACT': 'Eurostar', 'EURSLEEPER': 'European Sleeper'}
    ops = sorted(([OPN.get(o, o), v[0], pc(v[1], v[0]), pc(v[2], v[0])] for o, v in O.items() if v[0] >= 5000), key=lambda r: r[2])
    ops = [r for r in ops if r[1] >= 100000]
    if len(ops) < 2: ops = []   # una sola impresa grande (SNCB): la classifica per impresa non dice niente (Eurostar ha pochi arrivi in Belgio)
    months = [[m, pc(v[1], v[0])] for m, v in sorted(mm.items())]
    # ---- anni passati, dai cubi mensili (dal 2014). Anni INTERI; l'anno in corso fino all'ultimo mese pubblicato.
    PAST = {}
    for f in sorted(glob.glob(os.path.join(src, 'cube', 'c??????.pkl'))):
        ym = os.path.basename(f)[1:7]; y = int(ym[:4])
        if y >= Y: continue
        q = pickle.load(open(f, 'rb')); g = PAST.setdefault(y, dict(S={}, rel={}, stops=collections.defaultdict(set), mon=[], rule=set()))
        add(g['S'], q['S'], 4); g['rule'].add(q.get('rule', 'OP1_COD'))
        for (rel, di, pt), v in q['A'].items():
            a = g['rel'].setdefault(rel, [0, 0])
            a[0] += v[0]; a[1] += v[1]
            if v[0] >= 50: g['stops'][rel].add(pt)
        g['mon'].append((ym, sum(v[0] for v in q['S'].values()), sum(v[1] for v in q['S'].values())))
    full = [y for y in sorted(PAST) if len(PAST[y]['mon']) == 12]
    yy = full + [Y]
    YS = {y: PAST[y]['S'] for y in full}; YS[Y] = S
    tot = lambda Sx: [sum(v[i] for v in Sx.values()) for i in range(2)]
    panel = [pt for pt in S if all(pt in YS[y] and YS[y][pt][0] >= 2000 for y in yy)]
    years = []
    for y in yy:
        t = tot(YS[y]); n = sum(YS[y][pt][0] for pt in panel); l = sum(YS[y][pt][1] for pt in panel)
        years.append([y, pc(l, n), n, None, pc(t[1], t[0]), None])
    monthly = [[int(ym), pc(l, n)] for y in sorted(PAST) for ym, n, l in PAST[y]['mon'] if n] + [[Y * 100 + m, p] for m, p in months]
    dwell = [y for y in full if 'dwell' in PAST[y]['rule']]
    mine = {rel: set(pt for (r2, di, pt), v in A.items() if r2 == rel and v[0] >= 50) for rel in rels}
    def ln_hist(rel, cur):   # stessa sigla E almeno il 60 % di fermate in comune: altrimenti vuoto (le sigle belghe sono state rinumerate nel 2014)
        out = []
        for y in yy:
            if y == Y: out.append(cur); continue
            g = PAST[y]; v = g['rel'].get(rel); o = g['stops'].get(rel, set()); m2 = mine[rel]
            j = len(m2 & o) / len(m2 | o) if (m2 | o) else 0
            out.append(pc(v[1], v[0]) if v and v[0] >= 10000 and j >= .6 else None)
        return out
    for r in lines: r[9] = ln_hist(r[1], r[5])
    for pt, r in zip(st, stations):
        r[6] = [pc(YS[y][pt][1], YS[y][pt][0]) if pt in YS[y] and YS[y][pt][0] >= 3000 else None for y in yy]
    print('anni interi', full, 'regola della sosta (senza codice) negli anni', dwell, '| insieme fisso', len(panel), 'stazioni')
    print('anni', [(y[0], y[4], y[1]) for y in years])
    isos = sorted(iso(d) for d in days)
    out = dict(cc='be', y=Y, frm=isos[0], to=isos[-1], days=len(days), n=T[0], sched=T[0], runs=sum(R.values()),
               p3=pc(T[1], T[0]), p5=pc(T[2], T[0]), avg=round(T[3] / T[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
               months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > T[0] / 200],
               worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=ops, hist={'r': HG}, lines=lines, stations=stations,
               yy=yy, years=years, panel=len(panel), monthly=monthly, dwell=dwell)
    HEAD = '// Generato da tools/be_punct.py dai file mensili di puntualità di Infrabel (CC0): non modificare a mano.\n'
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-be-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-be-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRC = 'Source: Infrabel open data (raw punctuality data, CC0). Analysis: RailPulse, https://railpulse.ch/punctuality-be-%d' % Y

    def wcsv(name, head, rows):
        with open(os.path.join(ROOT, 'data', 'belgian-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + SRC + '. Period: %s to %s. On time = arrival less than 180 s after the timetable, at real stops only.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
    wcsv('lines', ['rank_least_punctual', 'operator', 'line', 'from', 'to', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[:8] + ['intercity' if r[8] == 'l' else 'local'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stations])
    wcsv('line-stops', ['line', 'towards', 'stop_order', 'stop', 'arrivals', 'on_time_3min_pct'],
         [[lines[i][1], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'arrivals_fixed_stations', 'on_time_3min_pct_all'], [[y[0], y[1], y[2], y[4]] for y in years])
    print('arrivi', T[0], 'p3', out['p3'], 'p5', out['p5'], 'ritardo medio s', out['avg'], '| linee', len(lines), 'stazioni', len(stations), 'imprese', ops)
    print('feriali/fine settimana', out['wk'], 'mesi', months)
    print('peggiori', [(r[1], r[2], r[3], r[5], r[6]) for r in lines[:6]]); print('migliori', [(r[1], r[2], r[3], r[5]) for r in lines[-5:]])
    print('stazioni peggiori', [(r[0], r[2]) for r in sorted(stations[:40], key=lambda r: r[2])[:5]], 'giorni peggiori', dl[:4])
    for f in ('js/punct-be-%d.js' % Y, 'js/punct-be-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')


if __name__ == '__main__':
    main()
