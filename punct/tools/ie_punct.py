"""Irlanda: puntualità di un anno, linea per linea e stazione per stazione, dallo storico dell'API di Irish Rail
(getTrainMovementsXML, raccolto da tools/ie_hist.py in <cartella>/days/<AAAAMMGG>.json.gz; nessuna licenza scritta, «as is»).
  python -I -X utf8 tools/ie_punct.py <cartella> [anno] [-j N]
Prepara <cartella>/cube/c<AAAAMM>.pkl per ogni mese INTERO già scaricato (tutti i giorni presenti; un riassunto già fatto non si rifà
e vale anche senza i giorni, come sul lavoro di GitHub), poi scrive js/punct-ie-<anno>.js
(window.TB_PUNCT, stessa forma di js/punct-2026.js, cc = 'ie'), js/punct-ie-<anno>-stops.js e i CSV data/irish-train-punctuality-<anno>-*.csv.
Nomi e posizioni delle stazioni: getAllStationsXML di Irish Rail (salvato in <cartella>/stations.xml).
Regole (metodo comune): arrivi alle fermate (tipo S) e al capolinea (D), non l'origine né i punti di passaggio (T); ritardo = arrivo reale -
arrivo previsto, al secondo; puntuale = meno di 180 s, seconda cifra meno di 5 minuti. Fermate soppresse (tipo C) contate a parte e fuori
dalla puntualità. Solo le stazioni della Repubblica: le fermate in Irlanda del Nord (Enterprise) sono escluse con le contee di js/punct-ie-geo.js.
Linea = categoria (DART = codici E, Enterprise = Dublino-Belfast, Intercity = codici A, Commuter = gli altri) + coppia di capolinea senza verso."""
import collections, csv, datetime as dt, glob, gzip, json, os, pickle, re, sys, urllib.request
from multiprocessing import Pool

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
BINS = 60   # istogramma: passi di 30 s da -5 a +25 minuti
LONG = {'Intercity', 'Enterprise'}
UA = {'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch; info@railpulse.ch)'}


def secs(t):
    h, m, s = t.split(':'); return int(h) * 3600 + int(m) * 60 + int(s)


def stations(src):
    p = os.path.join(src, 'stations.xml')
    if not os.path.exists(p):
        req = urllib.request.Request('https://api.irishrail.ie/realtime/realtime.asmx/getAllStationsXML', headers=UA)
        with urllib.request.urlopen(req, timeout=60) as r: open(p, 'wb').write(r.read())
    x = open(p, encoding='utf-8').read(); out = {}
    for b in x.split('<objStation>')[1:]:
        g = lambda k: (re.search('<%s>([^<]*)' % k, b) or [None, ''])[1].strip()
        try: out[g('StationCode')] = [g('StationDesc'), round(float(g('StationLatitude')), 4), round(float(g('StationLongitude')), 4)]
        except ValueError: pass
    return out


def inside(poly, x, y):
    c = False
    for i in range(len(poly)):
        x1, y1 = poly[i - 1]; x2, y2 = poly[i]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1: c = not c
    return c


def republic(names):
    """Codici delle stazioni dentro le contee della Repubblica (le altre, Irlanda del Nord, fuori)."""
    g = open(os.path.join(ROOT, 'js', 'punct-ie-geo.js'), encoding='utf-8').read()
    G = json.loads(g[g.index('window.TB_GEO = ') + 16:g.rindex(';')])
    out = {}
    for k, (nm, la, lo) in names.items():
        for c in G['cantons']:
            if any(inside(p[0], lo, la) for p in c['polys']): out[k] = c['name']; break
    return out


def cat(code, a, b):
    if code[0] == 'E': return 'DART'
    if code[0] == 'A': return 'Enterprise' if 'Belfast' in (a, b) else 'Intercity'
    return 'Commuter'


