# Dai cubi mensili di tools/ist_cube.py ai numeri della pagina /punctuality-2026. Non modificare a mano i file generati.
# Uso: python -I -X utf8 tools/ist_punct.py <cartella dei cubi c<AAAA><MM>.pkl>[;<altra cartella>…] [anno]   (con più cartelle vince l'ultima che ha il mese)
# Scrive: js/punct-2026.js (window.TB_PUNCT), js/punct-2026-stops.js (window.TB_PUNCT_STOPS: fermata per fermata, caricato a richiesta),
#         data/swiss-train-punctuality-2026-{lines,stations,line-stops,years}.csv
# Regole: solo arrivi con stato REAL (nei numeri dell'anno in corso contano tutte le fermate dei file, anche le estere: decisione del titolare, 1.12.2026),
# ritardo = AN_PROGNOSE − ANKUNFTSZEIT, in ritardo da 180 s; treni soppressi fuori; linee con almeno 30'000 arrivi misurati e 80 % di copertura,
# stazioni con almeno 40'000. Confronto tra gli anni: ogni anno passato per intero, l'anno in corso fino all'ultimo mese disponibile; come controllo un insieme FISSO di stazioni
# (quelle con almeno l'80 % di arrivi misurati in ogni anno), perché la copertura dei dati cambia da un anno all'altro.
import pickle, sys, os, re, collections, json, csv, datetime as dt
O = sys.argv[1]; Y = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
pc = lambda late, n: round(100 - 100 * late / n, 1)
iso = lambda d: d[6:10] + '-' + d[3:5] + '-' + d[0:2]
CH = lambda s: s[:2] == '85'
PATH = {}
for d in O.split(';'):
    for f in os.listdir(d):
        if re.fullmatch(r'c\d{6}\.pkl', f): PATH[f] = os.path.join(d, f)
files = sorted(PATH)
months_y = sorted(int(f[5:7]) for f in files if int(f[1:5]) == Y)   # i mesi dell'anno in corso: gli stessi si prendono negli altri anni
years = sorted(set(int(f[1:5]) for f in files))

def load(y, only=None):
    A = collections.defaultdict(lambda: [0] * 5); R = collections.defaultdict(lambda: [0] * 6); C = collections.defaultdict(lambda: [0] * 4)
    P = collections.defaultdict(collections.Counter); D = {}; NM = {}; days = set(); mon = {}; B = collections.defaultdict(lambda: [0] * 4); HG = collections.defaultdict(lambda: [0] * 62)
    for f in files:
        if int(f[1:5]) != y or (only and int(f[5:7]) not in only): continue
        p = pickle.load(open(PATH[f], 'rb')); t = [0, 0]
        for k, v in p.get('B', {}).items():
            a = B[k]
            for i in range(4): a[i] += v[i]
        for k, v in p.get('HG', {}).items():
            a = HG[k]
            for i in range(62): a[i] += v[i]
        for k, v in p['A'].items():
            if only is not None and not CH(k[4]): continue   # confronto tra anni: solo fermate svizzere (i file prima del 2025 non hanno le estere)
            a = A[k]
            if CH(k[4]): t[0] += v[0]; t[1] += v[1]   # la serie dei mesi per il confronto tra anni: solo fermate svizzere
            for i in range(5): a[i] += v[i]
        for k, v in p['R'].items():
            a = R[k]
            for i in range(6): a[i] += v[i]
        for k, v in p['C'].items():
            a = C[k]
            for i in range(4): a[i] += v[i]
        for k, v in p.get('P', {}).items(): P[k].update(v)
        D.update(p['D']); NM.update(p['NM']); days.update(p['days']); mon[int(f[5:7])] = t
    return A, R, C, P, D, NM, days, mon, B, HG

def networks(A, R, NM):   # stessa sigla e stesso gestore su reti diverse = linee diverse: si uniscono i percorsi che condividono fermate
    par = {}
    def find(x):
        while par.setdefault(x, x) != x: par[x] = par[par[x]]; x = par[x]
        return x
    for (op, ln, a, b, s) in A: par[find((op, ln, 'r', a, b))] = find((op, ln, 's', s))
    L = collections.defaultdict(lambda: dict(v=[0] * 5, ends=collections.Counter(), stops=collections.Counter(), routes=collections.Counter()))
    for (op, ln, a, b, s), v in A.items():
        g = L[find((op, ln, 's', s))]; g['op'] = op; g['ln'] = ln; g['stops'][s] += v[4]
        for i in range(5): g['v'][i] += v[i]
    for (op, ln, a, b), v in R.items():
        k = find((op, ln, 'r', a, b))
        if k in L: L[k]['ends'][a] += v[0]; L[k]['ends'][b] += v[0]; L[k]['routes'][(a, b)] += v[0] - v[1]
    return list(L.values())

