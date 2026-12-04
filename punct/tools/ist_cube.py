# Cubi mensili della puntualità dei treni svizzeri dagli «Ist-Daten» di opentransportdata.swiss (un file zip per mese, 0,5–1,4 GB, un CSV per giorno).
# Uso: python -I tools/ist_cube.py <cartella di uscita> AAAA-MM=<zip locale> … AAAA-MM … [-j N]
#   «AAAA-MM=percorso» legge uno zip già sul disco (SOLO lettura: non viene mai cancellato);
#   «AAAA-MM» da solo lo scarica dall'archivio in una cartella temporanea, lo legge e cancella la copia temporanea.
# Scrive c<AAAA><MM>.pkl (un mese già fatto si salta). Poi tools/ist_punct.py. Colonne uguali nel formato vecchio (2019–2025) e nel v2 (dal 2025-07, in più SLOID):
# 0 BETRIEBSTAG 1 FAHRT_BEZEICHNER 3 BETREIBER_ABK 5 PRODUKT_ID 7 LINIEN_TEXT 9 VERKEHRSMITTEL_TEXT 11 FAELLT_AUS_TF 12 BPUIC 13 HALTESTELLEN_NAME
# 14 ANKUNFTSZEIT 15 AN_PROGNOSE 16 AN_PROGNOSE_STATUS 20 DURCHFAHRT_TF. Solo PRODUKT_ID = Zug.
import zipfile, sys, os, pickle, tempfile, subprocess, urllib.request, datetime as dt
from multiprocessing import Pool
from collections import defaultdict, Counter

ARCH = 'https://archive.opentransportdata.swiss/istdaten/'
def url(y, m):   # nomi dei file nell'archivio (letti il 1.12.2026): fino a maggio 2021 «19_01.zip», poi «ist-daten-AAAA-MM.zip»; dal 2026 solo il v2 copre tutto l'anno
    if (y, m) < (2021, 6): return '%s%d/%02d_%02d.zip' % (ARCH, y, y % 100, m)
    if y >= 2026: return '%s%d/ist-daten-v2-%d-%02d.zip' % (ARCH, y, y, m)
    return '%s%d/ist-daten-%d-%02d.zip' % (ARCH, y, y, m)

def secs(sched, real):   # 'dd.mm.yyyy HH:MM' e 'dd.mm.yyyy HH:MM[:SS]' -> secondi di differenza
    a = int(sched[11:13]) * 3600 + int(sched[14:16]) * 60
    b = int(real[11:13]) * 3600 + int(real[14:16]) * 60 + (int(real[17:19]) if len(real) > 16 else 0)
    if sched[:10] != real[:10]:
        d1 = dt.date(int(sched[6:10]), int(sched[3:5]), int(sched[0:2])); d2 = dt.date(int(real[6:10]), int(real[3:5]), int(real[0:2]))
        b += (d2 - d1).days * 86400
    return b - a
def key_t(s): return s[6:10] + s[3:5] + s[0:2] + s[11:16]

def member(z, p, f):   # un CSV dello zip; se Python non conosce la compressione (gennaio 2025) lo legge il tar di Windows (bsdtar), 
    try: return z.open(f), None
    except NotImplementedError:   # deflate64 (28.1.2025): né zipfile né bsdtar lo leggono, .NET sì; si estrae quel solo CSV in un file temporaneo, cancellato dopo la lettura
        fd, tmp = tempfile.mkstemp(prefix='ist-csv-', suffix='.csv'); os.close(fd); os.remove(tmp)
        ps = "Add-Type -AssemblyName System.IO.Compression.FileSystem; $z=[IO.Compression.ZipFile]::OpenRead('%s'); [IO.Compression.ZipFileExtensions]::ExtractToFile($z.GetEntry('%s'), '%s'); $z.Dispose()" % (p.replace("'", "''"), f.replace("'", "''"), tmp)
        subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', ps], check=True)
        return open(tmp, 'rb'), tmp

