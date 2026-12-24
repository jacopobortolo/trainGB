"""Finlandia: puntualità di un anno, linea per linea e stazione per stazione, dai file mensili di Digitraffic (Fintraffic, CC BY 4.0):
https://rata.digitraffic.fi/api/v1/trains/dumps/digitraffic-rata-trains-AAAA-MM-01.zip (18-27 MB l'uno, un JSON per giorno; elenco in .../dumps/list.html).
  python -I -X utf8 tools/fi_punct.py <cartella> [anno] [-j N]
Prepara <cartella>/cube/c<AAAAMM>.pkl per ogni mese pubblicato dal 2014 (scarica lo zip, lo riassume e lo CANCELLA), poi scrive
js/punct-fi-<anno>.js (window.TB_PUNCT, stessa forma di js/punct-2026.js, cc = 'fi'), js/punct-fi-<anno>-stops.js e i CSV
data/finnish-train-punctuality-<anno>-*.csv. Nomi e posizioni delle stazioni: metadati di Digitraffic (salvati in <cartella>/stations.json).
Regole: solo treni passeggeri (trainCategory Long-distance e Commuter); arrivi alle fermate commerciali (type ARRIVAL, commercialStop) con
l'ora reale (actualTime); ritardo = actualTime - scheduledTime in secondi. Puntuale = meno di 180 s (come la Svizzera); seconda cifra
«meno di 5 minuti» (la soglia di VR per la lunga percorrenza). Le fermate soppresse (cancelled) non contano, ma si contano a parte.
Linea: i treni locali con la loro lettera (A, K, R, M…; fuori la V, che raccoglie corse diverse); gli altri per tipo (IC, S = Pendolino, PYO =
notte, H, HDM, MV = regionali) e coppia di capolinea, senza verso."""
import collections, csv, datetime as dt, glob, json, os, pickle, sys, urllib.request, zipfile
from multiprocessing import Pool

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
BINS = 60   # istogramma: passi di 30 s da -5 a +25 minuti
URL = 'https://rata.digitraffic.fi/api/v1/trains/dumps/digitraffic-rata-trains-%s-%s-01.zip'
UA = {'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch)', 'Digitraffic-User': 'railpulse'}
LONG = {'IC', 'S', 'PYO', 'IC2', 'P', 'AE', 'HSM'}


def ts(s):   # '2026-10-01T03:54:32.000Z' -> secondi UTC
    return dt.datetime(int(s[0:4]), int(s[5:7]), int(s[8:10]), int(s[11:13]), int(s[14:16]), int(s[17:19]), tzinfo=dt.timezone.utc).timestamp()


def last_sun(y, m):
    d = dt.date(y, m, 31)
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)


def hel_hour(s):   # ora locale di Helsinki (UTC+2, +3 da fine marzo a fine ottobre, cambio all'01:00 UTC)
    t = dt.datetime(int(s[0:4]), int(s[5:7]), int(s[8:10]), int(s[11:13]), int(s[14:16]))
    a = dt.datetime.combine(last_sun(t.year, 3), dt.time(1)); b = dt.datetime.combine(last_sun(t.year, 10), dt.time(1))
    return (t.hour + (3 if a <= t < b else 2)) % 24


def line_of(x, first, last):
    c = x.get('commuterLineID') or ''
    if c:
        return None if c == 'V' else (c, c)
    t = x['trainType']
    a, b = sorted((first, last))
    return (t + '|' + a + '|' + b, t)


