/**
 * Copyright (C) 2023 - 2026 Ben Chapman
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

// Generates the responsive avif/webp renditions every build needs, a fast
// local fallback for `npm run build`/`prebuild`.
//   node scripts/build-images.ts
// Source of truth: assets/heroes/*.jpg (the curated master for every catalog showcase photo).
// Output: static/img/models/{file}-{480|960|1600}.{avif,webp}.
//
// A rendition is skipped when assets/image-manifest.json records the current master hash AND
// the file exists on disk: that is deterministic across git checkouts and Docker COPY, with no
// mtime fragility. Anything missing or stale is regenerated at build speed quality; the
// manifest is never touched here, so `npm run optimize:images` still knows those renditions
// need the full SSIMULACRA2 pass.
import sharp, { type Sharp } from 'sharp';
import { existsSync, mkdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import {
	FORMATS,
	WIDTHS,
	catalogHeroFiles,
	readManifest,
	sha256File,
	type ImageFormat,
	type Width
} from './lib/image-manifest.ts';

const webRoot = resolve(import.meta.dirname, '..');
const repoRoot = resolve(webRoot, '..');
const assetsDir = join(webRoot, 'assets', 'heroes');
const out = join(webRoot, 'static', 'img', 'models');
mkdirSync(out, { recursive: true });

// Fast fallback settings: good enough to ship if a dev builds before optimizing.
const FALLBACK_QUALITY: Record<ImageFormat, number> = { avif: 60, webp: 76 };

function fallbackPipeline(src: string, width: Width, format: ImageFormat): Sharp {
	const pipeline = sharp(src)
		.rotate()
		.resize({ width, withoutEnlargement: true })
		.toColourspace('srgb');
	return format === 'avif'
		? pipeline.avif({ quality: FALLBACK_QUALITY.avif, effort: 4, chromaSubsampling: '4:2:0' })
		: pipeline.webp({
				quality: FALLBACK_QUALITY.webp,
				effort: 5,
				preset: 'photo',
				smartSubsample: true
			});
}

const photos = catalogHeroFiles(join(repoRoot, 'catalog', 'makes'));
const manifest = readManifest(join(webRoot, 'assets', 'image-manifest.json'));

let made = 0;
for (const file of photos) {
	const src = `${assetsDir}/${file}.jpg`;
	if (!existsSync(src)) throw new Error(`Missing source photo: ${file}`);
	const upToDate = manifest.heroes[file]?.sourceSha256 === sha256File(src);
	for (const width of WIDTHS) {
		for (const format of FORMATS) {
			const dest = `${out}/${file}-${width}.${format}`;
			if (upToDate && existsSync(dest)) continue;
			await fallbackPipeline(src, width, format).toFile(dest);
			made++;
		}
	}
}
console.log(`renditions written: ${made}`);
