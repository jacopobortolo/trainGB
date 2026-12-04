"""Belgio: prepara i cubi mensili per tools/be_punct.py (scarica i file di Infrabel che mancano, li riassume, cancella i CSV scaricati).
  python -I -X utf8 tools/be_cubes.py <cartella> 2014 2026 [-j 4]
Circa 320 MB per mese da scaricare; il cubo di un mese pesa pochi MB."""
import os, sys
from multiprocessing import Pool
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import be_punct

if __name__ == '__main__':
    src, a, b = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    j = int(sys.argv[sys.argv.index('-j') + 1]) if '-j' in sys.argv else 4
    jobs = [(src, '%d%02d' % (y, m)) for y in range(a, b + 1) for m in range(1, 13)]
    jobs = [x for x in jobs if not os.path.exists(os.path.join(src, 'cube', 'c%s.pkl' % x[1]))]
    print(len(jobs), 'mesi da preparare', flush=True)
    with Pool(j) as p:
        for out in p.imap_unordered(be_punct.cube, jobs): print('fatto', out, flush=True)