def month(path):
    A = collections.defaultdict(lambda: [0, 0, 0, 0])      # (id linea, verso, stazione) -> [arrivi, <3 min, <5 min, secondi di ritardo]
    S = collections.defaultdict(lambda: [0, 0, 0, 0])      # stazione
    D = collections.defaultdict(lambda: [0, 0])            # giorno
    Hh = collections.defaultdict(lambda: [0, 0])           # (ora, fine settimana)
    LH = collections.defaultdict(lambda: [0, 0])           # (id linea, ora) nei giorni feriali
    R = collections.defaultdict(int)                       # (id linea, verso) -> corse
    SEQ = collections.defaultdict(lambda: [0, 0])          # (id linea, verso, stazione) -> [somma delle posizioni, n]
    LN = {}                                                # id linea -> sigla
    HG = [0] * (BINS + 2)
    sched = canc = n = 0
    z = zipfile.ZipFile(path)
    # solo le stazioni della Finlandia (metodo comune dal 3.12.2026): fuori Haaparanta e le altre stazioni estere dei metadati
    sj = os.path.join(os.path.dirname(path), 'stations.json')
    FOREIGN = {x['stationShortCode'] for x in json.load(open(sj, encoding='utf-8')) if x.get('countryCode') not in (None, 'FI')} if os.path.exists(sj) else set()
    for name in sorted(z.namelist()):
        day = name[:10]
        we = dt.date.fromisoformat(day).weekday() >= 5
        for x in json.loads(z.read(name)):
            if x.get('trainCategory') not in ('Long-distance', 'Commuter'): continue
            rows = [r for r in x.get('timeTableRows', []) if r.get('commercialStop') and r.get('trainStopping', True)]
            if len(rows) < 2: continue
            ln = line_of(x, rows[0]['stationShortCode'], rows[-1]['stationShortCode'])
            di = rows[0]['stationShortCode'] + '>' + rows[-1]['stationShortCode']
            if ln: LN[ln[0]] = ln[1]; R[(ln[0], di)] += 1
            idx = 0; seen = None
            for r in rows:
                st = r['stationShortCode']
                if st != seen: idx += 1; seen = st
                if r['type'] != 'ARRIVAL' or st in FOREIGN: continue
                sched += 1
                if r.get('cancelled'): canc += 1; continue
                if not r.get('actualTime'): continue
                d = int(ts(r['actualTime']) - ts(r['scheduledTime']))
                if d < -3600 or d > 6 * 3600: continue
                n += 1
                o3 = 1 if d < 180 else 0; o5 = 1 if d < 300 else 0; dl = d if d > 0 else 0
                a = S[st]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += dl
                a = D[day]; a[0] += 1; a[1] += o3
                h = hel_hour(r['scheduledTime'])
                a = Hh[(h, we)]; a[0] += 1; a[1] += o3
                b = (d + 300) // 30; HG[0 if b < 0 else BINS + 1 if b >= BINS else b + 1] += 1
                if ln:
                    a = A[(ln[0], di, st)]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += dl
                    q = SEQ[(ln[0], di, st)]; q[0] += idx; q[1] += 1
                    if not we: a = LH[(ln[0], h)]; a[0] += 1; a[1] += o3
    print(os.path.basename(path), n, 'arrivi misurati su', sched, '| soppressi', canc, flush=True)
    return dict(A=dict(A), S=dict(S), D=dict(D), H=dict(Hh), LH=dict(LH), R=dict(R), SEQ=dict(SEQ), LN=LN, HG=HG, sched=sched, canc=canc)


def cube(job):
    src, ym = job
    out = os.path.join(src, 'cube', 'c%s.pkl' % ym)
    if os.path.exists(out): return out
    f = os.path.join(src, 'm%s.zip' % ym)
    try:
        for k in range(3):
            try:
                req = urllib.request.Request(URL % (ym[:4], ym[4:]), headers=UA)
                with urllib.request.urlopen(req, timeout=600) as r, open(f + '.dl', 'wb') as w:
                    while True:
                        b = r.read(1 << 22)
                        if not b: break
                        w.write(b)
                os.replace(f + '.dl', f)
                break
            except Exception as e:
                print(ym, 'scaricamento fallito', k + 1, e, flush=True)
                if k == 2: return None
        q = month(f)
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


