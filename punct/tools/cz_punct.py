"""Repubblica Ceca: puntualità di un anno, linea per linea e stazione per stazione, dallo storico di RtView/JrUtil di David Koňařík
(https://rt.jr.ggu.cz, dati raccolti dall'informazione in tempo reale dei treni cechi; «nessuna restrizione d'uso»; permesso scritto
dell'autore del 4.12.2026, citare lui e RtView/JrUtil con un link). NON ufficiale.
  python -I -X utf8 tools/cz_punct.py <cartella> [anno] [-j N]
<cartella>/days/<AAAAMMGG>.csv.gz = un giorno di tutti i treni (tools/cz_hist.py scarica quelli che mancano: qui si chiama da solo);
<cartella>/stops.csv = elenco delle fermate di RtView (/api/stops). Prepara <cartella>/cube/c<AAAAMM>.pkl per ogni mese intero, poi scrive
js/punct-cz-<anno>.js (window.TB_PUNCT, stessa forma di js/punct-2026.js, cc = 'cz'), js/punct-cz-<anno>-stops.js e i CSV
data/czech-train-punctuality-<anno>-*.csv.
Regole (metodo comune delle pagine di puntualità): arrivo a ogni fermata dove il treno si ferma (stopped = t), non l'origine; solo le
stazioni della Repubblica Ceca (posizione dentro i confini di js/punct-cz-geo.js); misurato = c'è l'ora reale (arrivedat); ritardo in
minuti interi (i dati sono al minuto): puntuale = meno di 3 minuti (0, 1, 2), seconda cifra meno di 5; ritardi oltre 6 ore e anticipi
oltre un'ora scartati; fuori gli autobus sostitutivi («nahradni-doprava»). Soppressioni: non nei dati.
Stazione: le fermate di RtView hanno nomi abbreviati e il codice cambia nel tempo («SR70», dal 6.2026 un altro): nome e posizione
vengono dalla stazione di js/cz-stations.js più vicina entro 400 m, altrimenti restano quelli di RtView.
Linea: categoria (Os, Sp, R, Ex, EC, IC, rj, RJ, LE…) + coppia di capolinea senza verso (i treni cechi non hanno un numero di linea nei dati).
Buchi nei dati (misurati il 4.12.2026): fino a novembre 2023 la colonna «stopped» è vuota (non si sa se il treno si ferma o passa soltanto;
contare tutte le stazioni o le sole soste previste dà numeri 3-8 punti diversi), quindi si usano solo i giorni con la colonna, da dicembre 2023.
Un giorno con meno del 60 % delle righe di un giorno normale (SHORT) è incompleto e non si conta (ottobre 2024 metà, aprile 2026 metà,
maggio 2026 quasi tutto, ottobre e novembre 2026 alcuni giorni). Un mese con meno di 15 giorni validi non compare (out['gaps'])."""
import calendar, collections, csv, datetime as dt, glob, gzip, io, json, math, os, pickle, re, subprocess, sys
from multiprocessing import Pool

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SHORT = 100000   # righe: un giorno normale ne ha ~160'000-180'000
LONG = {'EC', 'IC', 'EN', 'NJ', 'rj', 'RJ', 'RJX', 'LE', 'Ex', 'SC', 'ES', 'Rx', 'R', 'AEx', 'TLX', 'railjet'}
P = lambda s: dt.datetime(int(s[0:4]), int(s[5:7]), int(s[8:10]), int(s[11:13]), int(s[14:16]))


def geo():
    t = open(os.path.join(ROOT, 'js', 'punct-cz-geo.js'), encoding='utf-8').read()
    G = json.loads(t[t.index('{'):t.rindex(';')])
    return [r for c in G['cantons'] for p in c['polys'] for r in p[:1]]


def inside(lo, la, rings):
    for r in rings:
        c = False; j = len(r) - 1
        for i in range(len(r)):
            xi, yi = r[i]; xj, yj = r[j]
            if (yi > la) != (yj > la) and lo < (xj - xi) * (la - yi) / (yj - yi) + xi: c = not c
            j = i
        if c: return True
    return False


def feed_names(cc):
    """Nomi del feed delle righe che l'elenco chiama col nome unico (js/st-raw.js, «paese:codice|nome del feed», dal 22.12.2026). Queste pagine tengono
    i nomi di prima: così nomi delle stazioni, abbinamento per nome e indirizzi delle linee non cambiano quando un elenco viene rinominato."""
    try: t = open(os.path.join(ROOT, 'js', 'st-raw.js'), encoding='utf-8').read()
    except OSError: return {}
    m = re.search(r'TB_STRAW = "((?:[^"\\]|\\.)*)"', t)
    out = {}
    for ln in (json.loads('"' + m.group(1) + '"').split('\n') if m else []):
        k, _, n = ln.partition('|')
        if k.startswith(cc + ':'): out[k[len(cc) + 1:]] = n
    return out


