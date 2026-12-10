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

// Manifest layer of the perceptual optimizer (CAT-001): the rendition constants, the SHA-256
// manifest schema, its reader/writer and the paths it describes.
//
// Deliberately free of `sharp` and of the native SSIMULACRA2 binding: `npm run prebuild`
// (scripts/build-images.ts) only has to verify that renditions exist, so it must not pay for
// loading the scorer. The encoder lives in ./image-optimizer.ts, which re-exports this module.
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';

export const WIDTHS = [480, 960, 1600] as const;
export const FORMATS = ['avif', 'webp'] as const;
export const OPTIMIZER_VERSION = 1;

export type Width = (typeof WIDTHS)[number];
export type ImageFormat = (typeof FORMATS)[number];
/** Formats the encoder can emit: the two rendition formats plus mozjpeg for standalone .jpg. */
export type EncodeFormat = ImageFormat | 'jpeg';

/** SSIMULACRA2 score floor per format, as approved by the owner after the empirical benchmarks. */
export type TargetMap = Record<EncodeFormat, number>;

/** AVIF carries modern browsers; WebP is the legacy fallback and only has to beat the old set. */
export const DEFAULT_TARGETS: TargetMap = { avif: 75, webp: 72, jpeg: 75 };

export interface VariantRecord {
	sha256: string;
	bytes: number;
	quality: number;
	ssim2: number;
}

export interface RenditionRecord {
	avif: VariantRecord;
	webp: VariantRecord;
}

export interface HeroRecord {
	sourceSha256: string;
	renditions: Record<string, RenditionRecord>;
}

export interface StandaloneRecord {
	sha256: string;
	bytes: number;
	ssim2: number;
}

export interface ImageManifest {
	version: number;
	/** Targets every recorded rendition was encoded against, so a target change invalidates them. */
	targets: TargetMap;
	heroes: Record<string, HeroRecord>;
	standalone: Record<string, StandaloneRecord>;
}

/** Absolute directories the optimizer works in, so tests can point at a throwaway tree. */
export interface ImageLayout {
	repoRoot: string;
	webRoot: string;
	catalogDir: string;
	assetsDir: string;
	outDir: string;
	staticDir: string;
	manifestPath: string;
}

export function defaultLayout(webRoot: string): ImageLayout {
	const repoRoot = resolve(webRoot, '..');
	return {
		repoRoot,
		webRoot: resolve(webRoot),
		catalogDir: join(repoRoot, 'catalog', 'makes'),
		assetsDir: join(webRoot, 'assets', 'heroes'),
		outDir: join(webRoot, 'static', 'img', 'models'),
		staticDir: join(webRoot, 'static'),
		manifestPath: join(webRoot, 'assets', 'image-manifest.json')
	};
}

// --- hashing --------------------------------------------------------------------------

export function sha256(data: Buffer | Uint8Array): string {
	return createHash('sha256').update(data).digest('hex');
}

export function sha256File(path: string): string {
	return sha256(readFileSync(path));
}

// --- catalog --------------------------------------------------------------------------

/** Showcase photo base names (`file:` entries) referenced by the make catalog. */
export function catalogHeroFiles(catalogDir: string): Set<string> {
	const files = new Set<string>();
	for (const entry of readdirSync(catalogDir).filter((f) => f.endsWith('.yaml')).sort()) {
		const raw = readFileSync(join(catalogDir, entry), 'utf8');
		for (const match of raw.matchAll(/file:\s*"([^"]+)"/g)) files.add(match[1]);
	}
	return files;
}

// --- manifest -------------------------------------------------------------------------

/**
 * A full target map in the fixed key order the manifest uses (sorted), filling in anything a
 * hand-edited or older manifest left out.
 */
export function normalizeTargets(targets?: Partial<TargetMap> | null): TargetMap {
	return {
		avif: typeof targets?.avif === 'number' ? targets.avif : DEFAULT_TARGETS.avif,
		jpeg: typeof targets?.jpeg === 'number' ? targets.jpeg : DEFAULT_TARGETS.jpeg,
		webp: typeof targets?.webp === 'number' ? targets.webp : DEFAULT_TARGETS.webp
	};
}

export function emptyManifest(targets: TargetMap = DEFAULT_TARGETS): ImageManifest {
	return { version: OPTIMIZER_VERSION, targets: normalizeTargets(targets), heroes: {}, standalone: {} };
}

export function serializeManifest(manifest: ImageManifest): string {
	const heroes: Record<string, HeroRecord> = {};
	for (const file of Object.keys(manifest.heroes).sort()) {
		const record = manifest.heroes[file];
		const renditions: Record<string, RenditionRecord> = {};
		for (const width of WIDTHS) {
			const rendition = record.renditions?.[String(width)];
			if (rendition) renditions[String(width)] = { avif: rendition.avif, webp: rendition.webp };
		}
		heroes[file] = { sourceSha256: record.sourceSha256, renditions };
	}
	const standalone: Record<string, StandaloneRecord> = {};
	for (const key of Object.keys(manifest.standalone).sort()) {
		const { sha256: hash, bytes, ssim2 } = manifest.standalone[key];
		standalone[key] = { sha256: hash, bytes, ssim2 };
	}
	const ordered: ImageManifest = {
		version: manifest.version,
		targets: normalizeTargets(manifest.targets),
		heroes,
		standalone
	};
	return `${JSON.stringify(ordered, null, 2)}\n`;
}

/**
 * Reads the manifest, tolerating the shape written before per-format targets existed: a single
 * `targetSsim2` is kept as one uniform map, so the next run re-encodes the whole catalog instead
 * of mistaking the old renditions for current ones.
 */
export function readManifest(path: string, targets: TargetMap = DEFAULT_TARGETS): ImageManifest {
	if (!existsSync(path)) return emptyManifest(targets);
	let parsed: unknown;
	try {
		parsed = JSON.parse(readFileSync(path, 'utf8'));
	} catch (error) {
		throw new Error(`${path} is not valid JSON: ${(error as Error).message}`);
	}
	const record = (parsed ?? {}) as Partial<ImageManifest> & { targetSsim2?: unknown };
	const legacy =
		record.targets === undefined && typeof record.targetSsim2 === 'number' ? record.targetSsim2 : null;
	return {
		version: typeof record.version === 'number' ? record.version : OPTIMIZER_VERSION,
		targets:
			legacy === null
				? normalizeTargets(record.targets as Partial<TargetMap> | undefined)
				: { avif: legacy, jpeg: legacy, webp: legacy },
		heroes: record.heroes && typeof record.heroes === 'object' ? record.heroes : {},
		standalone: record.standalone && typeof record.standalone === 'object' ? record.standalone : {}
	};
}

/** Writes only when the content changed, so an idempotent run leaves the file untouched. */
export async function writeManifest(path: string, manifest: ImageManifest): Promise<boolean> {
	const text = serializeManifest(manifest);
	if (existsSync(path) && readFileSync(path, 'utf8') === text) return false;
	await mkdir(dirname(path), { recursive: true });
	await writeFile(path, text);
	return true;
}
