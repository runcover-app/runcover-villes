"""Lecture d'un fichier de région : en-tête, blocs z9, carrés z14. Sert au contrôle (et de référence
pour le lecteur du serveur)."""
import gzip, json, struct

def _vi(b, p):
    v = s = 0
    while True:
        c = b[p]; p += 1
        v |= (c & 127) << s
        if c < 128:
            return v, p
        s += 7

def _zz(b, p):
    v, p = _vi(b, p)
    return (v >> 1) ^ -(v & 1), p

def entete(f):
    f.seek(0)
    assert f.read(4) == b'RCM1'
    n, = struct.unpack('<I', f.read(4))
    return json.loads(gzip.decompress(f.read(n))), 8 + n

def carre(f, head, base, x, y):
    """Morceaux d'un carré : [(identifiant, voie, bonus, type, nom, [(lon, lat), …]), …]"""
    for bx, by, off, n_index, _ in head['blocs']:
        if bx == x >> 5 and by == y >> 5:
            break
    else:
        return []
    f.seek(base + off)
    index = f.read(n_index)
    for i in range(0, n_index, 12):
        tx, ty, o, n = struct.unpack_from('<HHII', index, i)
        if tx == x and ty == y:
            f.seek(base + off + n_index + o)
            return decode(gzip.decompress(f.read(n)), x, y)
    return []

def decode(b, x, y):
    import math
    names, p = [], 0
    n, p = _vi(b, p)
    for _ in range(n):
        k, p = _vi(b, p)
        names.append(b[p:p + k].decode()); p += k
    N = 1 << 14
    px = round((x / N * 360 - 180) * 1e6)
    py = round(math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / N)))) * 1e6)
    n, p = _vi(b, p)
    way, out = 0, []
    for _ in range(n):
        d, p = _zz(b, p); way += d
        kind, p = _vi(b, p); name, p = _vi(b, p); start, p = _vi(b, p); k, p = _vi(b, p)
        pts = []
        for _ in range(k):
            d, p = _zz(b, p); px += d
            d, p = _zz(b, p); py += d
            pts.append((px / 1e6, py / 1e6))
        c, p = _vi(b, p)
        cuts, at = [0], 0
        for _ in range(c):
            d, p = _vi(b, p); at += d; cuts.append(at)
        cuts.append(k - 1)
        for a, e in zip(cuts, cuts[1:]):
            out.append((way * 2048 + start + a, way, kind == 15, kind, names[name - 1] if name else None, pts[a:e + 1]))
    return out
