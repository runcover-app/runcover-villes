// Ajoute les îlots aux villes déjà publiées en v2 qui n'en ont pas (sans refaire les rues).
import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { gunzipSync, gzipSync } from 'node:zlib';
import { addBlocks } from './blocks2.mjs';

const URL_BASE = process.env.SUPABASE_URL ?? 'https://wwbjvoniqckdnsmzgimd.supabase.co';
const KEY = process.env.SUPABASE_PUBLISHABLE_KEY ?? 'sb_publishable_s9aQTA2YJzVxedVTWZtfnA_HRxrVTu8';
const RELEASE = `https://github.com/${process.env.GITHUB_REPOSITORY ?? 'runcover-app/runcover-villes'}/releases/download/v2`;
const OUT = 'dist';

async function get(url, init) {
  let lastError;
  for (let attempt = 0; attempt < 6; attempt++) {
    try {
      const res = await fetch(url, { ...init, signal: AbortSignal.timeout(60000) });
      if (!res.ok) throw new Error(`${url} ${res.status}`);
      return res;
    } catch (error) {
      lastError = error;
      await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
    }
  }
  throw lastError;
}
const rpc = async (name, body) =>
  (await get(`${URL_BASE}/rest/v1/rpc/${name}`, {
    method: 'POST', headers: { apikey: KEY, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })).json();

mkdirSync(OUT, { recursive: true });
const manifest = await (await get(`${RELEASE}/manifest.json`)).json();
const only = process.env.ONLY ? new Set(process.env.ONLY.split(',')) : null;
let done = 0;
for (const city of manifest.cities) {
  if (only ? !only.has(city.code) : city.blocks !== undefined) continue;
  const gzIn = Buffer.from(await (await get(`${RELEASE}/${city.code}.json.gz`)).arrayBuffer());
  if (createHash('sha256').update(gzIn).digest('hex') !== city.sha256) throw new Error(`${city.code} : fichier différent du manifest`);
  const file = JSON.parse(gunzipSync(gzIn));
  const boundary = await rpc('city2_boundary', { p_code: city.code });
  if (!Array.isArray(boundary) || boundary.length === 0) throw new Error(`${city.code} : limite de commune absente`);
  city.blocks = addBlocks(file, boundary);
  if (file.segments.length !== city.segments) throw new Error(`${city.code} : rues modifiées`);
  const gz = gzipSync(Buffer.from(JSON.stringify(file)), { level: 9 });
  writeFileSync(`${OUT}/${city.code}.json.gz`, gz);
  city.bytes = gz.length;
  city.sha256 = createHash('sha256').update(gz).digest('hex');
  done++;
  console.log(`${city.code} ${city.name} : ${city.blocks} îlots, ${gz.length} octets`);
}
manifest.generated = new Date().toISOString();
writeFileSync(`${OUT}/manifest.json`, JSON.stringify(manifest));
console.log(`\n${done} villes complétées`);
