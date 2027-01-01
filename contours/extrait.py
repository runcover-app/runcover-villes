# Passe 1 : range les contours OpenStreetMap des niveaux 2 à 7 par pays, sur le disque.
import pyarrow.parquet as pq, shapely, numpy as np, pickle, collections, json, re, os, sys, time
SRC = 'SOURCE/'
t0 = time.time()
pf = pq.ParquetFile(SRC + 'contours-2-7.parquet')
cols = ['id', 'admin_level', 'name', 'names', 'iso', 'geometry']
# Les pays d'abord.
L2 = []
rows = collections.defaultdict(list)   # niveau -> liste
meta = []
for b in pf.iter_batches(batch_size=500, columns=cols):
    lv = b.column('admin_level').to_pylist()
    ids = b.column('id').to_pylist(); nm = b.column('name').to_pylist(); nms = b.column('names').to_pylist(); iso = b.column('iso').to_pylist()
    g = b.column('geometry')
    for i, l in enumerate(lv):
        if l is None or not (2 <= int(l) <= 7): continue
        n = dict(nms[i]) if nms[i] else {}
        meta.append((ids[i], int(l), nm[i], n.get('fr'), n.get('en'), iso[i], g[i].as_py()))
    if len(meta) >= 4000:
        pickle.dump(meta, open(f'tmp/b{len(os.listdir("tmp")):05d}.pkl', 'wb'), 4); meta = []
        print(len(os.listdir('tmp')), round(time.time() - t0), flush=True)
pickle.dump(meta, open(f'tmp/b{len(os.listdir("tmp")):05d}.pkl', 'wb'), 4)
print('fini', round(time.time() - t0), flush=True)
