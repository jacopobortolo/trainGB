"""Italia: puntualità di un anno, linea per linea e stazione per stazione, dall'archivio giornaliero di TrainStats
(https://trainstats.altervista.org, progetto di un volontario; i dati vengono da ViaggiaTreno di Trenitalia; «possono essere riutilizzati
gratuitamente e senza limitazioni», è gradito un messaggio). NON ufficiale. Archivio JSON su Dropbox (cartella pubblica, scaricata intera come zip,
~1,8 GB, un zip per giorno dall'8.6.2024): <cartella>/trainstats.zip.
  python -I -X utf8 tools/it_punct.py <cartella> [anno] [-j N]
Prepara <cartella>/cube/c<AAAAMM>.pkl per ogni mese (legge i giorni dentro trainstats.zip), poi scrive js/punct-it-<anno>.js (window.TB_PUNCT,
stessa forma di js/punct-2026.js, cc = 'it'), js/punct-it-<anno>-stops.js e i CSV data/italian-train-punctuality-<anno>-*.csv.
Regole: ogni fermata con orario di arrivo (oa > 0) e ritardo d'arrivo numerico; «n.d.» = non rilevato (conta nella copertura), «S» = fermata
soppressa, treno con ra = «X» = soppresso (le soppressioni NON si pubblicano: TrainStats non le ha sempre registrate). Ritardo in minuti interi
(anche negativi): puntuale = meno di 3 minuti, seconda cifra meno di 5 minuti. Ritardi oltre 6 ore scartati.
Linea = categoria (REG, IC, EC, FR/FA/FB per le Frecce…) + coppia di capolinea programmati (oo/od se il treno è stato limitato), senza verso.
Le stazioni hanno solo il nome: posizione da js/it-stations.js con il nome normalizzato."""
import collections, csv, datetime as dt, io, json, os, pickle, re, sys, unicodedata, zipfile
from multiprocessing import Pool

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
LONG = {'FR', 'FA', 'FB', 'IC', 'ICN', 'EC', 'EN', 'ES'}
NAMEC = {'FR': 'Frecciarossa', 'FA': 'Frecciargento', 'FB': 'Frecciabianca', 'ICN': 'Intercity Notte', 'MET': 'Metropolitano'}


def key(s):
    s = unicodedata.normalize('NFKD', s.upper()).encode('ascii', 'ignore').decode()
    s = re.sub(r'\bS\.\s*', 'SAN ', s); s = re.sub(r'\bSTAZ(IONE)?\b', '', s)
    s = re.sub(r'\b(C\.LE|CENTR\.|CLE)\b', 'CENTRALE', s); s = re.sub(r'\bP\.\s*', 'PORTA ', s)
    s = re.sub(r'[^A-Z0-9]+', ' ', s).strip()
    return re.sub(r'\b(SANTA|SANTO|SANT|SAN)\b', 'S', s)


def last_sun(y, m):
    d = dt.date(y, m, 31)
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)


def rome(ts):   # ora locale di Roma (UTC+1, +2 da fine marzo a fine ottobre, cambio all'01:00 UTC)
    if ts > 1e11: ts //= 1000   # nei file vecchi alcuni orari sono in millisecondi
    try: t = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=ts)   # (utcfromtimestamp su Windows rifiuta alcuni valori)
    except (OverflowError, ValueError): return 0
    a = dt.datetime.combine(last_sun(t.year, 3), dt.time(1)); b = dt.datetime.combine(last_sun(t.year, 10), dt.time(1))
    return (t.hour + (2 if a <= t < b else 1)) % 24


def cat_of(x):
    s = x.get('sub') or ''
    return s if s in ('FR', 'FA', 'FB') else (x.get('c') or s or '?')


