// Fabrique les carrés des villes déjà publiées (ONLY=code,code pour certaines seulement).
import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';
import { buildTiles } from './carres.mjs';

const RELEASE = `https://github.com/${process.env.GITHUB_REPOSITORY ?? 'runcover-app/runcover-villes'}/releases/download/v2`;
const OUT = 'dist-carres';

async function get(url) {
  let lastError;
  for (let attempt = 0; attempt < 6; attempt++) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(60000) });
      if (!res.ok) throw new Error(`${url} ${res.status}`);
      return res;
    } catch (error) {
      lastError = error;
      await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
    }
  }
  throw lastError;
}

mkdirSync(OUT, { recursive: true });
const only = process.env.ONLY ? new Set(process.env.ONLY.split(',')) : null;
const manifest = await (await get(`${RELEASE}/manifest.json`)).json();
let done = 0, bytes = 0;
for (const city of manifest.cities) {
  if (only && !only.has(city.code)) continue;
  const gz = Buffer.from(await (await get(`${RELEASE}/${city.code}.json.gz`)).arrayBuffer());
  if (createHash('sha256').update(gz).digest('hex') !== city.sha256) throw new Error(`${city.code} : fichier différent du manifest`);
  const out = buildTiles(JSON.parse(gunzipSync(gz)));
  writeFileSync(`${OUT}/${city.code}.carres`, out);
  done++;
  bytes += out.length;
}
console.log(`${done} villes en carrés, ${(bytes / 1e6).toFixed(1)} Mo`);