GEN = set('IC IR EC ICE RE R S TGV RJX RJ NJ EN EXT ? PE'.split())
A, R, C, P, D, NM, days, mon, B, HG = load(Y)
nets = []
for g in networks(A, R, NM):
    v = g['v']
    if v[0] < 30000 or v[0] / v[4] < .8 or g['ln'] in GEN or len(g['ends']) < 2: continue
    e = [x for x, _ in g['ends'].most_common(2)]
    g['e'] = e; g['kind'] = 'l' if g['ln'][:2] in ('IC', 'IR', 'EC') else 'r'; nets.append(g)
nets.sort(key=lambda g: (pc(g['v'][1], g['v'][0]), pc(g['v'][2], g['v'][0])))

# fermata per fermata: ordine dalla sequenza più frequente del percorso con più corse; l'altra direzione = i percorsi che la fanno al contrario
def stops_of(g):
    op, ln = g['op'], g['ln']
    (a0, b0), _ = g['routes'].most_common(1)[0]
    pats = P.get((op, ln, a0, b0))
    if not pats: return []
    main = [s for s in pats.most_common(1)[0][0] if CH(s)]
    pos = {s: i for i, s in enumerate(main)}
    if len(pos) < 3: return []
    acc = [collections.defaultdict(lambda: [0, 0]), collections.defaultdict(lambda: [0, 0])]; runs = [0, 0]
    for (a, b), n in g['routes'].items():
        pp = P.get((op, ln, a, b))
        if not pp: continue
        seq = [pos[s] for s in pp.most_common(1)[0][0] if s in pos]
        if len(seq) < 2: continue
        up = sum(1 for i in range(1, len(seq)) if seq[i] > seq[i - 1]); d = 0 if up * 2 >= len(seq) - 1 else 1
        runs[d] += n
        for s in pos:
            v = A.get((op, ln, a, b, s))
            if v: acc[d][s][0] += v[0]; acc[d][s][1] += v[1]
    hrs = collections.defaultdict(lambda: [0, 0])
    for (a, b), n in g['routes'].items():
        for h in range(24):
            v = B.get((op, ln, a, b, h, 0))
            if v: hrs[h][0] += v[0]; hrs[h][1] += v[1]
    tot = sum(v[0] for v in hrs.values()); g['hours'] = [[h, pc(v[1], v[0])] for h, v in sorted(hrs.items()) if v[0] >= max(800, tot / 60)]
    out = []
    for d in (0, 1):
        order = main if d == 0 else main[::-1]
        rows = [[NM[s], acc[d][s][0], pc(acc[d][s][1], acc[d][s][0])] for s in order if acc[d][s][0] >= 1500]
        if len(rows) >= 3: out.append([rows[-1][0], runs[d], rows])
    return out

S = collections.defaultdict(lambda: [0] * 5)
for (op, ln, a, b, s), v in A.items():
    for i in range(5): S[s][i] += v[i]
geo = {}
for f, pre in (('data/ch-stops.txt', ''), ('js/stations.js', '')):
    try:
        for m in re.finditer(r"(\d{5})\|([^|\n'\"]+)\|(-?\d+\.\d+)\|(-?\d+\.\d+)", open(os.path.join(ROOT, f), encoding='utf-8').read()): geo['85' + m.group(1)] = (round(float(m.group(3)), 4), round(float(m.group(4)), 4))
    except OSError: pass
st_ids = sorted((s for s, v in S.items() if v[0] >= 40000 and v[0] / v[4] >= .8), key=lambda s: -S[s][0])
T = [sum(v[i] for v in S.values()) for i in range(5)]
dd = collections.defaultdict(lambda: [0] * 4)
for (day, op, ln), v in D.items():
    for i in range(4): dd[day][i] += v[i]
