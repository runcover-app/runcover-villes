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

def disque(km, cote):
    k = max(1, round(km / cote))
    return np.hypot(*np.ogrid[-k:k + 1, -k:k + 1]) <= km / cote + .3

def bati(rues, dedans, cote, centre, rayon_km):
    """Le bâti continu autour du centre (cases vraies), ou None. `dedans` : la fenêtre où l'on cherche."""
    gy, gx = np.ogrid[:rues.shape[0], :rues.shape[1]]
    ecart = np.hypot(gy + .5 - centre[0], gx + .5 - centre[1]) * cote
    # Bâti : au moins deux cases sur cinq ont une rue dans les 400 m. Une route seule n'y suffit pas.
    # Là où la campagne aussi est pleine de chemins, on exige de plus en plus serré jusqu'à voir le bord.
    rond = disque(.4, cote).astype(np.float32)
    part = ndimage.convolve(rues.astype(np.float32), rond / rond.sum(), mode='constant')
    bord = dedans & (ecart > .93 * ecart[dedans].max())
    corps = None
    for seuil in (.4, .5, .6, .7, .8, .9):
        dense = (part >= seuil) & dedans
        label, _ = ndimage.label(dense, np.ones((3, 3)))
        pres = np.where(label > 0, ecart, np.inf)
        at = np.unravel_index(np.argmin(pres), pres.shape)
        if pres[at] > max(1, .35 * rayon_km):
            break
        essai = label == label[at]
        # Les quartiers détachés de moins de 600 m (rivière, voie ferrée, parc) en font partie.
        proches = np.unique(label[ndimage.binary_dilation(essai, disque(.6, cote)) & (label > 0)])
        essai = np.isin(label, proches[proches > 0])
        if essai.sum() * cote * cote < KM2_MIN:
            break
        corps = essai
        if (corps & bord).sum() <= .1 * bord.sum():
            break
    return corps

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
    corps = bati(rues, ecart <= loin, cote, (cy - y0, cx - x0), rayon_km)
    if corps is None:
        # Hameau : ses rues, jusqu'à 1,2 km du centre (ou de la rue la plus proche).
        d = np.where(rues, ecart, np.inf); at = np.unravel_index(np.argmin(d), d.shape)
        if d[at] > rayon_km:
            return None
        corps = rues & (np.hypot(gx - at[1], gy - at[0]) * cote <= 1.2)
        corps = ndimage.binary_dilation(corps, disque(.15, cote))
    corps = ndimage.binary_fill_holes(ndimage.binary_closing(np.pad(corps, n), disque(.5, cote))[n:-n, n:-n] | corps)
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


def urbain(trame, g):
    """Part des rues d'un territoire qui sont en pleine ville : une rue dans au moins la moitié des
    cases à 400 m à la ronde ; et l'étendue de cette pleine ville, en km², et son milieu."""
    w, s, e, h = g.bounds
    cote = 40075.017 * math.cos(math.radians((s + h) / 2)) / SIDE
    n = round(.4 / cote) + 1
    (ax, ay), (bx, by) = case(w, h), case(e, s)
    a, b, c, d = int(ax) - n, int(ay) - n, int(bx) + n, int(by) + n
    if a < 0 or b < 0 or c >= SIDE or d >= SIDE or (c - a) * (d - b) > 6e6:   # 250 km de côté : pas un bout de ville
        return 0, 0, None
    rues = trame.fenetre(a, b, c, d) > 0
    y, x = np.nonzero(rues)
    ok = shapely.contains_xy(g, *degres(x + a + .5, y + b + .5)) if len(x) else np.zeros(0, bool)
    if not ok.any():
        return 0, 0, None
    rond = disque(.4, cote).astype(np.float32)
    part = ndimage.convolve(rues.astype(np.float32), rond / rond.sum(), mode='constant')
    plein = part[y[ok], x[ok]] >= .5
    if not plein.any():
        return 0, 0, None
    u, v = degres(np.median(x[ok][plein]) + a + .5, np.median(y[ok][plein]) + b + .5)
    return float(plein.mean()), float(plein.sum()) * cote * cote, (float(u), float(v))