def cube(p):
    A = defaultdict(lambda: [0, 0, 0, 0, 0])      # (op, linea, da, a, fermata) -> [misurati, >=180 s, >=300 s, somma s (>0), arrivi previsti]
    B = defaultdict(lambda: [0, 0, 0, 0])         # (op, linea, da, a, ora, fine settimana) -> [n, l3, l5, somma]
    C = defaultdict(lambda: [0, 0, 0, 0])         # (fermata, ora, fine settimana) -> idem
    R = defaultdict(lambda: [0, 0, 0, 0, 0, 0])   # (op, linea, da, a) -> [corse, soppresse per intero, in parte, capolinea n, l3, l5]
    D = defaultdict(lambda: [0, 0, 0, 0])         # (giorno, op, linea) -> [n, l3, l5, somma]
    P = defaultdict(Counter)                       # (op, linea, da, a) -> {sequenza delle fermate: corse}: l'ordine delle fermate
    ST = defaultdict(int)                          # (op, stato dell'arrivo) -> righe
    HG = defaultdict(lambda: [0] * 62)             # ('l' lunga percorrenza | 'r' altri) -> arrivi per scarto dall'orario, passi di 30 s da -5 a +25 min (0 = prima, 61 = oltre)
    NM = {}; days = set(); rows_n = 0; secs_n = 0
    z = zipfile.ZipFile(p)
    for f in sorted(z.namelist()):
        if not f.endswith('.csv'): continue
        trips = defaultdict(list)
        h, pr = member(z, p, f)
        with h:
            for l in h:
                if b';Zug;' not in l: continue
                c = l.decode('utf-8', 'replace').rstrip('\r\n').split(';')
                if len(c) < 21 or c[5] != 'Zug': continue
                trips[(c[0], c[1])].append(c)
        if pr and os.path.exists(pr): os.remove(pr)   # solo il CSV temporaneo estratto da noi
        for (day, fb), rows in trips.items():
            rows_n += len(rows); days.add(day)
            rows.sort(key=lambda c: key_t(c[14] or c[17] or '01.01.1900 00:00'))
            op = rows[0][3]; line = rows[0][7] or rows[0][9] or '?'
            a0 = rows[0][12]; b0 = rows[-1][12]
            wk = 1 if dt.date(int(day[6:10]), int(day[3:5]), int(day[0:2])).weekday() >= 5 else 0
            nc = sum(1 for c in rows if c[11] == 'true')
            r = R[(op, line, a0, b0)]; r[0] += 1
            if nc == len(rows): r[1] += 1; continue
            if nc: r[2] += 1
            P[(op, line, a0, b0)][tuple(c[12] for c in rows if c[20] != 'true')] += 1
            last = None
            for c in rows:
                NM[c[12]] = c[13]
                if c[11] == 'true' or c[20] == 'true' or not c[14]: continue
                ST[(op, c[16])] += 1
                k = A[(op, line, a0, b0, c[12])]; k[4] += 1
                if c[16] != 'REAL' or not c[15]: continue
                if len(c[15]) > 16: secs_n += 1
                v = secs(c[14], c[15]); l3 = 1 if v >= 180 else 0; l5 = 1 if v >= 300 else 0; pv = v if v > 0 else 0
                hr = int(c[14][11:13])
                if c[12][:2] == '85': HG['l' if line[:2] in ('IC', 'IR', 'EC') else 'r'][0 if v < -300 else 61 if v >= 1500 else 1 + (v + 300) // 30] += 1
                k[0] += 1; k[1] += l3; k[2] += l5; k[3] += pv
                for q in (B[(op, line, a0, b0, hr, wk)], C[(c[12], hr, wk)], D[(day, op, line)]): q[0] += 1; q[1] += l3; q[2] += l5; q[3] += pv
                last = (c[12], l3, l5)
            if last and last[0] == b0: r[3] += 1; r[4] += last[1]; r[5] += last[2]
    P = {k: dict(v.most_common(6)) for k, v in P.items()}   # le 6 sequenze più frequenti bastano per l'ordine
    return dict(A=dict(A), B=dict(B), C=dict(C), R=dict(R), D=dict(D), P=P, HG=dict(HG), ST=dict(ST), NM=NM, days=sorted(days), rows=rows_n, secs=secs_n)

def one(a):
    ym, src, out = a; y, m = int(ym[:4]), int(ym[5:7]); dst = os.path.join(out, 'c%d%02d.pkl' % (y, m))
    if os.path.exists(dst): return ym, 'gia fatto'
    tmp = None
    try:
        if not src:
            fd, tmp = tempfile.mkstemp(prefix='ist-%s-' % ym, suffix='.zip'); os.close(fd)
            rq = urllib.request.Request(url(y, m), headers={'User-Agent': 'railpulse.ch (info@railpulse.ch) ist_cube.py'})
            with urllib.request.urlopen(rq, timeout=120) as r, open(tmp, 'wb') as o:
                while True:
                    b = r.read(1 << 20)
                    if not b: break
                    o.write(b)
            src = tmp
        c = cube(src); c['ym'] = ym
        pickle.dump(c, open(dst + '.part', 'wb')); os.replace(dst + '.part', dst)
        n = sum(v[0] for v in c['A'].values()); l = sum(v[1] for v in c['A'].values())
        return ym, '%d giorni, %d righe, %d misurati, %.2f %% sotto 3 min' % (len(c['days']), c['rows'], n, 100 - 100 * l / max(1, n))
    except Exception as e:
        return ym, 'ERRORE %r' % (e,)
    finally:
        if tmp and os.path.exists(tmp): os.remove(tmp)   # solo la copia temporanea scaricata da noi

if __name__ == '__main__':
    out = sys.argv[1]; os.makedirs(out, exist_ok=True); args = sys.argv[2:]; j = 4
    if '-j' in args: i = args.index('-j'); j = int(args[i + 1]); del args[i:i + 2]
    jobs = [(a.split('=', 1)[0], a.split('=', 1)[1] if '=' in a else None, out) for a in args]
    with Pool(j) as p:
        for r in p.imap_unordered(one, jobs): print(*r, flush=True)
    print('fine', flush=True)
