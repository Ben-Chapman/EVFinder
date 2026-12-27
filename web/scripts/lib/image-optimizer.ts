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

// Perceptual image optimization core.
//
// Every rendition is encoded from a lossless sRGB reference resized once from the master
// photo, then binary-searched down to the lowest quality that still clears a SSIMULACRA2
// target. A SHA-256 manifest (assets/image-manifest.json) records masters, renditions and
// standalone web images so repeat runs are byte-for-byte idempotent.
//
// Masters in assets/heroes/*.jpg are NEVER written to: they stay the lossless source of truth.
//
// The manifest layer (constants, schema, reader/writer, paths) lives in ./image-manifest.ts and is
// re-exported here, so importing this module — the only one that loads `sharp` and the native
// SSIMULACRA2 binding — is the single way to pull in the scorer.
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { mkdir, rename, unlink, writeFile } from 'node:fs/promises';
import { basename, dirname, extname, join, relative, resolve, sep } from 'node:path';
// Synchronous native binding: reads files and accepts any format the rust `image` crate decodes,
// which is why candidates are re-decoded to PNG before scoring.
import { getScore } from '@nrs-binding/ssimulacra2/index.js';
import sharp from 'sharp';
import {
	FORMATS,
	WIDTHS,
	sha256,
	sha256File,
	type EncodeFormat,
	type HeroRecord,
	type ImageFormat,
	type ImageLayout,
	type ImageManifest,
	type RenditionRecord,
	type TargetMap,
	type Width
} from './image-manifest.ts';

// The binding-free manifest layer is re-exported, so scripts and tests keep importing this module.
export {
	DEFAULT_TARGETS,
	FORMATS,
	OPTIMIZER_VERSION,
	WIDTHS,
	catalogHeroFiles,
	defaultLayout,
	emptyManifest,
	normalizeTargets,
	readManifest,
	serializeManifest,
	sha256,
	sha256File,
	writeManifest
} from './image-manifest.ts';
export type {
	EncodeFormat,
	HeroRecord,
	ImageFormat,
	ImageLayout,
	ImageManifest,
	RenditionRecord,
	StandaloneRecord,
	TargetMap,
	VariantRecord,
	Width
} from './image-manifest.ts';

export interface RenditionOutcome {
	width: Width;
	format: ImageFormat;
	quality: number;
	ssim2: number;
	bytes: number;
	previousBytes: number;
	written: boolean;
}

export interface HeroOutcome {
	kind: 'hero';
	/** Rendition files actually written to disk (0 when the hero was already up to date). */
	optimized: number;
	file: string;
	reason: string;
	renditions: RenditionOutcome[];
	bytes: number;
	previousBytes: number;
	ssim2Min: number;
}

export interface StandaloneOutcome {
	kind: 'standalone';
	/** 1 when the file was rewritten, 0 when it was kept as-is. */
	optimized: number;
	path: string;
	reason: string;
	bytes: number;
	beforeBytes: number;
	quality: number | null;
	ssim2: number;
}

export interface SkipOutcome {
	kind: 'skip';
	path: string;
	reason: string;
}

export type Outcome = HeroOutcome | StandaloneOutcome | SkipOutcome;

/** Repo-relative, forward-slashed key for the manifest (e.g. `web/static/promo.jpg`). */
export function manifestKey(layout: ImageLayout, absPath: string): string {
	return relative(layout.repoRoot, absPath).split(sep).join('/');
}

function round2(value: number): number {
	return Math.round(value * 100) / 100;
}

// --- SSIMULACRA2 ----------------------------------------------------------------------

/**
 * SSIMULACRA2 needs two interchangeable decodes of the same dimensions; the native binding
 * reads files, so candidates are re-decoded to PNG in a scratch dir before scoring.
 */
export class Ssimulacra2Scorer {
	#tmpDir: string;
	#seq = 0;

	constructor(tmpDir: string) {
		this.#tmpDir = tmpDir;
	}

