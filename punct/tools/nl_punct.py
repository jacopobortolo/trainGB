"""Paesi Bassi: puntualità di un anno, linea per linea e stazione per stazione, dall'archivio dei treni di Rijden de Treinen
(https://www.rijdendetreinen.nl/en/open-data/train-archive, CC BY 4.0, NON ufficiale: viene dalle informazioni in tempo reale di NS).
File: https://opendata.rijdendetreinen.nl/public/services/services-AAAA.csv.gz (2019-2022, uno all'anno) e services-AAAA-MM.csv.gz (dal 2023).
  python -I -X utf8 tools/nl_punct.py <cartella> [anno] [-j N]
Prepara <cartella>/cube/c<AAAA o AAAAMM>.pkl per ogni file (lo scarica, lo riassume e lo CANCELLA), poi scrive js/punct-nl-<anno>.js
(window.TB_PUNCT, stessa forma di js/punct-2026.js, cc = 'nl'), js/punct-nl-<anno>-stops.js e i CSV data/dutch-train-punctuality-<anno>-*.csv.
Nomi, paese e posizione delle stazioni: elenco di Rijden de Treinen (stations-*.csv, salvato in <cartella>).
Regole: solo treni (fuori gli autobus e la metro «ipv trein»); arrivi alle stazioni OLANDESI; il ritardo è in minuti interi come lo dà NS
(mai negativo): puntuale = meno di 3 minuti (0, 1, 2), seconda cifra meno di 5 minuti (la soglia di NS). Gli arrivi soppressi non contano
ma si contano a parte. Scartati i ritardi da 1380 minuti in su (errore del giorno nei treni tedeschi: +1440).
Linea = impresa + tipo + serie del treno (numero arrotondato al centinaio, come le «treinseries» di NS: IC 3000 = treni 3000-3099)."""
import collections, csv, datetime as dt, gzip, io, os, pickle, sys, urllib.request
from multiprocessing import Pool

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
BASE = 'https://opendata.rijdendetreinen.nl/public/'
UA = {'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch)'}
STF = ['stations-2019-07.csv', 'stations-2020-01.csv', 'stations-2022-01.csv', 'stations-2023-09.csv']
# impresa nei file -> impresa vera (Blauwnet, RRReis e R-net sono marchi di concessioni provinciali)
OPR = {'NS': 'NS', 'R-net NS': 'NS', 'NS Int': 'NS International', 'Arriva': 'Arriva', 'Blauwnet A': 'Arriva', 'RRReis A': 'Arriva',
       'Blauwnet K': 'Keolis', 'RRReis K': 'Keolis', 'Keolis': 'Keolis', 'R-net Qb': 'Qbuzz', 'DB': 'DB', 'Eurobahn': 'Eurobahn', 'VIAS': 'VIAS',
       'NMBS': 'SNCB/NMBS', 'GoVolta': 'GoVolta', 'Eu Sleeper': 'European Sleeper'}
SHORT = {'Intercity': 'IC', 'Sprinter': 'SPR', 'Intercity direct': 'ICD', 'Stoptrein': 'ST', 'Sneltrein': 'SNT', 'EuroCity': 'EC', 'Eurocity Direct': 'ECD',
         'Eurostar': 'EST', 'Nightjet': 'NJ', 'Nachttrein': 'NT', 'European Sleeper': 'ES', 'Thalys': 'THA', 'Intercity Brussel': 'IC'}
LONG = {'IC', 'ICD', 'ICE', 'EC', 'ECD', 'EST', 'NJ', 'ES', 'THA'}


def is_bus(t):
    t = t.lower()
    return 'bus' in t or 'metro' in t or 'taxi' in t or 'tram' in t


def files(Y):
    now = dt.date.today(); out = []
    for y in range(2019, Y + 1):
        if y <= 2022: out.append(str(y))
        else: out += ['%d%02d' % (y, m) for m in range(1, 13) if dt.date(y, m, 1) < dt.date(now.year, now.month, 1)]
    return out


def url(k):
    return BASE + 'services/services-%s.csv.gz' % (k if len(k) == 4 else k[:4] + '-' + k[4:])


def stations(src):
    out = {}
    for f in STF:   # dal più vecchio al più nuovo: vince l'elenco più recente
        p = os.path.join(src, f)
        if not os.path.exists(p):
            with urllib.request.urlopen(urllib.request.Request(BASE + 'stations/' + f, headers=UA), timeout=60) as r: open(p, 'wb').write(r.read())
        for x in csv.DictReader(open(p, encoding='utf-8')):
            try: la, lo = round(float(x['geo_lat']), 4), round(float(x['geo_lng']), 4)
            except (KeyError, ValueError): continue
            out[x['code'].upper()] = [x.get('name_long') or x.get('name_medium'), la, lo, (x.get('country') or '').upper()]
    return out