def stations(src):
    p = os.path.join(src, 'stations.json')
    if not os.path.exists(p):
        import gzip
        req = urllib.request.Request('https://rata.digitraffic.fi/api/v1/metadata/stations', headers=dict(UA, **{'Accept-Encoding': 'gzip'}))
        with urllib.request.urlopen(req, timeout=60) as r:
            b = r.read(); open(p, 'wb').write(gzip.decompress(b) if r.headers.get('Content-Encoding') == 'gzip' else b)
    out = {}
    for s in json.load(open(p, encoding='utf-8')):
        nm = s['stationName'].replace('_', ' ')   # i metadati scrivono «Pietari_(Finljandski)», «Moskova_(Leningradski)»: a schermo senza trattino basso
        if nm.endswith(' asema'): nm = nm[:-6]
        out[s['stationShortCode']] = [nm, round(s.get('latitude') or 0, 4), round(s.get('longitude') or 0, 4)]
    return out


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    src = a[0]; Y = int(a[1]) if len(a) > 1 else 2026
    J = int(sys.argv[sys.argv.index('-j') + 1]) if '-j' in sys.argv else 4
    if '-j' in sys.argv: a = [x for x in a if x != str(J)]
    NAMES = stations(src)
    now = dt.date.today()
    yms = ['%d%02d' % (y, m) for y in range(2014, Y + 1) for m in range(1, 13) if dt.date(y, m, 1) < dt.date(now.year, now.month, 1)]
    with Pool(J) as p: outs = dict(zip(yms, p.map(cube, [(src, ym) for ym in yms])))
    cur = [ym for ym in yms if ym[:4] == str(Y) and outs.get(ym)]
    if not cur: sys.exit('nessun mese per il ' + str(Y))
    parts = [pickle.load(open(outs[ym], 'rb')) for ym in cur]
    A, S, D, Hh, LH, R, SEQ, LN = {}, {}, {}, {}, {}, {}, {}, {}; HG = [0] * (BINS + 2); sched = canc = 0
    for q in parts:
        add(A, q['A'], 4); add(S, q['S'], 4); add(D, q['D'], 2); add(Hh, q['H'], 2); add(LH, q['LH'], 2); add(SEQ, q['SEQ'], 2); LN.update(q['LN'])
        for k, v in q['R'].items(): R[k] = R.get(k, 0) + v
        for i, v in enumerate(q['HG']): HG[i] += v
        sched += q['sched']; canc += q['canc']
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    nm = lambda st: (NAMES.get(st) or [st])[0]
    T = [sum(v[i] for v in S.values()) for i in range(4)]
    # linee
    lns = collections.defaultdict(lambda: [0, 0, 0, 0]); dirs = collections.defaultdict(dict)
    for (lid, di, st), v in A.items():
        x = lns[lid]
        for i in range(4): x[i] += v[i]
        dirs[lid].setdefault(di, {})[st] = v
    lines, lstops, lids = [], [], []
    for lid, v in sorted(lns.items(), key=lambda kv: kv[1][1] / kv[1][0]):
        if v[0] < 10000: continue
        dd = sorted(dirs[lid].items(), key=lambda kv: -R.get((lid, kv[0]), 0))
        top = dd[0][0].split('>')
        a, b = nm(top[0]), nm(top[1])
        if top[0] == top[1]:   # linea a cerchio (P, I: Helsinki → aeroporto → Helsinki): il secondo nome è la fermata a metà giro
            pts = dirs[lid][dd[0][0]]; order = sorted(pts, key=lambda s: SEQ[(lid, dd[0][0], s)][0] / SEQ[(lid, dd[0][0], s)][1])
            b = nm(order[len(order) // 2])
        rel = LN[lid]
        kind = 'l' if rel in LONG else 'r'
        rel = {'S': 'Pendolino'}.get(rel, rel)   # S = Pendolino: chiamato col suo nome, la lettera si confonde con le S-Bahn
        lines.append(['VR', rel, a, b, v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(v[3] / v[0]), kind, [pc(v[1], v[0])]]); lids.append(lid)
        out = []; used = set()
        for di, pts in dd:   # i due versi principali (per le linee a cerchio, come P e I, anche lo stesso capolinea)
            if len(out) == 2: break
            if di in used: continue
            used.add(di)
            order = sorted(pts, key=lambda st: SEQ[(lid, di, st)][0] / SEQ[(lid, di, st)][1])
            rows = [[nm(st), pts[st][0], pc(pts[st][1], pts[st][0])] for st in order if pts[st][0] >= 300]
            if len(rows) >= 3: out.append([nm(di.split('>')[1]), R.get((lid, di), 0), rows])
        tot = sum(x[0] for (l2, h), x in LH.items() if l2 == lid)
        hours = [[h, pc(x[1], x[0])] for (l2, h), x in sorted(LH.items(), key=lambda kv: kv[0][1]) if l2 == lid and x[0] >= max(300, tot / 60)]
        lstops.append([out, hours])
    # stazioni
    st = sorted((s for s, v in S.items() if v[0] >= 1500 and s in NAMES and NAMES[s][1]), key=lambda s: -S[s][0])
    stns = [[nm(s), S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0]), NAMES[s][1], NAMES[s][2], [pc(S[s][1], S[s][0])]] for s in st]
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
    # ---- anni passati, dai cubi mensili. Anni INTERI; l'anno in corso fino all'ultimo mese pubblicato.
    PAST = {}
    for ym in yms:
        y = int(ym[:4])
        if y >= Y or not outs.get(ym): continue
        q = pickle.load(open(outs[ym], 'rb')); g = PAST.setdefault(y, dict(S={}, ln={}, stops=collections.defaultdict(set), mon=[], sched=0))
        add(g['S'], q['S'], 4); g['sched'] += q['sched'] - q['canc']
        for (lid, di, s), v in q['A'].items():
            x = g['ln'].setdefault(lid, [0, 0])
            x[0] += v[0]; x[1] += v[1]
            if v[0] >= 50: g['stops'][lid].add(s)
        g['mon'].append((ym, sum(v[0] for v in q['S'].values()), sum(v[1] for v in q['S'].values())))
    # anni interi con l'ora reale per (quasi) tutti gli arrivi: nel 2014 i file dei primi mesi sono vuoti o quasi
    full = [y for y in sorted(PAST) if len(PAST[y]['mon']) == 12 and all(m[1] for m in PAST[y]['mon']) and sum(m[1] for m in PAST[y]['mon']) >= .8 * PAST[y]['sched']]
    yy = full + [Y]
    YS = {y: PAST[y]['S'] for y in full}; YS[Y] = S
    SCH = {y: PAST[y]['sched'] for y in full}; SCH[Y] = sched - canc
    tot = lambda Sx: [sum(v[i] for v in Sx.values()) for i in range(2)]
    panel = [s for s in S if all(s in YS[y] and YS[y][s][0] >= 2000 for y in yy)]
    years = []
    for y in yy:
        t = tot(YS[y]); n = sum(YS[y][s][0] for s in panel); l = sum(YS[y][s][1] for s in panel)
        years.append([y, pc(l, n), n, pc(t[0], SCH[y]), pc(t[1], t[0]), None])
    monthly = [[int(ym), pc(l, n)] for y in full for ym, n, l in PAST[y]['mon'] if n] + [[Y * 100 + m, p] for m, p in months]
    mine = {lid: set(s for (l2, di, s), v in A.items() if l2 == lid and v[0] >= 50) for lid in lns}

    def ln_hist(lid, cur):   # stessa linea E almeno il 60 % di fermate in comune: altrimenti vuoto
        out = []
        for y in yy:
            if y == Y: out.append(cur); continue
            g = PAST[y]; v = g['ln'].get(lid); o = g['stops'].get(lid, set()); m2 = mine[lid]
            j = len(m2 & o) / len(m2 | o) if (m2 | o) else 0
            out.append(pc(v[1], v[0]) if v and v[0] >= 8000 and j >= .6 else None)
        return out
    for lid, r in zip(lids, lines): r[9] = ln_hist(lid, r[5])
    for s, r in zip(st, stns):
        r[6] = [pc(YS[y][s][1], YS[y][s][0]) if s in YS[y] and YS[y][s][0] >= 2000 else None for y in yy]
    print('anni interi', full, '| insieme fisso', len(panel), 'stazioni')
    print('anni (anno, tutte, insieme fisso, copertura)', [(y[0], y[4], y[1], y[3]) for y in years])
    out = dict(cc='fi', y=Y, frm=days[0], to=days[-1], days=len(days), n=T[0], sched=sched - canc, runs=sum(R.values()),
               p3=pc(T[1], T[0]), p5=pc(T[2], T[0]), avg=round(T[3] / T[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
               canc=pc(canc, sched), months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > T[0] / 200],
               worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=[], hist={'r': HG}, lines=lines, stations=stns,
               yy=yy, years=years, panel=len(panel), monthly=monthly)
    HEAD = '// Generato da tools/fi_punct.py dai file mensili dei treni di Digitraffic (Fintraffic, CC BY 4.0): non modificare a mano.\n'
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-fi-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-fi-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRC = 'Source: Digitraffic, Fintraffic (train data, CC BY 4.0). Analysis: RailPulse, https://railpulse.ch/punctuality-fi-%d' % Y

    def wcsv(name, head, rows):
        with open(os.path.join(ROOT, 'data', 'finnish-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + SRC + '. Period: %s to %s. On time = arrival less than 180 s after the timetable, passenger trains, commercial stops.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
    wcsv('lines', ['rank_least_punctual', 'operator', 'line', 'from', 'to', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[:8] + ['long-distance' if r[8] == 'l' else 'commuter/regional'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stns])
    wcsv('line-stops', ['line', 'from', 'to', 'towards', 'stop_order', 'stop', 'arrivals', 'on_time_3min_pct'],
         [[lines[i][1], lines[i][2], lines[i][3], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'arrivals_fixed_stations', 'measured_pct', 'on_time_3min_pct_all'], [[y[0], y[1], y[2], y[3], y[4]] for y in years])
    print('arrivi', T[0], 'su', sched, 'soppressi', canc, out['canc'], '% | p3', out['p3'], 'p5', out['p5'], 'ritardo medio s', out['avg'], '| linee', len(lines), 'stazioni', len(stns))
    print('feriali/fine settimana', out['wk'], 'mesi', months)
    print('peggiori', [(r[1], r[2], r[3], r[4], r[5]) for r in lines[:8]]); print('migliori', [(r[1], r[2], r[3], r[5]) for r in lines[-5:]])
    print('stazioni', [(r[0], r[1], r[2]) for r in stns[:10]], 'giorni peggiori', dl[:5])
    for f in ('js/punct-fi-%d.js' % Y, 'js/punct-fi-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')


if __name__ == '__main__':
    main()