	async score(referencePng: string, encoded: Buffer): Promise<number> {
		const candidate = join(this.#tmpDir, `candidate-${process.pid}-${++this.#seq}.png`);
		await sharp(encoded).png().toFile(candidate);
		try {
			return getScore(referencePng, candidate);
		} finally {
			await unlink(candidate).catch(() => {});
		}
	}
}

// --- encoding -------------------------------------------------------------------------

interface SearchConfig {
	min: number;
	max: number;
	step: number;
	searchEffort: number;
	finalEffort: number;
}

// AVIF is ~10x slower per encode than WebP at 1600w, so the search runs one effort step
// below production (5) and the chosen quality is re-encoded and re-scored at effort 6.
export const SEARCH: Record<EncodeFormat, SearchConfig> = {
	avif: { min: 35, max: 82, step: 2, searchEffort: 5, finalEffort: 6 },
	webp: { min: 55, max: 92, step: 2, searchEffort: 6, finalEffort: 6 },
	jpeg: { min: 40, max: 92, step: 2, searchEffort: 6, finalEffort: 6 }
};

export interface EncodeResult {
	buffer: Buffer;
	quality: number;
	ssim2: number;
}

function encode(
	reference: Buffer,
	format: EncodeFormat,
	quality: number,
	effort: number
): Promise<Buffer> {
	const pipeline = sharp(reference);
	if (format === 'avif') {
		return pipeline.avif({ quality, effort, chromaSubsampling: '4:2:0' }).toBuffer();
	}
	if (format === 'webp') {
		return pipeline.webp({ quality, effort, preset: 'photo', smartSubsample: true }).toBuffer();
	}
	return pipeline.jpeg({ quality, mozjpeg: true, progressive: true }).toBuffer();
}

/** Lowest quality clearing `target`, verified on the production-effort encode. */
export async function encodeToTarget(
	reference: Buffer,
	referencePath: string,
	format: EncodeFormat,
	target: number,
	scorer: Ssimulacra2Scorer
): Promise<EncodeResult> {
	const config = SEARCH[format];
	const searched = new Map<number, EncodeResult>();
	const final = new Map<number, EncodeResult>();

	const evaluate = async (quality: number, effort: number): Promise<EncodeResult> => {
		const cached = effort === config.searchEffort ? searched.get(quality) : undefined;
		if (cached) return cached;
		const buffer = await encode(reference, format, quality, effort);
		const result: EncodeResult = {
			buffer,
			quality,
			ssim2: await scorer.score(referencePath, buffer)
		};
		if (effort === config.searchEffort) searched.set(quality, result);
		return result;
	};

	const encodeFinal = async (quality: number): Promise<EncodeResult> => {
		const cached = final.get(quality);
		if (cached) return cached;
		const result = await evaluate(quality, config.finalEffort);
		final.set(quality, result);
		return result;
	};

	let low = config.min;
	let high = config.max;
	let qualifying: number | null = null;
	while (low <= high) {
		const mid = low + Math.floor((high - low) / 2);
		const probe = await evaluate(mid, config.searchEffort);
		if (probe.ssim2 >= target) {
			qualifying = mid;
			high = mid - 1;
		} else {
			low = mid + 1;
		}
	}

	// Even the highest quality misses the target: ship it and record the real score.
	let quality = qualifying ?? config.max;
	let result = await encodeFinal(quality);
	while (result.ssim2 < target && quality < config.max) {
		quality = Math.min(config.max, quality + config.step);
		result = await encodeFinal(quality);
	}
	return result;
}

// --- reference decode -----------------------------------------------------------------

/** Lossless sRGB reference for `(master, width)`: the master resized once, never enlarged. */
function decodeMasterReference(masterPath: string, width: number): Promise<Buffer> {
	return sharp(masterPath)
		.rotate()
		.resize({ width, withoutEnlargement: true })
		.toColourspace('srgb')
		.png()
		.toBuffer();
}

async function writeAtomic(path: string, data: Buffer): Promise<void> {
	const tmp = `${path}.${process.pid}.tmp`;
	await writeFile(tmp, data);
	await rename(tmp, path);
}

function isSameFile(path: string, hash: string): boolean {
	return existsSync(path) && sha256File(path) === hash;
}

// --- hero work items ------------------------------------------------------------------

export interface HeroCheck {
	needed: boolean;
	sourceSha256: string;
	reason: string;
}

/**
 * A hero needs work when the master changed, the manifest lacks it, the targets it was recorded
 * against are no longer the active ones, or any rendition drifted from its hash.
 */
export function checkHero(
	file: string,
	layout: ImageLayout,
	manifest: ImageManifest,
	targets: TargetMap,
	force: boolean
): HeroCheck {
	const masterPath = join(layout.assetsDir, `${file}.jpg`);
	if (!existsSync(masterPath)) throw new Error(`Missing source photo: ${file}`);
	const sourceSha256 = sha256File(masterPath);
	const record = manifest.heroes[file];
	if (force) return { needed: true, sourceSha256, reason: 'forced' };
	if (!record) return { needed: true, sourceSha256, reason: 'not in manifest' };
	if (record.sourceSha256 !== sourceSha256) {
		return { needed: true, sourceSha256, reason: 'master changed' };
	}
	if (FORMATS.some((format) => manifest.targets[format] !== targets[format])) {
		return { needed: true, sourceSha256, reason: 'targets changed' };
	}
	for (const width of WIDTHS) {
		const renditions = record.renditions?.[String(width)];
		for (const format of FORMATS) {
			const dest = join(layout.outDir, `${file}-${width}.${format}`);
			if (!existsSync(dest))
				return { needed: true, sourceSha256, reason: `${width}/${format} missing` };
			if (!renditions?.[format])
				return { needed: true, sourceSha256, reason: `${width}/${format} unrecorded` };
			if (sha256File(dest) !== renditions[format].sha256) {
				return { needed: true, sourceSha256, reason: `${width}/${format} drifted` };
			}
		}
	}
	return { needed: false, sourceSha256, reason: 'up to date' };
}

export interface HeroOptions {
	layout: ImageLayout;
	manifest: ImageManifest;
	scorer: Ssimulacra2Scorer;
	tmpDir: string;
	targets: TargetMap;
	force: boolean;
}

/** Encodes (when needed) all six renditions of one showcase hero. */
export async function optimizeHero(file: string, options: HeroOptions): Promise<HeroOutcome> {
	const check = checkHero(file, options.layout, options.manifest, options.targets, options.force);
	if (!check.needed) {
		return {
			kind: 'hero',
			optimized: 0,
			file,
			reason: check.reason,
			renditions: [],
			bytes: 0,
			previousBytes: 0,
			ssim2Min: 100
		};
	}

	const masterPath = join(options.layout.assetsDir, `${file}.jpg`);
	const previous = options.manifest.heroes[file];
	const record: HeroRecord = { sourceSha256: check.sourceSha256, renditions: {} };
	const renditions: RenditionOutcome[] = [];
	let optimized = 0;
	let bytes = 0;
	let previousBytes = 0;
	let ssim2Min = 100;

	await mkdir(options.layout.outDir, { recursive: true });
	for (const width of WIDTHS) {
		const reference = await decodeMasterReference(masterPath, width);
		const referencePath = join(options.tmpDir, `${file}-${width}.png`);
		await writeFile(referencePath, reference);
		try {
			const variant: RenditionRecord = {
				avif: { sha256: '', bytes: 0, quality: 0, ssim2: 0 },
				webp: { sha256: '', bytes: 0, quality: 0, ssim2: 0 }
			};
			for (const format of FORMATS) {
				const result = await encodeToTarget(
					reference,
					referencePath,
					format,
					options.targets[format],
					options.scorer
				);
				const hash = sha256(result.buffer);
				const dest = join(options.layout.outDir, `${file}-${width}.${format}`);
				const written = !isSameFile(dest, hash);
				if (written) {
					await writeAtomic(dest, result.buffer);
					optimized++;
				}
				const before = previous?.renditions?.[String(width)]?.[format]?.bytes ?? 0;
				variant[format] = {
					sha256: hash,
					bytes: result.buffer.length,
					quality: result.quality,
					ssim2: round2(result.ssim2)
				};
				renditions.push({
					width,
					format,
					quality: result.quality,
					ssim2: round2(result.ssim2),
					bytes: result.buffer.length,
					previousBytes: before,
					written
				});
				bytes += result.buffer.length;
				previousBytes += before;
				ssim2Min = Math.min(ssim2Min, result.ssim2);
			}
			record.renditions[String(width)] = variant;
		} finally {
			await unlink(referencePath).catch(() => {});
		}
	}

	options.manifest.heroes[file] = record;
	return {
		kind: 'hero',
		optimized,
		file,
		reason: check.reason,
		renditions,
		bytes,
		previousBytes,
		ssim2Min: round2(ssim2Min)
	};
}

// --- standalone web images ------------------------------------------------------------

export function encodeFormatFor(path: string): EncodeFormat | null {
	const ext = extname(path).toLowerCase();
	if (ext === '.jpg' || ext === '.jpeg') return 'jpeg';
	if (ext === '.webp') return 'webp';
	if (ext === '.avif') return 'avif';
	return null;
}

export interface StandaloneOptions {
	layout: ImageLayout;
	manifest: ImageManifest;
	scorer: Ssimulacra2Scorer;
	tmpDir: string;
	targets: TargetMap;
	force: boolean;
}

/** Re-encodes a web-static image in place, keeping it only when it gets meaningfully smaller. */
export async function optimizeStandalone(
	absPath: string,
	options: StandaloneOptions
): Promise<StandaloneOutcome | SkipOutcome> {
	const format = encodeFormatFor(absPath);
	const key = manifestKey(options.layout, absPath);
	if (!format) return { kind: 'skip', path: key, reason: 'not an optimizable image format' };

	const before = readFileSync(absPath);
	const beforeHash = sha256(before);
	if (!options.force && options.manifest.standalone[key]?.sha256 === beforeHash) {
		return { kind: 'skip', path: key, reason: 'up to date' };
	}

	const reference = await sharp(absPath).rotate().toColourspace('srgb').png().toBuffer();
	const referencePath = join(
		options.tmpDir,
		`standalone-${sha256(Buffer.from(key)).slice(0, 12)}.png`
	);
	await writeFile(referencePath, reference);
	let result: EncodeResult;
	try {
		result = await encodeToTarget(
			reference,
			referencePath,
			format,
			options.targets[format],
			options.scorer
		);
	} finally {
		await unlink(referencePath).catch(() => {});
	}

	const threshold = Math.max(512, Math.floor(before.length * 0.02));
	if (before.length - result.buffer.length >= threshold) {
		const hash = sha256(result.buffer);
		if (!isSameFile(absPath, hash)) await writeAtomic(absPath, result.buffer);
		options.manifest.standalone[key] = {
			sha256: hash,
			bytes: result.buffer.length,
			ssim2: round2(result.ssim2)
		};
		return {
			kind: 'standalone',
			optimized: 1,
			path: key,
			reason: `q${result.quality}`,
			bytes: result.buffer.length,
			beforeBytes: before.length,
			quality: result.quality,
			ssim2: round2(result.ssim2)
		};
	}

	options.manifest.standalone[key] = { sha256: beforeHash, bytes: before.length, ssim2: 100 };
	return {
		kind: 'standalone',
		optimized: 0,
		path: key,
		reason: 'already smaller than any target-quality encode',
		bytes: before.length,
		beforeBytes: before.length,
		quality: null,
		ssim2: 100
	};
}

// --- path routing ---------------------------------------------------------------------

export interface PathClassification {
	kind: 'hero' | 'standalone' | 'skip';
	abs?: string;
	heroFile?: string;
	reason: string;
}

function resolveInput(input: string, layout: ImageLayout): string | null {
	const direct = resolve(input);
	if (existsSync(direct)) return direct;
	const fromRepo = resolve(layout.repoRoot, input);
	if (existsSync(fromRepo)) return fromRepo;
	const fromWeb = resolve(layout.webRoot, input);
	if (existsSync(fromWeb)) return fromWeb;
	return null;
}

/** `web/static/img/models/foo-960.webp` → `foo`, else null. Lexical, so missing files route too. */
function renditionHero(abs: string, layout: ImageLayout): string | null {
	if (dirname(abs) !== layout.outDir) return null;
	const match = /^(.+)-(\d+)\.(webp|avif)$/.exec(basename(abs));
	return match ? match[1] : null;
}

/** Routes a CLI path to a showcase hero, a standalone static image, or a clean skip. */
export function classifyPath(
	input: string,
	layout: ImageLayout,
	catalog: Set<string>
): PathClassification {
	const abs = resolveInput(input, layout);
	// A deleted rendition still names work to redo from the master; every other missing path skips.
	const candidates = abs
		? [abs]
		: [resolve(layout.repoRoot, input), resolve(layout.webRoot, input)];
	const rendition = candidates.map((candidate) => renditionHero(candidate, layout)).find(Boolean);
	if (rendition) {
		if (!catalog.has(rendition)) {
			return { kind: 'skip', reason: `rendition of an uncatalogued model (${rendition})` };
		}
		return { kind: 'hero', abs: abs ?? candidates[0], heroFile: rendition, reason: 'rendition' };
	}
	if (!abs) return { kind: 'skip', reason: 'path does not exist (deleted or untracked)' };

	const repoRelative = relative(layout.repoRoot, abs).split(sep).join('/');
	if (repoRelative.startsWith('web/tests/') || repoRelative.includes('node_modules/')) {
		return { kind: 'skip', reason: 'test and dependency files are never optimized' };
	}
	if (abs.startsWith(layout.assetsDir + sep) && extname(abs).toLowerCase() === '.jpg') {
		const file = abs.slice(layout.assetsDir.length + 1, -'.jpg'.length);
		if (!catalog.has(file))
			return { kind: 'skip', reason: `master not referenced by any catalog entry (${file})` };
		return { kind: 'hero', abs, heroFile: file, reason: 'master photo' };
	}
	if (abs.startsWith(layout.outDir + sep)) {
		return { kind: 'skip', reason: 'unrecognized file in the generated img/models directory' };
	}
	if (abs.startsWith(layout.staticDir + sep) && encodeFormatFor(abs)) {
		return { kind: 'standalone', abs, reason: 'static image' };
	}
	return { kind: 'skip', reason: 'not a hero master, model rendition, or static image' };
}

/** Every standalone web image under static/ except the generated img/models renditions. */
export function scanStandaloneImages(layout: ImageLayout): string[] {
	const outDir = layout.outDir + sep;
	const found: string[] = [];
	const walk = (dir: string): void => {
		if (!existsSync(dir)) return;
		for (const entry of readdirSync(dir, { withFileTypes: true })) {
			const full = join(dir, entry.name);
			if (entry.isDirectory()) {
				if (full === layout.outDir || full.startsWith(outDir)) continue;
				walk(full);
			} else if (encodeFormatFor(full)) {
				found.push(full);
			}
		}
	};
	walk(layout.staticDir);
	return found.sort();
}

/** Drops manifest entries for catalog photos and static files that no longer exist. */
export function pruneManifest(
	manifest: ImageManifest,
	layout: ImageLayout,
	catalog: Set<string>
): string[] {
	const pruned: string[] = [];
	for (const file of Object.keys(manifest.heroes)) {
		if (!catalog.has(file)) {
			delete manifest.heroes[file];
			pruned.push(`heroes/${file}`);
		}
	}
	for (const key of Object.keys(manifest.standalone)) {
		if (!existsSync(join(layout.repoRoot, key))) {
			delete manifest.standalone[key];
			pruned.push(key);
		}
	}
	return pruned;
}

// --- concurrency ----------------------------------------------------------------------

/**
 * Runs `worker` over `items` with a bounded pool, preserving input order in the results.
 * `onSettled` runs on the main thread after each item, which is where the manifest is
 * checkpointed: a long full pass stays resumable when the run is interrupted.
 */
export async function runPool<T, R>(
	items: readonly T[],
	concurrency: number,
	worker: (item: T, index: number) => Promise<R>,
	onSettled?: (result: R, done: number, total: number) => Promise<void> | void
): Promise<R[]> {
	const results = new Array<R>(items.length);
	let next = 0;
	let done = 0;
	const runners = Array.from(
		{ length: Math.max(1, Math.min(concurrency, items.length)) },
		async () => {
			for (;;) {
				const index = next++;
				if (index >= items.length) return;
				const result = await worker(items[index], index);
				results[index] = result;
				await onSettled?.(result, ++done, items.length);
			}
		}
	);
	// Settle every runner before surfacing a failure: a rejected runner stops pulling new items, but
	// the work already in flight has to finish before the caller deletes the scratch directory.
	const settled = await Promise.allSettled(runners);
	const failed = settled.find(
		(result): result is PromiseRejectedResult => result.status === 'rejected'
	);
	if (failed) throw failed.reason;
	return results;
}