def stations(src):
    """id RtView -> [chiave, nome, lat, lon, in Cechia]."""
    t = open(os.path.join(ROOT, 'js', 'cz-stations.js'), encoding='utf-8').read().replace('\\n', '\n')
    F = feed_names('cz')
    OUR = [(m.group(1), F.get('CZ:' + m.group(1), m.group(2)), float(m.group(3)), float(m.group(4))) for m in re.finditer(r'CZ:(\d+)\|([^|\n]+)\|(-?[\d.]+)\|(-?[\d.]+)', t)]
    grid = collections.defaultdict(list)
    for o in OUR: grid[(int(o[2] * 50), int(o[3] * 30))].append(o)
    rings = geo(); out = {}
    for r in csv.DictReader(open(os.path.join(src, 'stops.csv'), encoding='utf-8')):
        try: la, lo = float(r['lat']), float(r['lon'])
        except ValueError: continue
        prev = out.get(r['id'])
        if prev and prev[5] >= r['validdaterange']: continue   # la riga più recente vale
        best, bd = None, 0.4
        gx, gy = int(la * 50), int(lo * 30)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for o in grid.get((gx + dx, gy + dy), ()):
                    d = math.hypot((o[2] - la) * 111.2, (o[3] - lo) * 111.2 * math.cos(math.radians(la)))
                    if d < bd: best, bd = o, d
        if best: out[r['id']] = ['CZ:' + best[0], best[1], best[2], best[3], None, r['validdaterange']]
        else: out[r['id']] = [r['id'], r['name'], la, lo, None, r['validdaterange']]
    for v in out.values(): v[4] = inside(v[3], v[2], rings)
    return out


def month(job):
    src, ym, ST = job
    out = os.path.join(src, 'cube', 'c%s.pkl' % ym)
    if os.path.exists(out): return out
    A = collections.defaultdict(lambda: [0, 0, 0, 0])      # (id linea, verso, stazione) -> [arrivi, <3 min, <5 min, minuti di ritardo positivi]
    S = collections.defaultdict(lambda: [0, 0, 0, 0])
    D = collections.defaultdict(lambda: [0, 0]); Hh = collections.defaultdict(lambda: [0, 0]); LH = collections.defaultdict(lambda: [0, 0])
    R = collections.defaultdict(int); SEQ = collections.defaultdict(lambda: [0, 0]); LN = {}; NM = {}
    sched = 0; nday = 0; short = 0; noflag = 0
    for f in sorted(glob.glob(os.path.join(src, 'days', ym + '??.csv.gz'))):
        trips = collections.defaultdict(list); rows_n = 0; flag = 0
        for r in csv.reader(io.TextIOWrapper(gzip.open(f), encoding='utf-8')):
            if r[0] == 'tripid' or len(r) < 10: continue
            rows_n += 1
            if r[9]: flag += 1
            if 'nahradni' in r[0] or r[9] != 't': continue
            trips[(r[0], r[1])].append(r)
        if rows_n < SHORT: short += 1; continue
        if flag < rows_n / 2: noflag += 1; continue
        nday += 1
        for (tid, day), rows in trips.items():
            rows.sort(key=lambda r: int(r[3]))
            rows = [r for r in rows if r[2] in ST]
            if len(rows) < 2: continue
            cat = tid.split('-')[2]
            first, last = ST[rows[0][2]][0], ST[rows[-1][2]][0]
            a, b = sorted((first, last)); lid = cat + '|' + a + '|' + b; di = first + '>' + last
            LN[lid] = cat; R[(lid, di)] += 1
            NM.setdefault(first, ST[rows[0][2]][1]); NM.setdefault(last, ST[rows[-1][2]][1])
            we = dt.date.fromisoformat(day).weekday() >= 5
            for idx, r in enumerate(rows[1:], 2):
                s = ST[r[2]]
                if not s[4] or not r[6]: continue
                sched += 1
                if not r[5]: continue
                d = int((P(r[5]) - P(r[6])).total_seconds())
                if d < -3600 or d > 6 * 3600: continue
                m = d // 60; o3 = 1 if m < 3 else 0; o5 = 1 if m < 5 else 0; dl = m if m > 0 else 0
                k = s[0]; NM.setdefault(k, s[1])
                x = S[k]; x[0] += 1; x[1] += o3; x[2] += o5; x[3] += dl
                x = D[day]; x[0] += 1; x[1] += o3
                h = int(r[6][11:13])
                x = Hh[(h, we)]; x[0] += 1; x[1] += o3
                x = A[(lid, di, k)]; x[0] += 1; x[1] += o3; x[2] += o5; x[3] += dl
                q = SEQ[(lid, di, k)]; q[0] += idx; q[1] += 1
                if not we: x = LH[(lid, h)]; x[0] += 1; x[1] += o3
    q = dict(A=dict(A), S=dict(S), D=dict(D), H=dict(Hh), LH=dict(LH), R=dict(R), SEQ=dict(SEQ), LN=LN, NM=NM, sched=sched, days=nday, short=short, noflag=noflag)
    n = sum(v[0] for v in S.values())
    print(ym, nday, 'giorni validi,', short, 'incompleti,', noflag, 'senza la colonna stopped,', n, 'arrivi misurati su', sched, flush=True)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out + '.part', 'wb') as w: pickle.dump(q, w)
    os.replace(out + '.part', out)
    return out