def month(path, NL):
    A = collections.defaultdict(lambda: [0, 0, 0, 0])      # (id linea, verso, stazione) -> [arrivi, <3 min, <5 min, minuti di ritardo]
    S = collections.defaultdict(lambda: [0, 0, 0, 0])
    D = collections.defaultdict(lambda: [0, 0])
    Hh = collections.defaultdict(lambda: [0, 0])
    LH = collections.defaultdict(lambda: [0, 0])
    O = collections.defaultdict(lambda: [0, 0, 0])
    R = collections.defaultdict(int)
    SEQ = collections.defaultdict(lambda: [0, 0])
    LN = {}
    sched = canc = n = 0

    def flush(rows, sv):
        nonlocal sched, canc, n
        if not rows: return
        day, typ, comp, num = sv
        we = dt.date.fromisoformat(day).weekday() >= 5
        try: ser = int(num) // 100 * 100
        except ValueError: ser = None
        op = OPR.get(comp, comp)
        lid = None
        if ser is not None:
            lid = op + '|' + typ + '|' + str(ser); LN[lid] = (op, SHORT.get(typ, typ) + ' ' + str(ser), typ)
        di = rows[0][0] + '>' + rows[-1][0]
        if lid: R[(lid, di)] += 1
        for idx, (st, at, ad, ac) in enumerate(rows, 1):
            if not at or st not in NL: continue
            sched += 1
            if ac == 'true': canc += 1; continue
            if ad == '': continue
            d = int(ad)
            if d > 360 or d < 0: continue   # oltre 6 ore: scartato come negli altri paesi (comprende l'errore +1440 dei treni tedeschi)
            n += 1
            o3 = 1 if d < 3 else 0; o5 = 1 if d < 5 else 0
            a = S[st]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += d
            a = D[day]; a[0] += 1; a[1] += o3
            a = O[op]; a[0] += 1; a[1] += o3; a[2] += o5
            h = int(at[11:13])
            a = Hh[(h, we)]; a[0] += 1; a[1] += o3
            if lid:
                a = A[(lid, di, st)]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += d
                q = SEQ[(lid, di, st)]; q[0] += idx; q[1] += 1
                if not we: a = LH[(lid, h)]; a[0] += 1; a[1] += o3

    rd = csv.reader(io.TextIOWrapper(gzip.open(path), encoding='utf-8')); next(rd)
    cur = None; rows = []; sv = None
    for x in rd:
        if x[0] != cur:
            flush(rows, sv); cur = x[0]; rows = []; sv = (x[1], x[2], x[3], x[4]); skip = is_bus(x[2])
        if skip: continue
        rows.append((x[9].upper(), x[11], x[12], x[13]))
    flush(rows, sv)
    print(os.path.basename(path), n, 'arrivi su', sched, '| soppressi', canc, flush=True)
    return dict(A=dict(A), S=dict(S), D=dict(D), H=dict(Hh), LH=dict(LH), O=dict(O), R=dict(R), SEQ=dict(SEQ), LN=LN, sched=sched, canc=canc)