# i giorni si contano su tutte le fermate del cubo (anche estere nel v2): differenza di centesimi, serve solo alla classifica dei giorni
dl = sorted(([iso(d), pc(v[1], v[0])] for d, v in dd.items()), key=lambda r: r[1])
wd = [[0, 0], [0, 0]]
for d, v in dd.items():
    k = 1 if dt.date.fromisoformat(iso(d)).weekday() >= 5 else 0; wd[k][0] += v[0]; wd[k][1] += v[1]
mm = collections.defaultdict(lambda: [0, 0])
for d, v in dd.items(): mm[int(d[3:5])][0] += v[0]; mm[int(d[3:5])][1] += v[1]
hh = collections.defaultdict(lambda: [0, 0])
for (s, h, wk), v in C.items():
    if not wk: hh[h][0] += v[0]; hh[h][1] += v[1]

# anni: stessi mesi, insieme fisso di stazioni
ys = {}; monthly = []
for y in years:
    if y == Y: Ay, Ry, NMy, mony = A, R, NM, mon
    else: Ay, Ry, _, _, _, NMy, _, mony, _, _ = load(y, set(range(1, 13)))   # gli anni passati per intero (decisione del titolare, 1.12.2026: prima solo gli stessi mesi dell'anno in corso)
    Sy = collections.defaultdict(lambda: [0] * 5); ops = collections.defaultdict(lambda: [0] * 5)
    for (op, ln, a, b, s), v in Ay.items():
        if not CH(s): continue
        for i in range(5): Sy[s][i] += v[i]; ops[op][i] += v[i]
    ys[y] = dict(S=dict(Sy), sbb=ops.get('SBB'), tot=[sum(v[i] for v in Sy.values()) for i in range(5)], nets=None if y == Y else networks(Ay, Ry, NMy), full=len(mony) == (len(months_y) if y == Y else 12))
    print(y, 'mesi', sorted(mony), 'copertura', round(100 * ys[y]['tot'][0] / ys[y]['tot'][4], 1), 'tutti', pc(ys[y]['tot'][1], ys[y]['tot'][0]), 'SBB', pc(ys[y]['sbb'][1], ys[y]['sbb'][0]) if ys[y]['sbb'] else None)
# la curva dei mesi usa TUTTI i mesi di ogni anno (anche dicembre), sempre sulle sole fermate svizzere
for f in files:
    p = pickle.load(open(PATH[f], 'rb')); n = l = 0
    for k, v in p['A'].items():
        if CH(k[4]): n += v[0]; l += v[1]
    if n: monthly.append([int(f[1:7]), pc(l, n)])
yy = [y for y in years if ys[y]['full']]
panel = [s for s in S if all(s in ys[y]['S'] and ys[y]['S'][s][4] >= 2000 and ys[y]['S'][s][0] / ys[y]['S'][s][4] >= .8 for y in yy)]
yrs = []
for y in yy:
    n = sum(ys[y]['S'][s][0] for s in panel); l = sum(ys[y]['S'][s][1] for s in panel); t = ys[y]['tot']; b = ys[y]['sbb']
    yrs.append([y, pc(l, n), n, round(100 * t[0] / t[4], 1), pc(t[1], t[0]), pc(b[1], b[0]) if b and b[0] else None])
print('insieme fisso:', len(panel), 'stazioni;', yrs)
def st_hist(s):
    return [pc(ys[y]['S'][s][1], ys[y]['S'][s][0]) if s in ys[y]['S'] and ys[y]['S'][s][0] >= 3000 and ys[y]['S'][s][0] / ys[y]['S'][s][4] >= .8 else None for y in yy]
def ln_hist(g):   # solo dove gestore, sigla e fermate coincidono chiaramente (almeno il 60 % di fermate in comune), altrimenti vuoto
    out = []; mine = set(g['stops'])
    for y in yy:
        if y == Y: out.append(pc(g['v'][1], g['v'][0])); continue
        best = None
        for h in ys[y]['nets']:
            if h['op'] != g['op'] or h['ln'] != g['ln'] or h['v'][0] < 10000 or h['v'][0] / h['v'][4] < .8: continue
            o = set(h['stops']); j = len(mine & o) / len(mine | o)
            if j >= .6 and (not best or j > best[0]): best = (j, pc(h['v'][1], h['v'][0]))
        out.append(best[1] if best else None)
    return out

