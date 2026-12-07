// Generates responsive webp renditions for every catalog model photo.
//   node scripts/build-images.ts
// Sources: static/heroes/*.jpg (curated copies) first, else ../app/public/hero_images/*.jpg.
// Output: static/img/models/{file}-{480|960|1600}.webp. Skips files that already exist.
import sharp from 'sharp';
import { existsSync, mkdirSync } from 'node:fs';
import { CATALOG } from '../src/lib/catalog.ts';

const root = new URL('..', import.meta.url).pathname;
const out = `${root}static/img/models`;
mkdirSync(out, { recursive: true });

const WIDTHS = [480, 960, 1600] as const;
const QUALITY: Record<number, number> = { 480: 62, 960: 64, 1600: 66 };

let made = 0;
for (const model of CATALOG) {
	for (const photo of model.photos) {
		const curated = `${root}static/heroes/${photo.file}.jpg`;
		const legacy = `${root}../app/public/hero_images/${photo.file}.jpg`;
		const src = existsSync(curated) ? curated : legacy;
		if (!existsSync(src)) throw new Error(`Missing source photo for ${model.key}: ${photo.file}`);
		for (const w of WIDTHS) {
			const dest = `${out}/${photo.file}-${w}.webp`;
			if (existsSync(dest)) continue;
			await sharp(src).resize({ width: w, withoutEnlargement: true }).webp({ quality: QUALITY[w], effort: 5 }).toFile(dest);
			made++;
		}
	}
}
console.log(`webp renditions written: ${made}`);