def month(job):
    src, ym, FOREIGN = job
    out = os.path.join(src, 'cube', 'c%s.pkl' % ym)
    if os.path.exists(out): return out
    z = zipfile.ZipFile(os.path.join(src, 'trainstats.zip'))
    # giorni del mese: dallo zip di Dropbox (dall'8.6.2024) e dai JSON dell'archivio vecchio scaricato da Mega in <cartella>/mega
    # (nomi dati_AAAA_MM_GG.json e, fino al 14.2.2022, dati_GG_MM_AAAA.json); se un giorno c'è in tutti e due vale lo zip
    names = {re.search(r'(\d\d)\.zip$', n).group(1): ('z', n) for n in z.namelist() if re.search(r'dati_%s_%s_\d\d\.zip$' % (ym[:4], ym[4:]), n)}
    md = os.path.join(src, 'mega')
    for g in [os.path.join(md, 'dati_%s_%s_%%s.json' % (ym[:4], ym[4:])), os.path.join(md, 'dati_%%s_%s_%s.json' % (ym[4:], ym[:4]))]:
        for dd in range(1, 32):
            f = g % ('%02d' % dd)
            if os.path.exists(f) and '%02d' % dd not in names: names['%02d' % dd] = ('m', f)
    A = collections.defaultdict(lambda: [0, 0, 0, 0])      # (id linea, verso, stazione) -> [arrivi, <3 min, <5 min, minuti di ritardo positivi]
    S = collections.defaultdict(lambda: [0, 0, 0, 0])
    D = collections.defaultdict(lambda: [0, 0, 0, 0])      # giorno -> [arrivi, <3, non rilevati, treni]
    Hh = collections.defaultdict(lambda: [0, 0])
    LH = collections.defaultdict(lambda: [0, 0])
    R = collections.defaultdict(int)
    SEQ = collections.defaultdict(lambda: [0, 0])
    LN = {}; NM = {}; CK = {}
    HG = collections.Counter()
    sched = nd = canc = n = 0
    for _, (kind, nmz) in sorted(names.items()):
        try:
            if kind == 'z':
                iz = zipfile.ZipFile(io.BytesIO(z.read(nmz)))
                j = json.loads(iz.read(iz.namelist()[0]))
            else:
                j = json.load(open(nmz, encoding='utf-8'))
        except Exception as e:   # un giorno rovinato nell'archivio: si salta e si dice
            print('GIORNO ILLEGGIBILE', nmz, e, flush=True); continue
        day = '%s-%s-%s' % tuple(reversed(j['giorno'].split('/')))
        we = dt.date.fromisoformat(day).weekday() >= 5
        CK[day] = (j['riassunto'].get('arrivoInRitardo'), sum(1 for x in j['treni'] if (x.get('ra') or '').lstrip('-').isdigit() and int(x['ra']) > 5))
        for x in j['treni']:
            fr = x.get('fr') or []
            if x.get('ra') == 'X':   # treno soppresso per intero: ogni arrivo previsto conta come soppresso (secondo l'autore le soppressioni
                for f in fr:          # mancano solo dal 19 al 21.12.2024 e dal 15 al 18.2.2025)
                    if f.get('oa') and key(f['n']) not in FOREIGN: sched += 1; canc += 1
                continue
            D[day][3] += 1
            if len(fr) < 2: continue
            o = x.get('oo') or x.get('p') or fr[0]['n']; d0 = x.get('od') or x.get('a') or fr[-1]['n']
            ko, kd = key(o), key(d0); NM.setdefault(ko, o); NM.setdefault(kd, d0)
            c = cat_of(x)
            lid = c + '|' + '|'.join(sorted((ko, kd)))
            LN[lid] = c
            di = ko + '>' + kd
            R[(lid, di)] += 1
            for idx, f in enumerate(fr, 1):
                if not f.get('oa'): continue
                v = f.get('ra') or ''
                if v == 'N': continue
                st = key(f['n']); NM.setdefault(st, f['n'])
                if st in FOREIGN: continue   # solo le stazioni in Italia (metodo comune)
                sched += 1
                if v == 'S': canc += 1; continue
                if v == 'n.d.' or not v.lstrip('-').isdigit(): nd += 1; D[day][2] += 1; continue
                dl = int(v)
                if dl > 360 or dl < -60: continue
                n += 1
                o3 = 1 if dl < 3 else 0; o5 = 1 if dl < 5 else 0; pos = dl if dl > 0 else 0
                a = S[st]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += pos
                a = D[day]; a[0] += 1; a[1] += o3
                h = rome(f['oa'])
                a = Hh[(h, we)]; a[0] += 1; a[1] += o3
                HG[max(-5, min(30, dl))] += 1
                a = A[(lid, di, st)]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += pos
                q = SEQ[(lid, di, st)]; q[0] += idx; q[1] += 1
                if not we: a = LH[(lid, h)]; a[0] += 1; a[1] += o3
    print(ym, len(names), 'giorni,', n, 'arrivi rilevati su', sched, '| non rilevati', nd, '| fermate soppresse', canc, flush=True)
    q = dict(A=dict(A), S=dict(S), D=dict(D), H=dict(Hh), LH=dict(LH), R=dict(R), SEQ=dict(SEQ), LN=LN, NM=NM, CK=CK, HG=dict(HG), sched=sched, nd=nd, canc=canc)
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