def month(job):
    src, ym, files, names, rep = job
    A = collections.defaultdict(lambda: [0, 0, 0, 0]); S = collections.defaultdict(lambda: [0, 0, 0, 0])
    D = collections.defaultdict(lambda: [0, 0]); Hh = collections.defaultdict(lambda: [0, 0]); LH = collections.defaultdict(lambda: [0, 0])
    R = collections.defaultdict(int); SEQ = collections.defaultdict(lambda: [0, 0]); LN = {}; HG = [0] * (BINS + 2)
    sched = canc = n = 0
    for f in files:
        day = os.path.basename(f)[:8]; day = day[:4] + '-' + day[4:6] + '-' + day[6:]
        we = dt.date.fromisoformat(day).weekday() >= 5
        for code, org, dst, st in json.load(gzip.open(f, 'rt', encoding='utf-8')):
            if len(st) < 2: continue
            k = cat(code, org, dst); a, b = sorted((org, dst)); lid = k + '|' + a + '|' + b
            di = org + '>' + dst; LN[lid] = k; R[(lid, di)] += 1
            idx = 0
            for i, s in enumerate(st):
                loc, ty, sa, aa = s[0], s[1], s[2], s[3]
                if ty in ('O', 'S', 'D') or (ty == 'C' and loc in names): idx += 1
                if i == 0 or ty == 'O' or ty == 'T': continue
                if loc in names and loc not in rep: continue   # Irlanda del Nord
                if ty == 'C':
                    if loc in names: sched += 1; canc += 1
                    continue
                if ty not in ('S', 'D') or not sa or sa == '00:00:00': continue
                sched += 1
                if not aa: continue
                d = secs(aa) - secs(sa)
                if d < -43200: d += 86400
                elif d > 43200: d -= 86400
                if d < -3600 or d > 6 * 3600: continue
                n += 1
                o3 = 1 if d < 180 else 0; o5 = 1 if d < 300 else 0; dl = d if d > 0 else 0
                x = S[loc]; x[0] += 1; x[1] += o3; x[2] += o5; x[3] += dl
                x = D[day]; x[0] += 1; x[1] += o3
                h = int(sa[:2]) % 24
                x = Hh[(h, we)]; x[0] += 1; x[1] += o3
                bb = (d + 300) // 30; HG[0 if bb < 0 else BINS + 1 if bb >= BINS else bb + 1] += 1
                x = A[(lid, di, loc)]; x[0] += 1; x[1] += o3; x[2] += o5; x[3] += dl
                q = SEQ[(lid, di, loc)]; q[0] += idx; q[1] += 1
                if not we: x = LH[(lid, h)]; x[0] += 1; x[1] += o3
    print(ym, n, 'arrivi misurati su', sched, '| soppressi', canc, flush=True)
    q = dict(A=dict(A), S=dict(S), D=dict(D), H=dict(Hh), LH=dict(LH), R=dict(R), SEQ=dict(SEQ), LN=LN, HG=HG, sched=sched, canc=canc)
    out = os.path.join(src, 'cube', 'c%s.pkl' % ym)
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
    NAMES = stations(src); REP = republic(NAMES)
    print('stazioni', len(NAMES), 'nella Repubblica', len(REP))
    # mesi interi: tutti i giorni del mese scaricati
    byym = collections.defaultdict(list)
    for f in sorted(glob.glob(os.path.join(src, 'days', '20??????.json.gz'))):
        if int(os.path.basename(f)[:4]) <= Y: byym[os.path.basename(f)[:6]].append(f)
    import calendar
    have = lambda ym: os.path.exists(os.path.join(src, 'cube', 'c%s.pkl' % ym))
    allfull = sorted(ym for ym, fs in byym.items() if len(fs) == calendar.monthrange(int(ym[:4]), int(ym[4:]))[1])
    jobs = [(src, ym, byym[ym], NAMES, REP) for ym in allfull if not have(ym)]
    # mesi utilizzabili: riassunto già fatto (sul lavoro di GitHub i giorni dei mesi vecchi non ci sono più) o giorni tutti presenti
    full = sorted({ym for ym in allfull if ym[:4] == str(Y)} | {'%d%02d' % (Y, m) for m in range(1, 13) if have('%d%02d' % (Y, m))})
    if jobs:
        with Pool(J) as p: p.map(month, jobs)
    cur = [ym for ym in full if ym[4:] == '%02d' % (full.index(ym) + 1)]   # di fila da gennaio
    if not cur: sys.exit('nessun mese intero per il ' + str(Y))
    parts = [pickle.load(open(os.path.join(src, 'cube', 'c%s.pkl' % ym), 'rb')) for ym in cur]
    A, S, D, Hh, LH, R, SEQ, LN = {}, {}, {}, {}, {}, {}, {}, {}; HG = [0] * (BINS + 2); sched = canc = 0
    for q in parts:
        add(A, q['A'], 4); add(S, q['S'], 4); add(D, q['D'], 2); add(Hh, q['H'], 2); add(LH, q['LH'], 2); add(SEQ, q['SEQ'], 2); LN.update(q['LN'])
        for k, v in q['R'].items(): R[k] = R.get(k, 0) + v
        for i, v in enumerate(q['HG']): HG[i] += v
        sched += q['sched']; canc += q['canc']
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    nm = lambda st: (NAMES.get(st) or [st])[0]
    T = [sum(v[i] for v in S.values()) for i in range(4)]
    lns = collections.defaultdict(lambda: [0, 0, 0, 0]); dirs = collections.defaultdict(dict)
    for (lid, di, st), v in A.items():
        x = lns[lid]
        for i in range(4): x[i] += v[i]
        dirs[lid].setdefault(di, {})[st] = v
    lines, lstops = [], []
    for lid, v in sorted(lns.items(), key=lambda kv: kv[1][1] / kv[1][0]):
        if v[0] < 10000: continue
        k, a, b = lid.split('|')
        dd = sorted(dirs[lid].items(), key=lambda kv: -R.get((lid, kv[0]), 0))
        lines.append(['Irish Rail', k, a, b, v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(v[3] / v[0]), 'l' if k in LONG else 'r', [pc(v[1], v[0])]])
        out = []
        for di, pts in dd[:2]:
            order = sorted(pts, key=lambda st: SEQ[(lid, di, st)][0] / SEQ[(lid, di, st)][1])
            rows = [[nm(st), pts[st][0], pc(pts[st][1], pts[st][0])] for st in order if pts[st][0] >= 300]
            if len(rows) >= 3: out.append([di.split('>')[1], R.get((lid, di), 0), rows])
        tot = sum(x[0] for (l2, h), x in LH.items() if l2 == lid)
        hours = [[h, pc(x[1], x[0])] for (l2, h), x in sorted(LH.items(), key=lambda kv: kv[0][1]) if l2 == lid and x[0] >= max(300, tot / 60)]
        lstops.append([out, hours])
    st = sorted((s for s, v in S.items() if v[0] >= 1500 and s in REP), key=lambda s: -S[s][0])
    stns = [[nm(s), S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0]), NAMES[s][1], NAMES[s][2], [pc(S[s][1], S[s][0])]] for s in st]
    days = sorted(D); cal = sorted([d, pc(v[1], v[0])] for d, v in D.items()); dl = sorted(cal, key=lambda r: r[1])
    wd = [[0, 0], [0, 0]]
    for d, v in D.items():
        kk = 1 if dt.date.fromisoformat(d).weekday() >= 5 else 0; wd[kk][0] += v[0]; wd[kk][1] += v[1]
    mm = collections.defaultdict(lambda: [0, 0])
    for d, v in D.items(): m = int(d[5:7]); mm[m][0] += v[0]; mm[m][1] += v[1]
    hh = collections.defaultdict(lambda: [0, 0])
    for (h, we), v in Hh.items():
        if not we: hh[h][0] += v[0]; hh[h][1] += v[1]
    months = [[m, pc(v[1], v[0])] for m, v in sorted(mm.items())]
    # anni passati INTERI (12 riassunti mensili): tabella degli anni sulle stazioni presenti in tutti gli anni, curva di tutti i mesi
    PAST = {}
    for y in range(2012, Y):
        yms = ['%d%02d' % (y, m) for m in range(1, 13)]
        if not all(have(ym) for ym in yms): continue
        g = PAST[y] = dict(S={}, sched=0, mon=[], ln={})
        for ym in yms:
            q = pickle.load(open(os.path.join(src, 'cube', 'c%s.pkl' % ym), 'rb'))
            add(g['S'], q['S'], 4); g['sched'] += q['sched'] - q['canc']
            for (lid, di, s), v in q['A'].items():
                x = g['ln'].setdefault(lid, [0, 0]); x[0] += v[0]; x[1] += v[1]
            g['mon'].append((int(ym), sum(v[0] for v in q['S'].values()), sum(v[1] for v in q['S'].values())))
    yy = sorted(PAST) + [Y]
    YS = {y: PAST[y]['S'] for y in PAST}; YS[Y] = S
    SCH = {y: PAST[y]['sched'] for y in PAST}; SCH[Y] = sched - canc
    panel = [s for s in S if s in REP and all(s in YS[y] and YS[y][s][0] >= 1500 for y in yy)]
    years = []
    for y in yy:
        t0 = sum(v[0] for s, v in YS[y].items() if s in REP); t1 = sum(v[1] for s, v in YS[y].items() if s in REP)
        n = sum(YS[y][s][0] for s in panel); l = sum(YS[y][s][1] for s in panel)
        years.append([y, pc(l, n), n, pc(t0, SCH[y]), pc(t1, t0), None])
    monthly = [[ym, pc(l, n)] for y in sorted(PAST) for ym, n, l in PAST[y]['mon'] if n] + [[Y * 100 + m, p] for m, p in months]
    for r in lines:   # storia della linea: stessa linea (tipo e capolinea), almeno 3000 arrivi nell'anno
        lid = r[1] + '|' + '|'.join(sorted((r[2], r[3])))
        r[9] = [(pc(PAST[y]['ln'][lid][1], PAST[y]['ln'][lid][0]) if PAST[y]['ln'].get(lid, [0])[0] >= 3000 else None) for y in sorted(PAST)] + r[9]
    for s, r in zip(st, stns):
        r[6] = [(pc(YS[y][s][1], YS[y][s][0]) if YS[y].get(s, [0])[0] >= 500 else None) for y in sorted(PAST)] + r[6]
    out = dict(cc='ie', y=Y, frm=days[0], to=days[-1], days=len(days), n=T[0], sched=sched - canc, runs=sum(R.values()),
               p3=pc(T[1], T[0]), p5=pc(T[2], T[0]), avg=round(T[3] / T[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
               canc=pc(canc, sched), months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > T[0] / 200],
               worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=[], hist={'r': HG}, lines=lines, stations=stns,
               yy=yy, years=years, panel=len(panel), monthly=monthly)
    HEAD = "// Generato da tools/ie_punct.py dallo storico dei treni dell'API di Irish Rail: non modificare a mano.\n"
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-ie-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-ie-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRC = 'Source: Irish Rail real-time API (train movements). Analysis: RailPulse, https://railpulse.ch/punctuality-ie-%d' % Y

    def wcsv(name, head, rows):
        with open(os.path.join(ROOT, 'data', 'irish-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + SRC + '. Period: %s to %s. On time = arrival less than 180 s after the timetable, stations in the Republic of Ireland.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
    wcsv('lines', ['rank_least_punctual', 'operator', 'line', 'from', 'to', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[:8] + ['intercity' if r[8] == 'l' else 'commuter/DART'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stns])
    wcsv('line-stops', ['line', 'from', 'to', 'towards', 'stop_order', 'stop', 'arrivals', 'on_time_3min_pct'],
         [[lines[i][1], lines[i][2], lines[i][3], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    if len(yy) > 1: wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'arrivals_fixed_stations', 'measured_pct', 'on_time_3min_pct_all'], [[y[0], y[1], y[2], y[3], y[4]] for y in years])
    print('anni (anno, tutte, insieme fisso, copertura)', [(y[0], y[4], y[1], y[3]) for y in years], 'insieme fisso', len(panel))
    print('arrivi', T[0], 'su', sched, 'soppressi', canc, out['canc'], '% | p3', out['p3'], 'p5', out['p5'], 'ritardo medio s', out['avg'], '| linee', len(lines), 'stazioni', len(stns))
    print('feriali/fine settimana', out['wk'], 'mesi', months)
    print('peggiori', [(r[1], r[2], r[3], r[4], r[5]) for r in lines[:8]]); print('migliori', [(r[1], r[2], r[3], r[5]) for r in lines[-5:]])
    print('stazioni', [(r[0], r[1], r[2]) for r in stns[:12]], 'giorni peggiori', dl[:6])
    for f in ('js/punct-ie-%d.js' % Y, 'js/punct-ie-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')


if __name__ == '__main__':
    main()
