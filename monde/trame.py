"""Trame des rues du monde : les cases de 150 m où passe une rue (trame.npz), pour la forme des villes."""
import ctypes, gzip, json, os, struct, subprocess
import numpy as np
import fabriquer as F

def trame():
    subprocess.run(['g++', '-O3', '-shared', '-fPIC', '-o', '/tmp/trame.so', f'{F.HERE}/trame.cpp', '-lz'], check=True)
    lib = ctypes.CDLL('/tmp/trame.so'); lib.trame.restype = ctypes.c_int64
    names = sorted(n for n in F.published() if n.startswith('rues-'))
    from concurrent.futures import ThreadPoolExecutor
    def one(name):
        F.again(lambda: F.gh('release', 'download', F.TAG, '-p', name, '-D', '/tmp/r', '--clobber'))
        b = np.memmap(f'/tmp/r/{name}', dtype=np.uint8, mode='r')
        n, = struct.unpack('<I', bytes(b[4:8]))
        head, keys, cases = json.loads(gzip.decompress(bytes(b[8:8 + n]))), [], []
        for _, _, off, size, _ in head['blocs']:
            at = 8 + n + off
            v = np.zeros((size // 12, 32), np.uint8)
            if lib.trame(ctypes.c_void_p(b.ctypes.data + at), ctypes.c_int64(size // 12), ctypes.c_void_p(b.ctypes.data + at + size), v.ctypes.data_as(ctypes.c_void_p)) != 0:
                raise RuntimeError(f'{name} illisible')
            i = np.frombuffer(bytes(b[at:at + size]), dtype=[('x', '<u2'), ('y', '<u2'), ('o', '<u4'), ('n', '<u4')])
            some = v.any(1)
            keys.append((i['y'].astype(np.int64) * 16384 + i['x'])[some]); cases.append(v[some])
        del b
        os.remove(f'/tmp/r/{name}')
        return (np.concatenate(keys), np.concatenate(cases)) if keys else (np.zeros(0, np.int64), np.zeros((0, 32), np.uint8))
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(one, names))
    keys, cases = np.concatenate([g[0] for g in got]), np.concatenate([g[1] for g in got])
    order = np.argsort(keys)
    np.savez_compressed('trame.npz', carres=keys[order], cases=cases[order])
    print(len(names), 'fichiers', len(keys), 'carrés', os.path.getsize('trame.npz'), 'octets', flush=True)

if __name__ == '__main__':
    trame()
