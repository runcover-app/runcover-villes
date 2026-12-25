"""Vraie forme des villes sans limite officielle : le bâti continu autour du centre, lu dans la trame
des rues (cases d'environ 150 m). Partout la même règle, sans liste de villes."""
import math
import numpy as np, shapely
from scipy import ndimage

SIDE = 1 << 18          # cases z18
KM2_MIN = 0.4           # en dessous, le bâti ne dessine rien : on suit les rues du lieu

class Trame:
    """`keys` : y * 16384 + x de chaque carré z14, triés ; `bits` : ses 16 x 16 cases, 32 octets."""
    def __init__(self, keys, bits):
        self.keys, self.bits = keys, bits
    def fenetre(self, x0, y0, x1, y1):
        """Cases z18 d'un rectangle (bornes comprises), en tableau de 0 et 1."""
        tx0, ty0, tx1, ty1 = x0 >> 4, y0 >> 4, x1 >> 4, y1 >> 4
        out = np.zeros(((ty1 - ty0 + 1) * 16, (tx1 - tx0 + 1) * 16), np.uint8)
        for ty in range(ty0, ty1 + 1):
            a, b = np.searchsorted(self.keys, [ty * 16384 + tx0, ty * 16384 + tx1 + 1])
            for i in range(a, b):
                x = (int(self.keys[i]) - ty * 16384 - tx0) * 16
                out[(ty - ty0) * 16:(ty - ty0) * 16 + 16, x:x + 16] = np.unpackbits(self.bits[i].reshape(16, 2), axis=1, bitorder='little')
        return out[y0 - ty0 * 16:y1 - ty0 * 16 + 1, x0 - tx0 * 16:x1 - tx0 * 16 + 1]

def case(lon, lat):
    return (lon + 180) / 360 * SIDE, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * SIDE

def degres(x, y):
    return x / SIDE * 360 - 180, np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * np.asarray(y) / SIDE))))

def forme(trame, lon, lat, rayon_km):
    """Polygone (lon, lat) du lieu, ou None s'il n'y a aucune rue. `rayon_km` : taille attendue."""
    cote = 40075.017 * math.cos(math.radians(lat)) / SIDE          # km d'une case
    cx, cy = case(lon, lat)
    loin = 2 * rayon_km
    n = int(math.ceil(loin / cote)) + 2
    x0, y0 = int(cx) - n, int(cy) - n
    if x0 < 0 or y0 < 0 or x0 + 2 * n >= SIDE or y0 + 2 * n >= SIDE:
        return None
    rues = trame.fenetre(x0, y0, x0 + 2 * n, y0 + 2 * n)
    gy, gx = np.ogrid[:2 * n + 1, :2 * n + 1]
    ecart = np.hypot(gx + .5 + x0 - cx, gy + .5 + y0 - cy) * cote   # km jusqu'au centre
    rues = (rues > 0) & (ecart <= loin)
    if not rues.any():
        return None
    disque = lambda km: np.hypot(*np.ogrid[-(k := max(1, round(km / cote))):k + 1, -k:k + 1]) <= km / cote + .3
    # Bâti : au moins deux cases sur cinq ont une rue dans les 400 m. Une route seule n'y suffit pas.
    # Là où la campagne aussi est pleine de chemins, on exige de plus en plus serré jusqu'à voir le bord.
    rond = disque(.4).astype(np.float32)
    part = ndimage.convolve(rues.astype(np.float32), rond / rond.sum(), mode='constant')
    bord = (ecart <= loin) & (ecart > .93 * loin)
    corps = None
    for seuil in (.4, .5, .6, .7, .8, .9):
        dense = (part >= seuil) & (ecart <= loin)
        label, _ = ndimage.label(dense, np.ones((3, 3)))
        pres = np.where(label > 0, ecart, np.inf)
        at = np.unravel_index(np.argmin(pres), pres.shape)
        if pres[at] > max(1, .35 * rayon_km):
            break
        essai = label == label[at]
        # Les quartiers détachés de moins de 600 m (rivière, voie ferrée, parc) en font partie.
        proches = np.unique(label[ndimage.binary_dilation(essai, disque(.6)) & (label > 0)])
        essai = np.isin(label, proches[proches > 0])
        if essai.sum() * cote * cote < KM2_MIN:
            break
        corps = essai
        if (corps & bord).sum() <= .1 * bord.sum():
            break
    if corps is None:
        # Hameau : ses rues, jusqu'à 1,2 km du centre (ou de la rue la plus proche).
        d = np.where(rues, ecart, np.inf); at = np.unravel_index(np.argmin(d), d.shape)
        if d[at] > rayon_km:
            return None
        corps = rues & (np.hypot(gx - at[1], gy - at[0]) * cote <= 1.2)
        corps = ndimage.binary_dilation(corps, disque(.15))
    corps = ndimage.binary_fill_holes(ndimage.binary_closing(np.pad(corps, n), disque(.5))[n:-n, n:-n] | corps)
    ys, xs = np.nonzero(corps)
    # Tout se fait en kilomètres autour du centre, puis revient en degrés.
    a, b = (xs + x0 - cx) * cote, (ys + y0 - cy) * cote
    g = shapely.union_all(shapely.box(a, b, a + cote, b + cote))
    g = g.buffer(.3).buffer(-.35).buffer(.2)                         # bords arrondis, comme dessinés à la main
    g = shapely.simplify(g, .02)
    morceaux = [shapely.Polygon(p.exterior) for p in (g.geoms if g.geom_type == 'MultiPolygon' else [g]) if not p.is_empty]
    if not morceaux:
        return None
    morceaux.sort(key=lambda p: (p.distance(shapely.Point(0, 0)), -p.area))
    g = morceaux[0]
    g = shapely.transform(g, lambda c: np.stack(degres(c[:, 0] / cote + cx, c[:, 1] / cote + cy), 1))
    return g if g.is_valid else None
