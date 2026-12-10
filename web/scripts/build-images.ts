// Generates responsive webp renditions for every catalog model showcase photo (CAT-001).
//   node scripts/build-images.ts
// Source of truth: assets/heroes/*.jpg (the curated master for every catalog showcase photo).
// Output: static/img/models/{file}-{480|960|1600}.webp.
// Skips up-to-date renditions; regenerates when the source JPG is newer.
import sharp from 'sharp';
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync } from 'node:fs';

const root = new URL('..', import.meta.url).pathname;
const makesDir = `${root}../catalog/makes`;
const out = `${root}static/img/models`;
mkdirSync(out, { recursive: true });

const WIDTHS = [480, 960, 1600] as const;
const QUALITY: Record<number, number> = { 480: 62, 960: 64, 1600: 66 };

const photoFiles = new Set<string>();
for (const entry of readdirSync(makesDir).filter((f) => f.endsWith('.yaml')).sort()) {
	const raw = readFileSync(`${makesDir}/${entry}`, 'utf8');
	for (const match of raw.matchAll(/file:\s*"([^"]+)"/g)) {
		photoFiles.add(match[1]);
	}
}

let made = 0;
for (const file of photoFiles) {
	const src = `${root}assets/heroes/${file}.jpg`;
	if (!existsSync(src)) throw new Error(`Missing source photo: ${file}`);
	const srcMtimeMs = statSync(src).mtimeMs;
	for (const w of WIDTHS) {
		const dest = `${out}/${file}-${w}.webp`;
		if (existsSync(dest) && srcMtimeMs <= statSync(dest).mtimeMs) continue;
		await sharp(src)
			.resize({ width: w, withoutEnlargement: true })
			.webp({ quality: QUALITY[w], effort: 5 })
			.toFile(dest);
		made++;
	}
}
console.log(`webp renditions written: ${made}`);