lines = [[g['op'].split('-')[0], g['ln'], NM[g['e'][0]], NM[g['e'][1]], g['v'][0], pc(g['v'][1], g['v'][0]), pc(g['v'][2], g['v'][0]), round(g['v'][3] / g['v'][0]), g['kind'], ln_hist(g)] for g in nets]
stations = [[NM[s], S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0])] + list(geo.get(s, (None, None))) + [st_hist(s)] for s in st_ids]
lstops = [[stops_of(g), g.get('hours', [])] for g in nets]
# imprese: sigla prima del trattino (BLS-bls → BLS), solo quelle con almeno 100'000 arrivi misurati e 80 % di copertura
OPS = collections.defaultdict(lambda: [0] * 5)
for (op, ln, a, b, s), v in A.items():
    o = OPS[op.split('-')[0]]
    for i in range(5): o[i] += v[i]
ops = sorted(([o, v[0], pc(v[1], v[0]), pc(v[2], v[0])] for o, v in OPS.items() if v[0] >= 100000 and v[0] / v[4] >= .8), key=lambda r: r[2])
cal = sorted([iso(d), pc(v[1], v[0])] for d, v in dd.items())
hist = {k: v for k, v in HG.items()} if HG and sum(sum(v) for v in HG.values()) >= .99 * T[0] else None   # solo se copre tutto l'anno: i riassunti prima del 2026 non hanno la distribuzione
out = dict(y=Y, frm=min(iso(d) for d in days), to=max(iso(d) for d in days), days=len(days), n=T[0], sched=T[4], runs=sum(v[0] for v in R.values()),
           p3=pc(T[1], T[0]), p5=pc(T[2], T[0]), avg=round(T[3] / T[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
           months=[[m, pc(v[1], v[0])] for m, v in sorted(mm.items())], hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > 200000],
           worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=ops, hist=hist, lines=lines, stations=stations, yy=yy, years=yrs, panel=len(panel), monthly=monthly)
HEAD = '// Generato da tools/ist_punct.py dagli «Ist-Daten» di opentransportdata.swiss: non modificare a mano.\n'
w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
w('js/punct-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
w('js/punct-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
SRC = 'Source: opentransportdata.swiss (Ist-Daten). Analysis: RailPulse, https://railpulse.ch/punctuality-%d' % Y
def wcsv(name, head, rows):
    with open(os.path.join(ROOT, 'data', 'swiss-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
        f.write('# ' + SRC + '. Period: %s to %s. On time = measured arrival less than 180 s after the timetable.\n' % (out['frm'], out['to']))
        c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
yh = ['on_time_3min_pct_%d' % y for y in yy]
wcsv('lines', ['rank_least_punctual', 'operator', 'line', 'from', 'to', 'measured_arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'] + yh[:-1],
     [[i + 1] + r[:8] + ['long_distance' if r[8] == 'l' else 'regional'] + r[9][:-1] for i, r in enumerate(lines)])
wcsv('stations', ['station', 'measured_arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'] + yh[:-1], [r[:6] + r[6][:-1] for r in stations])
wcsv('line-stops', ['operator', 'line', 'towards', 'stop_order', 'stop', 'measured_arrivals', 'on_time_3min_pct'],
     [[lines[i][0], lines[i][1], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
wcsv('operators', ['operator', 'measured_arrivals', 'on_time_3min_pct', 'on_time_5min_pct'], ops)
wcsv('days', ['date', 'on_time_3min_pct'], cal)
wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'measured_arrivals_fixed_stations', 'coverage_pct_all', 'on_time_3min_pct_all', 'on_time_3min_pct_sbb'], yrs)
s9 = next((r for r in lines if r[0] == 'SBB' and r[1] == 'S9' and 'Schaffhausen' in r[2] + r[3]), None)
print('linee', len(lines), 'con fermate', sum(1 for x in lstops if x[0]), 'imprese', len(ops), 'istogramma', bool(hist), 'stazioni', len(stations), 'senza coordinate', sum(1 for r in stations if r[4] is None), 'p3', out['p3'], 'n', out['n'], 'S9', s9 and s9[:8])
for f in ('js/punct-%d.js' % Y, 'js/punct-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')