def our_stations():
    txt = open(os.path.join(ROOT, 'js', 'it-stations.js'), encoding='utf-8').read()
    body = re.search(r'window\.TB_UK\s*=\s*"(.*)"', txt, re.S).group(1).encode().decode('unicode_escape').encode('latin-1').decode('utf-8')
    out = {}; F = feed_names('it')
    for ln in body.split('\n'):
        p = ln.split('|')
        if len(p) < 4: continue
        p[1] = F.get(p[0], p[1])
        k = key(p[1])
        if k not in out or not p[0].startswith('N'): out[k] = [p[1], round(float(p[2]), 4), round(float(p[3]), 4)]
    return out


def foreign(OUR):   # stazioni del nostro elenco che stanno fuori dalle province italiane (Svizzera, Austria, Francia, Slovenia…)
    txt = open(os.path.join(ROOT, 'js', 'punct-it-geo.js'), encoding='utf-8').read()
    G = json.loads(txt[txt.index('window.TB_GEO = ') + 16:].rstrip().rstrip(';'))
    polys = [ring for c in G['cantons'] for poly in c['polys'] for ring in poly[:1]]
    def inside(x, y, r):
        c = False; j = len(r) - 1
        for i in range(len(r)):
            xi, yi = r[i]; xj, yj = r[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi: c = not c
            j = i
        return c
    def dseg(x, y, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]; L = dx * dx + dy * dy
        t = 0 if not L else max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / L))
        return ((x - a[0] - t * dx) * .74) ** 2 + (y - a[1] - t * dy) ** 2
    near = lambda x, y, r: any(dseg(x, y, r[i - 1], r[i]) < .022 ** 2 for i in range(1, len(r)))   # contorni semplificati (coste): ~2,5 km di tolleranza
    return {k for k, v in OUR.items() if not any(inside(v[2], v[1], r) or near(v[2], v[1], r) for r in polys)}


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    J = int(sys.argv[sys.argv.index('-j') + 1]) if '-j' in sys.argv else 4
    if '-j' in sys.argv: a = [x for x in a if x != str(J)]
    src = a[0]; Y = int(a[1]) if len(a) > 1 else 2026
    zp = os.path.join(src, 'trainstats.zip')   # senza l'archivio si lavora sui soli mesi già riassunti
    yms = {m.group(1) + m.group(2) for n in zipfile.ZipFile(zp).namelist() for m in [re.search(r'dati_(\d{4})_(\d\d)_\d\d\.zip$', n)] if m} if os.path.exists(zp) else set()
    md = os.path.join(src, 'mega')
    if os.path.isdir(md):
        for n in os.listdir(md):
            m = re.match(r'dati_(\d{4})_(\d\d)_\d\d\.json$', n) or re.match(r'dati_\d\d_(\d\d)_(\d{4})\.json$', n)
            if m: yms.add(m.group(1) + m.group(2) if len(m.group(1)) == 4 else m.group(2) + m.group(1))
    cd = os.path.join(src, 'cube')   # mesi già riassunti (l'archivio vecchio di Mega non serve più una volta fatti i cubi)
    if os.path.isdir(cd): yms |= {m.group(1) for n in os.listdir(cd) for m in [re.fullmatch(r'c(\d{6})\.pkl', n)] if m}
    yms = sorted(yms)
    OUR0 = our_stations(); FOREIGN = foreign(OUR0)
    print('stazioni fuori Italia (escluse):', len(FOREIGN), sorted(OUR0[k][0] for k in FOREIGN)[:25])
    today = dt.date.today(); yms = [ym for ym in yms if dt.date(int(ym[:4]), int(ym[4:]), 1) < dt.date(today.year, today.month, 1)]   # solo mesi interi
    with Pool(J) as p: outs = dict(zip(yms, p.map(month, [(src, ym, FOREIGN) for ym in yms])))
    OUR = our_stations()
    cur = [ym for ym in yms if ym[:4] == str(Y)]
    A, S, D, Hh, LH, R, SEQ, LN, NM = {}, {}, {}, {}, {}, {}, {}, {}, {}; HG = collections.Counter(); sched = nd = canc_y = 0; ck_bad = []
    for ym in cur:
        q = pickle.load(open(outs[ym], 'rb'))
        add(A, q['A'], 4); add(S, q['S'], 4); add(D, q['D'], 4); add(Hh, q['H'], 2); add(LH, q['LH'], 2); add(SEQ, q['SEQ'], 2); LN.update(q['LN'])
        for k, v in q['NM'].items(): NM.setdefault(k, v)
        for k, v in q['R'].items(): R[k] = R.get(k, 0) + v
        HG.update(q['HG']); sched += q['sched']; nd += q['nd']; canc_y += q['canc']
        ck_bad += [(d, v) for d, v in q['CK'].items() if v[0] is not None and v[0] != v[1]]
    print('controllo con il riassunto di TrainStats (treni oltre 5 min al capolinea): giorni diversi', len(ck_bad), ck_bad[:5])
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    # nomi di ViaggiaTreno senza corrispondenza esatta: la stazione nostra il cui nome è l'inizio del loro (BOLOGNA C.LE/AV -> Bologna Centrale)
    def canon(k):
        if k in OUR: return k
        c = [k2 for k2 in OUR if k.startswith(k2 + ' ') and k[len(k2) + 1:] in ('AV', 'SOTTERRANEA', 'SOTTERRANEI', 'SUPERFICIE')]   # mai «RHO FIERA» -> Rho: sono stazioni diverse
        if c: return max(c, key=len)
        c = [k2 for k2 in OUR if k2.startswith(k + ' ')]
        return c[0] if len(c) == 1 else k
    CAN = {k: canon(k) for k in set(S) | set(NM)}
    S2 = {}
    for k, v in S.items():
        a = S2.setdefault(CAN[k], [0, 0, 0, 0])
        for i in range(4): a[i] += v[i]
    S = S2
    fixn = lambda s: re.sub(r'(Di|Da|Del|Della|Delle|Dei|In|Al|Sul|Sulla)', lambda m: m.group(1).lower(), s.replace(' C.Le', ' Centrale').replace('P.Nuova', 'Porta Nuova').replace('`', "'"))
    nice = lambda k: fixn(OUR[CAN.get(k, k)][0] if CAN.get(k, k) in OUR else NM.get(k, k).title())
    T = [sum(v[i] for v in S.values()) for i in range(4)]
    mt = sum(v[0] for k, v in S.items() if k in OUR)
    print('stazioni riconosciute in js/it-stations.js:', pc(mt, T[0]), '% degli arrivi;', 'non riconosciute (le più grandi):',
          sorted(((NM.get(k, k), v[0]) for k, v in S.items() if k not in OUR), key=lambda r: -r[1])[:15])
    lns = collections.defaultdict(lambda: [0, 0, 0, 0]); dirs = collections.defaultdict(dict)
    for (lid, di, st), v in A.items():
        x = lns[lid]
        for i in range(4): x[i] += v[i]
        dirs[lid].setdefault(di, {})[st] = v
    lines, lstops, lids = [], [], []
    for lid, v in sorted(lns.items(), key=lambda kv: kv[1][1] / kv[1][0]):
        if v[0] < 20000: continue
        dd = sorted(dirs[lid].items(), key=lambda kv: -R.get((lid, kv[0]), 0))
        top = dd[0][0].split('>')
        c = LN[lid]
        kind = 'l' if c in LONG else 'r'
        lines.append([NAMEC.get(c, {'REG': 'Regionale', 'IC': 'Intercity', 'EC': 'EuroCity', 'EN': 'EuroNight'}.get(c, c)), c, nice(top[0]), nice(top[1]), v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(60 * v[3] / v[0]), kind, [pc(v[1], v[0])]]); lids.append(lid)
        out = []; used = set()
        for di, pts in dd:
            if len(out) == 2: break
            if di in used or (out and di.split('>')[1] == out[0][3]): continue
            used.add(di)
            order = sorted(pts, key=lambda st: SEQ[(lid, di, st)][0] / SEQ[(lid, di, st)][1])
            rows = [[nice(st), pts[st][0], pc(pts[st][1], pts[st][0])] for st in order if pts[st][0] >= 300]
            if len(rows) >= 3: out.append([nice(di.split('>')[1]), R.get((lid, di), 0), rows, di.split('>')[1]])
        out = [o[:3] for o in out]
        tot = sum(x[0] for (l2, h), x in LH.items() if l2 == lid)
        hours = [[h, pc(x[1], x[0])] for (l2, h), x in sorted(LH.items(), key=lambda kv: kv[0][1]) if l2 == lid and x[0] >= max(300, tot / 60)]
        lstops.append([out, hours])
    st = sorted((s for s, v in S.items() if v[0] >= 10000 and s in OUR), key=lambda s: -S[s][0])
    stns = [[nice(s), S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0]), OUR[s][1], OUR[s][2], [pc(S[s][1], S[s][0])]] for s in st]
    days = sorted(D)
    cal = sorted([d, pc(v[1], v[0])] for d, v in D.items() if v[0])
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
    # treni al giorno e puntualità per mese (per vedere i salti di metodo del 12.11.2025 e del 13.10.2026)
    PAST = {}
    allm = []
    MS = {}; ZS = {}   # per mese: stazioni (per la curva senza la rete Ferrovienord); fino a ottobre 2023 (per trovare quella rete)
    for ym in yms:
        q = pickle.load(open(outs[ym], 'rb'))
        MS[ym] = q['S']
        if '202203' <= ym <= '202310': add(ZS, q['S'], 4)   # dal nuovo database (2.2022) a ottobre 2023
        Dm = q['D']; tr = sum(v[3] for v in Dm.values()) / max(1, len(Dm)); arr = sum(v[0] for v in Dm.values())
        allm.append((ym, round(tr), pc(sum(v[1] for v in Dm.values()), arr), pc(arr, arr + q['nd'])))
        y = int(ym[:4])
        if y >= Y: continue
        g = PAST.setdefault(y, dict(S={}, ln={}, stops=collections.defaultdict(set), D={}, nd=0))
        add(g['S'], q['S'], 4); add(g['D'], q['D'], 4); g['nd'] += q['nd']
        for (lid, di, s), v in q['A'].items():
            x = g['ln'].setdefault(lid, [0, 0])
            x[0] += v[0]; x[1] += v[1]
            if v[0] >= 50: g['stops'][lid].add(s)
    print('mese, treni al giorno, % sotto 3 min, % rilevati:', allm)
    full = [y for y in sorted(PAST) if len(PAST[y]['D']) >= .95 * (366 if y % 4 == 0 else 365)]   # anno intero = almeno il 95 % dei giorni (all'archivio mancano dei giorni)
    print('giorni per anno', {y: len(PAST[y]['D']) for y in sorted(PAST)})
    yy = full + [Y]
    def remap(Sx):
        o = {}
        for k, v in Sx.items():
            q = o.setdefault(CAN.get(k, canon(k)), [0, 0, 0, 0])
            for i in range(4): q[i] += v[i]
        return o
    # Fino a ottobre 2023 TrainStats registrava ritardo 0 su tutta la rete Ferrovienord (Trenord tra Milano Cadorna, Saronno, Como, Varese,
    # Novara, Malpensa…: lo dice il suo readme; nei dati: media 0 in 88 stazioni). Il confronto tra anni (tabella e curva) le toglie in TUTTI gli anni.
    ZRAW = {k for k, v in ZS.items() if v[0] >= 2000 and v[3] / v[0] < .05}
    ZERO = {CAN.get(k, canon(k)) for k in ZRAW} | ZRAW
    print('rete con ritardo sempre 0 fino a ottobre 2023 (tolta dal confronto tra anni):', len(ZRAW), 'stazioni')
    YS = {y: remap(PAST[y]['S']) for y in full}; YS[Y] = S
    YSx = {y: {k: v for k, v in YS[y].items() if k not in ZERO} for y in yy}
    COV = {y: (pc(sum(v[0] for v in PAST[y]['S'].values()), sum(v[0] for v in PAST[y]['S'].values()) + PAST[y]['nd']) if PAST[y]['nd'] else None) for y in full}; COV[Y] = pc(T[0], T[0] + nd)
    tot = lambda Sx: [sum(v[i] for v in Sx.values()) for i in range(2)]
    panel = [s for s in S if s not in ZERO and all(s in YSx[y] and YSx[y][s][0] >= 2000 for y in yy)]
    years = []
    for y in yy:
        t = tot(YSx[y]); n = sum(YSx[y][s][0] for s in panel); l = sum(YSx[y][s][1] for s in panel)
        years.append([y, pc(l, n), n, COV[y], pc(t[1], t[0]), None])

    def mon(Dd):
        m2 = collections.defaultdict(lambda: [0, 0])
        for d, v in Dd.items(): k = int(d[:4] + d[5:7]); m2[k][0] += v[0]; m2[k][1] += v[1]
        return [[k, pc(v[1], v[0])] for k, v in sorted(m2.items()) if v[0]]
    def mrow(ym):
        v = [sum(x[i] for k, x in MS[ym].items() if k not in ZERO) for i in range(2)]
        return [int(ym), pc(v[1], v[0])]
    monthly = [mrow(ym) for ym in yms if int(ym[:4]) in yy]
    mine = {lid: set(s for (l2, di, s), v in A.items() if l2 == lid and v[0] >= 50) for lid in lns}

    def ln_hist(lid, c):
        out = []
        for y in yy:
            if y == Y: out.append(c); continue
            g = PAST[y]; v = g['ln'].get(lid); o = g['stops'].get(lid, set()); m2 = mine[lid]
            j = len(m2 & o) / len(m2 | o) if (m2 | o) else 0
            out.append(pc(v[1], v[0]) if v and v[0] >= 10000 and j >= .6 and not (y <= 2023 and m2 & ZRAW) else None)
        return out
    for lid, r in zip(lids, lines): r[9] = ln_hist(lid, r[5])
    for s, r in zip(st, stns):
        r[6] = [pc(YS[y][s][1], YS[y][s][0]) if s in YS[y] and YS[y][s][0] >= 2000 and not (y <= 2023 and s in ZERO) else None for y in yy]
    print('anni interi', full, '| insieme fisso', len(panel), 'stazioni')
    print('anni (anno, tutte, insieme fisso, rilevati)', [(y[0], y[4], y[1], y[3]) for y in years])
    print('ritardi (min: arrivi)', sorted(HG.items()))
    out = dict(cc='it', y=Y, frm=days[0], to=days[-1], days=len(days), n=T[0], sched=T[0] + nd, runs=sum(R.values()),
               p3=pc(T[1], T[0]), p5=pc(T[2], T[0]), avg=round(60 * T[3] / T[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
               canc=pc(canc_y, canc_y + T[0] + nd), cov=COV[Y], dwell=[y for y in yy if y <= 2021], months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > T[0] / 200],
               worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=[], hist=None, lines=lines, stations=stns,
               yy=yy, years=years, panel=len(panel), monthly=monthly)
    HEAD = "// Generato da tools/it_punct.py dall'archivio giornaliero di TrainStats (volontario, dati di ViaggiaTreno; non ufficiale): non modificare a mano.\n"
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-it-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-it-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRC = 'Source: TrainStats (trainstats.altervista.org, volunteer archive of ViaggiaTreno data, unofficial). Analysis: RailPulse, https://railpulse.ch/punctuality-it-%d' % Y

    def wcsv(name, head, rows):
        with open(os.path.join(ROOT, 'data', 'italian-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + SRC + '. Period: %s to %s. On time = arrival delay under 3 whole minutes, Trenitalia trains tracked by TrainStats.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
    wcsv('lines', ['rank_least_punctual', 'operator', 'category', 'from', 'to', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[:8] + ['long-distance' if r[8] == 'l' else 'regional'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stns])
    wcsv('line-stops', ['category', 'from', 'to', 'towards', 'stop_order', 'stop', 'arrivals', 'on_time_3min_pct'],
         [[lines[i][1], lines[i][2], lines[i][3], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
    wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'arrivals_fixed_stations', 'measured_pct', 'on_time_3min_pct_all'], [[y[0], y[1], y[2], y[3], y[4]] for y in years])
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    print('arrivi', T[0], 'non rilevati', nd, 'copertura', out['cov'], '% | p3', out['p3'], 'p5', out['p5'], 'ritardo medio s', out['avg'], '| linee', len(lines), 'stazioni', len(stns))
    print('feriali/fine settimana', out['wk'], 'mesi', months)
    print('peggiori', [(r[1], r[2], r[3], r[4], r[5]) for r in lines[:10]]); print('migliori', [(r[1], r[2], r[3], r[5]) for r in lines[-5:]])
    print('stazioni', [(r[0], r[1], r[2]) for r in stns[:12]], 'giorni peggiori', dl[:6])
    for f in ('js/punct-it-%d.js' % Y, 'js/punct-it-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')


if __name__ == '__main__':
    main()