def cube(job):
    src, k, NL = job
    out = os.path.join(src, 'cube', 'c%s.pkl' % k)
    if os.path.exists(out): return out
    f = os.path.join(src, 'f%s.csv.gz' % k)
    try:
        for i in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(url(k), headers=UA), timeout=900) as r, open(f + '.dl', 'wb') as w:
                    while True:
                        b = r.read(1 << 22)
                        if not b: break
                        w.write(b)
                os.replace(f + '.dl', f)
                break
            except Exception as e:
                print(k, 'scaricamento fallito', i + 1, e, flush=True)
                if i == 2: return None
        q = month(f, NL)
    finally:
        for g in (f, f + '.dl'):
            if os.path.exists(g): os.remove(g)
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
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    J = int(sys.argv[sys.argv.index('-j') + 1]) if '-j' in sys.argv else 4
    if '-j' in sys.argv: a = [x for x in a if x != str(J)]
    src = a[0]; Y = int(a[1]) if len(a) > 1 else 2026
    ST = stations(src)
    NL = {k for k, v in ST.items() if v[3] == 'NL'}
    ks = files(Y)
    with Pool(J) as p: outs = dict(zip(ks, p.map(cube, [(src, k, NL) for k in ks])))
    cur = [k for k in ks if k[:4] == str(Y) and outs.get(k)]
    if not cur: sys.exit('nessun mese per il ' + str(Y))
    A, S, D, Hh, LH, O, R, SEQ, LN = {}, {}, {}, {}, {}, {}, {}, {}, {}; sched = canc = 0
    for k in cur:
        q = pickle.load(open(outs[k], 'rb'))
        add(A, q['A'], 4); add(S, q['S'], 4); add(D, q['D'], 2); add(Hh, q['H'], 2); add(LH, q['LH'], 2); add(O, q['O'], 3); add(SEQ, q['SEQ'], 2); LN.update(q['LN'])
        for kk, v in q['R'].items(): R[kk] = R.get(kk, 0) + v
        sched += q['sched']; canc += q['canc']
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    nm = lambda st: (ST.get(st) or [st])[0]
    T = [sum(v[i] for v in S.values()) for i in range(4)]
    lns = collections.defaultdict(lambda: [0, 0, 0, 0]); dirs = collections.defaultdict(dict)
    for (lid, di, st), v in A.items():
        x = lns[lid]
        for i in range(4): x[i] += v[i]
        dirs[lid].setdefault(di, {})[st] = v
    lines, lstops, lids = [], [], []
    for lid, v in sorted(lns.items(), key=lambda kv: kv[1][1] / kv[1][0]):
        if v[0] < 20000 or int(lid.rsplit('|', 1)[1]) >= 100000: continue   # numeri a 6 cifre (303600…): treni straordinari, non una linea
        dd = sorted(dirs[lid].items(), key=lambda kv: -R.get((lid, kv[0]), 0))
        top = dd[0][0].split('>')
        op, rel, typ = LN[lid]
        kind = 'l' if rel.split(' ')[0] in LONG else 'r'
        lines.append([op, rel, nm(top[0]), nm(top[1]), v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(60 * v[3] / v[0]), kind, [pc(v[1], v[0])]]); lids.append(lid)
        out = []; used = set()
        for di, pts in dd:
            if len(out) == 2: break
            if di in used or (out and di.split('>')[1] == out[0][3]): continue
            used.add(di)
            order = sorted(pts, key=lambda st: SEQ[(lid, di, st)][0] / SEQ[(lid, di, st)][1])
            rows = [[nm(st), pts[st][0], pc(pts[st][1], pts[st][0])] for st in order if pts[st][0] >= 300]
            if len(rows) >= 3: out.append([nm(di.split('>')[1]), R.get((lid, di), 0), rows, di.split('>')[1]])
        out = [o[:3] for o in out]
        tot = sum(x[0] for (l2, h), x in LH.items() if l2 == lid)
        hours = [[h, pc(x[1], x[0])] for (l2, h), x in sorted(LH.items(), key=lambda kv: kv[0][1]) if l2 == lid and x[0] >= max(300, tot / 60)]
        lstops.append([out, hours])
    st = sorted((s for s, v in S.items() if v[0] >= 10000 and s in ST), key=lambda s: -S[s][0])
    stns = [[nm(s), S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0]), ST[s][1], ST[s][2], [pc(S[s][1], S[s][0])]] for s in st]
    ops = sorted(([o, v[0], pc(v[1], v[0]), pc(v[2], v[0])] for o, v in O.items() if v[0] >= 100000), key=lambda r: r[2])
    days = sorted(D)
    cal = sorted([d, pc(v[1], v[0])] for d, v in D.items())
    dl = sorted(cal, key=lambda r: r[1])
    wd = [[0, 0], [0, 0]]
    for d, v in D.items():
        k = 1 if dt.date.fromisoformat(d).weekday() >= 5 else 0; wd[k][0] += v[0]; wd[k][1] += v[1]
    mm = collections.defaultdict(lambda: [0, 0])
    for d, v in D.items(): m = int(d[5:7]); mm[m][0] += v[0]; mm[m][1] += v[1]
    hh = collections.defaultdict(lambda: [0, 0])
    for (h, we), v in Hh.items():
        if not we: hh[h][0] += v[0]; hh[h][1] += v[1]
    months = [[m, pc(v[1], v[0])] for m, v in sorted(mm.items())]
    # ---- anni passati (interi), dai cubi; la curva mensile dai giorni
    PAST = {}
    for k in ks:
        y = int(k[:4])
        if y >= Y or not outs.get(k): continue
        q = pickle.load(open(outs[k], 'rb')); g = PAST.setdefault(y, dict(S={}, ln={}, stops=collections.defaultdict(set), D={}))
        add(g['S'], q['S'], 4); add(g['D'], q['D'], 2)
        for (lid, di, s), v in q['A'].items():
            x = g['ln'].setdefault(lid, [0, 0])
            x[0] += v[0]; x[1] += v[1]
            if v[0] >= 50: g['stops'][lid].add(s)
    full = [y for y in sorted(PAST) if len({d[5:7] for d in PAST[y]['D']}) == 12]
    yy = full + [Y]
    YS = {y: PAST[y]['S'] for y in full}; YS[Y] = S
    tot = lambda Sx: [sum(v[i] for v in Sx.values()) for i in range(2)]
    panel = [s for s in S if all(s in YS[y] and YS[y][s][0] >= 2000 for y in yy)]
    years = []
    for y in yy:
        t = tot(YS[y]); n = sum(YS[y][s][0] for s in panel); l = sum(YS[y][s][1] for s in panel)
        years.append([y, pc(l, n), n, None, pc(t[1], t[0]), None])

    def mon(Dd):
        m2 = collections.defaultdict(lambda: [0, 0])
        for d, v in Dd.items(): m2[int(d[:4] + d[5:7])][0] += v[0]; m2[int(d[:4] + d[5:7])][1] += v[1]
        return [[k, pc(v[1], v[0])] for k, v in sorted(m2.items()) if v[0]]
    monthly = [r for y in full for r in mon(PAST[y]['D'])] + [[Y * 100 + m, p] for m, p in months]
    mine = {lid: set(s for (l2, di, s), v in A.items() if l2 == lid and v[0] >= 50) for lid in lns}

    def ln_hist(lid, c):
        out = []
        for y in yy:
            if y == Y: out.append(c); continue
            g = PAST[y]; v = g['ln'].get(lid); o = g['stops'].get(lid, set()); m2 = mine[lid]
            j = len(m2 & o) / len(m2 | o) if (m2 | o) else 0
            out.append(pc(v[1], v[0]) if v and v[0] >= 15000 and j >= .6 else None)
        return out
    for lid, r in zip(lids, lines): r[9] = ln_hist(lid, r[5])
    for s, r in zip(st, stns):
        r[6] = [pc(YS[y][s][1], YS[y][s][0]) if s in YS[y] and YS[y][s][0] >= 2000 else None for y in yy]
    print('anni interi', full, '| insieme fisso', len(panel), 'stazioni')
    print('anni (anno, tutte, insieme fisso)', [(y[0], y[4], y[1]) for y in years])
    out = dict(cc='nl', y=Y, frm=days[0], to=days[-1], days=len(days), n=T[0], sched=sched - canc, runs=sum(R.values()),
               p3=pc(T[1], T[0]), p5=pc(T[2], T[0]), avg=round(60 * T[3] / T[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
               canc=pc(canc, sched), months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > T[0] / 200],
               worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=ops, hist=None, lines=lines, stations=stns,
               yy=yy, years=years, panel=len(panel), monthly=monthly)
    HEAD = "// Generato da tools/nl_punct.py dall'archivio dei treni di Rijden de Treinen (CC BY 4.0, non ufficiale): non modificare a mano.\n"
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-nl-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + __import__('json').dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-nl-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + __import__('json').dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRC = 'Source: Rijden de Treinen train archive (CC BY 4.0, unofficial, from NS real-time data). Analysis: RailPulse, https://railpulse.ch/punctuality-nl-%d' % Y

    def wcsv(name, head, rows):
        with open(os.path.join(ROOT, 'data', 'dutch-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + SRC + '. Period: %s to %s. On time = arrival delay under 3 whole minutes, trains only, Dutch stations.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
    wcsv('lines', ['rank_least_punctual', 'operator', 'line', 'from', 'to', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[:8] + ['long-distance' if r[8] == 'l' else 'regional'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stns])
    wcsv('line-stops', ['line', 'from', 'to', 'towards', 'stop_order', 'stop', 'arrivals', 'on_time_3min_pct'],
         [[lines[i][1], lines[i][2], lines[i][3], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
    wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'arrivals_fixed_stations', 'on_time_3min_pct_all'], [[y[0], y[1], y[2], y[4]] for y in years])
    wcsv('operators', ['operator', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct'], ops)
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    print('arrivi', T[0], 'su', sched, 'soppressi', canc, out['canc'], '% | p3', out['p3'], 'p5', out['p5'], 'ritardo medio s', out['avg'], '| linee', len(lines), 'stazioni', len(stns))
    print('feriali/fine settimana', out['wk'], 'mesi', months, 'imprese', ops)
    print('peggiori', [(r[0], r[1], r[2], r[3], r[4], r[5]) for r in lines[:8]]); print('migliori', [(r[1], r[2], r[3], r[5]) for r in lines[-5:]])
    print('stazioni', [(r[0], r[1], r[2]) for r in stns[:10]], 'giorni peggiori', dl[:5])
    for f in ('js/punct-nl-%d.js' % Y, 'js/punct-nl-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')


if __name__ == '__main__':
    main()