def add(dst, src, n):
    for k, v in src.items():
        a = dst.get(k)
        if a is None: dst[k] = list(v)
        else:
            for i in range(n): a[i] += v[i]


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    J = int(sys.argv[sys.argv.index('-j') + 1]) if '-j' in sys.argv else 4
    if '-j' in sys.argv: a = [x for x in a if x != str(J)]
    src = a[0]; Y = int(a[1]) if len(a) > 1 else 2026
    today = dt.date.today(); end = dt.date(today.year, today.month, 1) - dt.timedelta(days=1)
    # giorni che mancano fino alla fine dell'ultimo mese intero (una richiesta per giorno, come chiesto dall'autore)
    # solo dal mese dopo l'ultimo riassunto già fatto: sul lavoro di GitHub i giorni grezzi non ci sono, ci sono solo i riassunti (cube/)
    have = sorted(os.path.basename(f)[1:7] for f in glob.glob(os.path.join(src, 'cube', 'c??????.pkl')))
    first = '20210613'
    if have:
        y0, m0 = int(have[-1][:4]), int(have[-1][4:]); first = '%d%02d01' % (y0 + m0 // 12, m0 % 12 + 1)
    if first <= end.strftime('%Y%m%d'):
        subprocess.run([sys.executable, '-X', 'utf8', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cz_hist.py'), src, first, end.strftime('%Y%m%d')], check=False)
    ST = stations(src)
    yms = sorted({os.path.basename(f)[:6] for f in glob.glob(os.path.join(src, 'days', '*.csv.gz'))} | set(have))
    yms = [ym for ym in yms if dt.date(int(ym[:4]), int(ym[4:]), 1) <= end.replace(day=1)]
    def whole(ym):   # un mese nuovo si riassume solo con tutti i giorni scaricati (un giorno vuoto della fonte è comunque un file): mai un riassunto a metà per un errore di rete
        if ym in have: return True
        n = len(glob.glob(os.path.join(src, 'days', ym + '??.csv.gz'))); full = calendar.monthrange(int(ym[:4]), int(ym[4:]))[1]
        if n < full: print('mese %s: scaricati %d giorni su %d, riassunto rimandato al giro dopo' % (ym, n, full), flush=True)
        return n >= full or ym == '202106'
    yms = [ym for ym in yms if whole(ym)]
    with Pool(J) as p: outs = dict(zip(yms, p.map(month, [(src, ym, ST) for ym in yms])))
    DAYS = {ym: pickle.load(open(outs[ym], 'rb'))['days'] for ym in yms}
    cur = [ym for ym in yms if ym[:4] == str(Y) and DAYS[ym] >= 15]
    gaps = [int(ym[4:]) for ym in yms if ym[:4] == str(Y) and DAYS[ym] < 15]
    if not cur: sys.exit('nessun mese per il %d' % Y)
    A, S, D, Hh, LH, R, SEQ, LN, NM = {}, {}, {}, {}, {}, {}, {}, {}, {}; sched = 0
    for ym in cur:
        q = pickle.load(open(outs[ym], 'rb'))
        add(A, q['A'], 4); add(S, q['S'], 4); add(D, q['D'], 2); add(Hh, q['H'], 2); add(LH, q['LH'], 2); add(SEQ, q['SEQ'], 2); LN.update(q['LN'])
        for k, v in q['NM'].items(): NM.setdefault(k, v)
        for k, v in q['R'].items(): R[k] = R.get(k, 0) + v
        sched += q['sched']
    POS = {v[0]: (v[2], v[3]) for v in ST.values() if v[4]}
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    def nm(k):   # nomi di RtView rimasti senza stazione nostra: abbreviazioni dell'orario ceco sciolte («z» = zastávka, «st.hr.» = confine di Stato)
        n = NM.get(k, k)
        if not k.startswith('CZ:'):
            n = re.sub(r' st\.hr\.$', '', n); n = re.sub(r' z$', ' zastávka', n); n = re.sub(r' nz$', '', n)
        return n
    T = [sum(v[i] for v in S.values()) for i in range(4)]
    lns = collections.defaultdict(lambda: [0, 0, 0, 0]); dirs = collections.defaultdict(dict)
    for (lid, di, st), v in A.items():
        x = lns[lid]
        for i in range(4): x[i] += v[i]
        dirs[lid].setdefault(di, {})[st] = v
    lines, lstops, lids = [], [], []
    for lid, v in sorted(lns.items(), key=lambda kv: kv[1][1] / kv[1][0]):
        if v[0] < 10000: continue
        _, x, y = lid.split('|')
        if x == y: continue   # giri che tornano al punto di partenza (pochi): non sono una linea
        dd = sorted(dirs[lid].items(), key=lambda kv: -R.get((lid, kv[0]), 0))
        top = dd[0][0].split('>')
        rel = LN[lid]; kind = 'l' if rel in LONG else 'r'
        lines.append(['', rel, nm(top[0]), nm(top[1]), v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(60 * v[3] / v[0]), kind, [pc(v[1], v[0])]]); lids.append(lid)
        out = []
        for di, pts in dd[:2]:
            order = sorted(pts, key=lambda st: SEQ[(lid, di, st)][0] / SEQ[(lid, di, st)][1])
            rows = [[nm(st), pts[st][0], pc(pts[st][1], pts[st][0])] for st in order if pts[st][0] >= 300]
            if len(rows) >= 3: out.append([nm(di.split('>')[1]), R.get((lid, di), 0), rows])
        tot = sum(x[0] for (l2, h), x in LH.items() if l2 == lid)
        hours = [[h, pc(x[1], x[0])] for (l2, h), x in sorted(LH.items(), key=lambda kv: kv[0][1]) if l2 == lid and x[0] >= max(300, tot / 60)]
        lstops.append([out, hours])
    st = sorted((s for s, v in S.items() if v[0] >= 10000 and s in POS), key=lambda s: -S[s][0])
    stns = [[nm(s), S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0]), round(POS[s][0], 4), round(POS[s][1], 4), [pc(S[s][1], S[s][0])]] for s in st]
    days = sorted(D)
    cal = sorted([d, pc(v[1], v[0])] for d, v in D.items())
    dl = sorted(cal, key=lambda r: r[1])
    wd = [[0, 0], [0, 0]]
    for d, v in D.items():
        k = 1 if dt.date.fromisoformat(d).weekday() >= 5 else 0; wd[k][0] += v[0]; wd[k][1] += v[1]
    mm = collections.defaultdict(lambda: [0, 0])
    for d, v in D.items():
        if d[:4] == str(Y): m = int(d[5:7]); mm[m][0] += v[0]; mm[m][1] += v[1]
    hh = collections.defaultdict(lambda: [0, 0])
    for (h, we), v in Hh.items():
        if not we: hh[h][0] += v[0]; hh[h][1] += v[1]
    months = [[m, pc(v[1], v[0])] for m, v in sorted(mm.items())]
    # ---- anni passati: interi (12 mesi con almeno 25 giorni l'uno); il 2021 comincia a giugno e resta solo nella curva
    PAST = {}
    for ym in yms:
        y = int(ym[:4])
        if y >= Y or DAYS[ym] < 15: continue
        q = pickle.load(open(outs[ym], 'rb')); g = PAST.setdefault(y, dict(S={}, ln={}, stops=collections.defaultdict(set), mon=[], sched=0))
        add(g['S'], q['S'], 4); g['sched'] += q['sched']
        for (lid, di, s), v in q['A'].items():
            x = g['ln'].setdefault(lid, [0, 0]); x[0] += v[0]; x[1] += v[1]
            if v[0] >= 50: g['stops'][lid].add(s)
        g['mon'].append((ym, sum(v[0] for v in q['S'].values()), sum(v[1] for v in q['S'].values()), q['days']))
    full = [y for y in sorted(PAST) if len(PAST[y]['mon']) == 12 and sum(m[3] for m in PAST[y]['mon']) >= 300]   # anno intero: 12 mesi, almeno 300 giorni validi
    yy = full + [Y]
    YS = {y: PAST[y]['S'] for y in full}; YS[Y] = S
    SCH = {y: PAST[y]['sched'] for y in full}; SCH[Y] = sched
    tot = lambda Sx: [sum(v[i] for v in Sx.values()) for i in range(2)]
    panel = [s for s in S if all(s in YS[y] and YS[y][s][0] >= 2000 for y in yy)]
    years = []
    for y in yy:
        t = tot(YS[y]); n = sum(YS[y][s][0] for s in panel); l = sum(YS[y][s][1] for s in panel)
        years.append([y, pc(l, n), n, pc(t[0], SCH[y]), pc(t[1], t[0]), None])
    monthly = [[int(ym), pc(l, n)] for y in sorted(PAST) for ym, n, l, _ in PAST[y]['mon'] if n] + [[Y * 100 + m, p] for m, p in months]
    mine = {lid: set(s for (l2, di, s), v in A.items() if l2 == lid and v[0] >= 50) for lid in lns}

    def ln_hist(lid, curv):
        out = []
        for y in yy:
            if y == Y: out.append(curv); continue
            g = PAST[y]; v = g['ln'].get(lid); o = g['stops'].get(lid, set()); m2 = mine[lid]
            j = len(m2 & o) / len(m2 | o) if (m2 | o) else 0
            out.append(pc(v[1], v[0]) if v and v[0] >= 8000 and j >= .6 else None)
        return out
    for lid, r in zip(lids, lines): r[9] = ln_hist(lid, r[5])
    for s, r in zip(st, stns): r[6] = [pc(YS[y][s][1], YS[y][s][0]) if s in YS[y] and YS[y][s][0] >= 2000 else None for y in yy]
    print('anni interi', full, '| insieme fisso', len(panel), 'stazioni')
    print('anni (anno, insieme fisso, tutte, copertura)', [(y[0], y[1], y[4], y[3]) for y in years])
    out = dict(cc='cz', y=Y, frm=days[0], to=days[-1], days=len(days), n=T[0], sched=sched, runs=sum(R.values()),
               p3=pc(T[1], T[0]), p5=pc(T[2], T[0]), avg=round(60 * T[3] / T[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])], cov=pc(T[0], sched),
               months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > T[0] / 200],
               worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=[], hist=None, lines=lines, stations=stns,
               yy=yy, years=years, panel=len(panel), monthly=monthly, gaps=gaps, ydays={y: sum(m[3] for m in PAST[y]['mon']) for y in full})
    HEAD = '// Generato da tools/cz_punct.py dallo storico di RtView/JrUtil (David Koňařík, rt.jr.ggu.cz): non modificare a mano.\n'
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-cz-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-cz-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRC = 'Source: RtView / JrUtil by David Koňařík (https://rt.jr.ggu.cz), from the real-time data of Czech trains; not official. Analysis: RailPulse, https://railpulse.ch/punctuality-cz-%d' % Y

    def wcsv(name, head, rows):
        with open(os.path.join(ROOT, 'data', 'czech-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + SRC + '. Period: %s to %s. On time = arrival less than 3 minutes late (data in whole minutes), stations in the Czech Republic.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
    wcsv('lines', ['rank_least_punctual', 'category', 'from', 'to', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[1:8] + ['long-distance' if r[8] == 'l' else 'regional'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stns])
    wcsv('line-stops', ['line', 'from', 'to', 'towards', 'stop_order', 'stop', 'arrivals', 'on_time_3min_pct'],
         [[lines[i][1], lines[i][2], lines[i][3], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'arrivals_fixed_stations', 'measured_pct', 'on_time_3min_pct_all'], [[y[0], y[1], y[2], y[3], y[4]] for y in years])
    print('arrivi', T[0], 'su', sched, 'copertura', out['cov'], '% | p3', out['p3'], 'p5', out['p5'], 'ritardo medio s', out['avg'], '| linee', len(lines), 'stazioni', len(stns))
    print('feriali/fine settimana', out['wk'], 'mesi', months)
    print('peggiori', [(r[1], r[2], r[3], r[4], r[5]) for r in lines[:8]]); print('migliori', [(r[1], r[2], r[3], r[5]) for r in lines[-5:]])
    print('stazioni', [(r[0], r[1], r[2]) for r in stns[:10]], 'giorni peggiori', dl[:5])
    for f in ('js/punct-cz-%d.js' % Y, 'js/punct-cz-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')


if __name__ == '__main__':
    main()
