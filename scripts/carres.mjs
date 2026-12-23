// Carrés d'une ville : les mêmes rues que le fichier de la ville, rangées par carrés de 1 km, pour
// que le serveur ne lise que les alentours d'un point.
//
// Fichier : 4 octets (taille de l'en-tête, gros-boutiste), l'en-tête gzip, puis les carrés gzip.
// En-tête : { v, code, lat0, lon0, tile, stamp, tiles: [[x, y, début, taille], …] } ; « début »
// se compte depuis la fin de l'en-tête. Carré : { s: stamp, r: [[rang, id, longueur mm, nom, tracé,
// bonus, tranches, longueur comptée mm], …] }. Une rue est dans chaque carré où elle a une tranche.
import { createHash } from 'node:crypto';
import { gzipSync } from 'node:zlib';

export const TILE_M = 1000;

export function buildTiles(file) {
  const tiles = new Map();
  file.segments.forEach((s, rank) => {
    const xy = s[4], n = s[6];
    const cum = [0];
    let tot = 0;
    for (let i = 2; i < xy.length; i += 2) {
      tot += Math.hypot(xy[i] - xy[i - 2], xy[i + 1] - xy[i - 1]) / 1000;
      cum.push(tot);
    }
    const mine = new Set();
    let k = 0;
    for (let b = 0; b < n; b++) {
      const d = ((b + 0.5) * tot) / n;
      while (k < cum.length - 2 && cum[k + 1] < d) k++;
      const i = 2 * k, t = (d - cum[k]) / (cum[k + 1] - cum[k] || 1);
      const x = (xy[i] + t * (xy[i + 2] - xy[i])) / 1000, y = (xy[i + 1] + t * (xy[i + 3] - xy[i + 1])) / 1000;
      mine.add(`${Math.floor(x / TILE_M)},${Math.floor(y / TILE_M)}`);
    }
    const row = [rank, s[0], s[1], s[2] >= 0 ? file.names[s[2]] : null, xy, s[5], n, s[7]];
    for (const key of mine) {
      const list = tiles.get(key);
      if (list) list.push(row);
      else tiles.set(key, [row]);
    }
  });
  const stamp = createHash('sha256').update(JSON.stringify(file.segments)).digest('hex').slice(0, 12);
  const parts = [], dir = [];
  let at = 0;
  for (const [key, r] of tiles) {
    const gz = gzipSync(Buffer.from(JSON.stringify({ s: stamp, r })), { level: 9 });
    const [x, y] = key.split(',').map(Number);
    dir.push([x, y, at, gz.length]);
    parts.push(gz);
    at += gz.length;
  }
  const head = gzipSync(Buffer.from(JSON.stringify({
    v: 1, code: file.code, lat0: file.lat0, lon0: file.lon0, tile: TILE_M, stamp, tiles: dir,
  })), { level: 9 });
  const size = Buffer.alloc(4);
  size.writeUInt32BE(head.length);
  return Buffer.concat([size, head, ...parts]);
}
