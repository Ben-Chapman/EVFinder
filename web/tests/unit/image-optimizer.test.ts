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

// Perceptual optimizer contract: six renditions per hero at the per-format SSIMULACRA2
// floors, a master that never changes, and SHA-256 idempotency for heroes and standalone images.
// Fixtures are real photos shrunk into a throwaway workspace; no repo asset is written.
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import sharp from 'sharp';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
	DEFAULT_TARGETS,
	FORMATS,
	SEARCH,
	Ssimulacra2Scorer,
	WIDTHS,
	checkHero,
	classifyPath,
	defaultLayout,
	emptyManifest,
	optimizeHero,
	optimizeStandalone,
	readManifest,
	runPool,
	scanStandaloneImages,
	serializeManifest,
	sha256,
	sha256File,
	writeManifest,
	type ImageLayout,
	type ImageManifest,
	type RenditionRecord,
	type TargetMap,
	type VariantRecord
} from '../../scripts/lib/image-optimizer.ts';
import { nextTargets, parseArgs } from '../../scripts/optimize-images.ts';

const REAL_MASTER = resolve(__dirname, '../../assets/heroes/2023-audi-q4-etron-1.jpg');
const HERO = 'fixture-hero-1';
const TARGETS = DEFAULT_TARGETS;
const HERO_TIMEOUT = 240_000;

let root: string;
let layout: ImageLayout;
let scorer: Ssimulacra2Scorer;
let manifest: ImageManifest;
let masterPath: string;
let masterSha: string;

async function photo(width: number, quality: number): Promise<Buffer> {
	return sharp(REAL_MASTER)
		.resize({ width, withoutEnlargement: true })
		.jpeg({ quality })
		.toBuffer();
}

async function runHero(force = false, targets: TargetMap = TARGETS) {
	return optimizeHero(HERO, { layout, manifest, scorer, tmpDir: layout.webRoot, targets, force });
}

beforeAll(async () => {
	root = await mkdtemp(join(tmpdir(), 'evfinder-optimizer-test-'));
	layout = defaultLayout(join(root, 'web'));
	await mkdir(layout.assetsDir, { recursive: true });
	await mkdir(layout.outDir, { recursive: true });
	await mkdir(layout.catalogDir, { recursive: true });
	await mkdir(join(layout.staticDir, 'brand'), { recursive: true });
	await mkdir(join(layout.webRoot, 'tests', 'fixtures'), { recursive: true });

	await writeFile(
		join(layout.catalogDir, 'fixture.yaml'),
		[
			'slug: fixture',
			'models:',
			'  - slug: "one"',
			'    showcase:',
			`      - {file: "${HERO}"}`
		].join('\n')
	);
	masterPath = join(layout.assetsDir, `${HERO}.jpg`);
	await writeFile(masterPath, await photo(400, 90));
	masterSha = sha256File(masterPath);

	// Standalone fixtures: what an unoptimized web asset looks like, plus paths we must never touch.
	await writeFile(join(layout.staticDir, 'promo.jpg'), await photo(400, 98));
	await writeFile(
		join(layout.staticDir, 'hero.webp'),
		await sharp(REAL_MASTER).resize({ width: 400 }).webp({ quality: 100 }).toBuffer()
	);
	await writeFile(
		join(layout.staticDir, 'brand', 'logo.svg'),
		'<svg xmlns="http://www.w3.org/2000/svg"/>'
	);
	await writeFile(
		join(layout.staticDir, 'favicon.png'),
		await sharp(REAL_MASTER).resize({ width: 32 }).png().toBuffer()
	);
	await writeFile(join(layout.webRoot, 'tests', 'fixtures', 'pic.jpg'), await photo(64, 90));

	scorer = new Ssimulacra2Scorer(root);
	manifest = readManifest(layout.manifestPath, TARGETS);
});

afterAll(async () => {
	await rm(root, { recursive: true, force: true });
});

describe('image optimizer path routing', () => {
	it('routes masters, renditions and static images, and skips everything else', () => {
		const catalog = new Set([HERO]);
		expect(classifyPath(masterPath, layout, catalog).kind).toBe('hero');
		expect(classifyPath(join(layout.outDir, `${HERO}-960.avif`), layout, catalog).heroFile).toBe(
			HERO
		);
		expect(classifyPath(join(layout.staticDir, 'promo.jpg'), layout, catalog).kind).toBe(
			'standalone'
		);

		expect(classifyPath(join(layout.staticDir, 'brand', 'logo.svg'), layout, catalog).kind).toBe(
			'skip'
		);
		expect(classifyPath(join(layout.staticDir, 'favicon.png'), layout, catalog).kind).toBe('skip');
		expect(
			classifyPath(join(layout.webRoot, 'tests', 'fixtures', 'pic.jpg'), layout, catalog).reason
		).toContain('never optimized');
		expect(
			classifyPath(join(layout.repoRoot, 'web/assets/heroes/deleted.jpg'), layout, catalog).reason
		).toContain('does not exist');
	});

	it('scans standalone static images but never the generated model renditions', () => {
		const found = scanStandaloneImages(layout).map((p) => p.slice(layout.webRoot.length + 1));
		expect(found).toEqual(['static/hero.webp', 'static/promo.jpg']);
	});
});

describe('per-format targets', () => {
	it('ships the approved floors and writes them with sorted keys', () => {
		expect(DEFAULT_TARGETS).toEqual({ avif: 75, webp: 72, jpeg: 75 });
		expect(serializeManifest(emptyManifest())).toContain(
			'"targets": {\n    "avif": 75,\n    "jpeg": 75,\n    "webp": 72\n  }'
		);
	});

	it('reads a manifest written before per-format targets as one uniform target', async () => {
		const legacy = join(root, 'legacy-manifest.json');
		await writeFile(
			legacy,
			JSON.stringify({ version: 1, targetSsim2: 85, heroes: {}, standalone: {} })
		);
		expect(readManifest(legacy).targets).toEqual({ avif: 85, webp: 85, jpeg: 85 });
		expect(readManifest(join(root, 'absent-manifest.json')).targets).toEqual(DEFAULT_TARGETS);
	});
});

describe('CLI arguments', () => {
	it('keeps the positional path that follows a --flag=value form', () => {
		expect(parseArgs(['--concurrency=4', 'web/static/a.jpg'])).toMatchObject({
			concurrency: 4,
			paths: ['web/static/a.jpg']
		});
		expect(parseArgs(['--target=80', 'web/static/b.jpg'])).toMatchObject({
			target: 80,
			paths: ['web/static/b.jpg']
		});
		expect(parseArgs(['--summary-md=out.md', 'web/static/c.jpg'])).toMatchObject({
			summaryMd: 'out.md',
			paths: ['web/static/c.jpg']
		});
		expect(parseArgs(['--concurrency', '4', 'web/static/d.jpg'])).toMatchObject({
			concurrency: 4,
			paths: ['web/static/d.jpg']
		});
		expect(parseArgs(['--target', '80', '--all'])).toMatchObject({
			target: 80,
			all: true,
			paths: []
		});
		expect(parseArgs(['--', '--all'])).toMatchObject({ all: false, paths: ['--all'] });
	});

	it('rejects unknown options, missing values and out-of-range numbers', () => {
		expect(() => parseArgs(['--nope'])).toThrow('Unknown option');
		expect(() => parseArgs(['--target'])).toThrow('--target requires a value');
		expect(() => parseArgs(['--target=0'])).toThrow('--target must be a number');
		expect(() => parseArgs(['--concurrency=0'])).toThrow(
			'--concurrency must be a positive integer'
		);
	});

	it('advances the recorded targets only for a complete --all pass', () => {
		const stricter: TargetMap = { avif: 80, webp: 80, jpeg: 80 };
		expect(nextTargets(TARGETS, stricter, false)).toEqual(TARGETS);
		expect(nextTargets(TARGETS, stricter, true)).toEqual(stricter);
	});
});

describe('worker pool', () => {
	it('settles in-flight workers before surfacing the first failure', async () => {
		const release = Promise.withResolvers<void>();
		const started = Promise.withResolvers<void>();
		let settled = false;
		const pool = runPool(['slow', 'boom'], 2, async (item) => {
			if (item === 'boom') {
				await started.promise;
				throw new Error('worker failed');
			}
			started.resolve();
			await release.promise;
			return item;
		});
		void pool.then(
			() => (settled = true),
			() => (settled = true)
		);

		// Let the failure propagate: an eager Promise.all would have settled the pool by now, while
		// the other worker is still parked inside its item. Microtask hops, never a clock.
		for (let hop = 0; hop < 10; hop += 1) await Promise.resolve();
		expect(settled).toBe(false);

		// The caller deletes the scratch directory as soon as the pool rejects, so the pool may only
		// reject once that parked worker is done.
		release.resolve();
		await expect(pool).rejects.toThrow('worker failed');
		expect(settled).toBe(true);
	});
});

describe('hero optimization', () => {
	it(
		'writes six renditions at the per-format target and leaves the master byte-for-byte untouched',
		async () => {
			const outcome = await runHero();
			expect(outcome.kind).toBe('hero');
			expect(outcome.optimized).toBe(6);
			expect(outcome.renditions).toHaveLength(WIDTHS.length * FORMATS.length);
			expect(sha256File(masterPath)).toBe(masterSha);

			for (const rendition of outcome.renditions) {
				const path = join(layout.outDir, `${HERO}-${rendition.width}.${rendition.format}`);
				const expected =
					manifest.heroes[HERO].renditions[String(rendition.width)][rendition.format];
				expect(sha256(await readFile(path))).toBe(expected.sha256);
				expect(rendition.bytes).toBe(expected.bytes);
				// Below the search ceiling the score must clear that format's floor; at it, it may not.
				if (rendition.quality < SEARCH[rendition.format].max) {
					expect(rendition.ssim2).toBeGreaterThanOrEqual(TARGETS[rendition.format]);
				}
			}
			expect(manifest.heroes[HERO].sourceSha256).toBe(masterSha);
			expect(manifest.targets).toEqual(TARGETS);
			expect(await writeManifest(layout.manifestPath, manifest)).toBe(true);
		},
		HERO_TIMEOUT
	);

	it(
		'is a complete no-op on the second run',
		async () => {
			const before = serializeManifest(manifest);
			const outcome = await runHero();
			expect(outcome.optimized).toBe(0);
			expect(outcome.renditions).toEqual([]);
			expect(serializeManifest(manifest)).toBe(before);
			expect(await writeManifest(layout.manifestPath, manifest)).toBe(false);
			expect(serializeManifest(readManifest(layout.manifestPath))).toBe(before);
		},
		HERO_TIMEOUT
	);

	it(
		'restoring a tampered rendition re-encodes it from the master',
		async () => {
			const path = join(layout.outDir, `${HERO}-960.webp`);
			const expected = manifest.heroes[HERO].renditions['960'].webp.sha256;
			await writeFile(
				path,
				await sharp({ create: { width: 8, height: 8, channels: 3, background: '#101820' } })
					.webp()
					.toBuffer()
			);
			const outcome = await runHero();
			expect(outcome.optimized).toBe(1);
			expect(outcome.renditions.filter((r) => r.written)).toHaveLength(1);
			expect(sha256File(path)).toBe(expected);
			expect(manifest.heroes[HERO].renditions['960'].webp.sha256).toBe(expected);
		},
		HERO_TIMEOUT
	);

	it(
		're-encodes every rendition when the recorded targets change, then lands on the same bytes',
		async () => {
			const shipped = manifest.heroes[HERO].renditions;
			const stricter: TargetMap = { avif: 80, webp: 80, jpeg: 80 };

			// Recorded targets still say the shipped floors, so a stricter run must redo all six.
			const tightened = await runHero(false, stricter);
			expect(tightened.optimized).toBe(6);
			expect(tightened.reason).toBe('targets changed');
			for (const rendition of tightened.renditions) {
				if (rendition.quality < SEARCH[rendition.format].max) {
					expect(rendition.ssim2).toBeGreaterThanOrEqual(stricter[rendition.format]);
				}
			}
			manifest.targets = { ...stricter };

			// Back to the shipped floors: the same trigger, and the bytes match the first pass.
			const restored = await runHero();
			expect(restored.optimized).toBe(6);
			expect(restored.reason).toBe('targets changed');
			for (const width of WIDTHS) {
				for (const format of FORMATS) {
					const path = join(layout.outDir, `${HERO}-${width}.${format}`);
					expect(sha256File(path)).toBe(shipped[String(width)][format].sha256);
				}
			}
			manifest.targets = { ...TARGETS };
		},
		HERO_TIMEOUT
	);

	it(
		'a partial --target run leaves the global map and every other hero pending',
		async () => {
			// A second catalogued hero with a hand-written record stands in for the heroes a
			// single-path run never touches; no encoding is needed to prove it stays pending.
			const other = 'fixture-hero-2';
			const otherMaster = join(layout.assetsDir, `${other}.jpg`);
			await writeFile(otherMaster, await readFile(masterPath));
			const renditions: Record<string, RenditionRecord> = {};
			for (const width of WIDTHS) {
				const variants: Record<string, VariantRecord> = {};
				for (const format of FORMATS) {
					const path = join(layout.outDir, `${other}-${width}.${format}`);
					await writeFile(path, Buffer.from(`${other}-${width}-${format}`));
					variants[format] = {
						sha256: sha256File(path),
						bytes: 4,
						quality: TARGETS[format],
						ssim2: TARGETS[format]
					};
				}
				renditions[String(width)] = { avif: variants.avif, webp: variants.webp };
			}
			manifest.heroes[other] = { sourceSha256: sha256File(otherMaster), renditions };
			const untouched = manifest.heroes[other];
			expect(checkHero(other, layout, manifest, TARGETS, false).needed).toBe(false);

			const shipped = manifest.heroes[HERO].renditions['480'].avif.sha256;
			const stricter: TargetMap = { avif: 80, webp: 80, jpeg: 80 };
			const outcome = await runHero(false, stricter);
			expect(outcome.reason).toBe('targets changed');

			// The run recorded only what it encoded: the global map and the other hero are untouched,
			// and that hero is still pending for a pass at the stricter floors.
			expect(manifest.targets).toEqual(TARGETS);
			expect(manifest.heroes[other]).toBe(untouched);
			expect(checkHero(other, layout, manifest, stricter, false)).toMatchObject({
				needed: true,
				reason: 'targets changed'
			});

			// Force the hero back onto the shipped floors: the encoders are deterministic, so the
			// bytes are the ones the full pass wrote.
			const restored = await runHero(true);
			expect(restored.optimized).toBe(6);
			expect(sha256File(join(layout.outDir, `${HERO}-480.avif`))).toBe(shipped);
			expect(manifest.targets).toEqual(TARGETS);
		},
		HERO_TIMEOUT
	);
});

describe('standalone static images', () => {
	it('shrinks an unoptimized jpg, records it in the manifest, then skips it', async () => {
		const path = join(layout.staticDir, 'promo.jpg');
		const beforeBytes = (await readFile(path)).length;
		const outcome = await optimizeStandalone(path, {
			layout,
			manifest,
			scorer,
			tmpDir: root,
			targets: TARGETS,
			force: false
		});

		expect(outcome.kind).toBe('standalone');
		if (outcome.kind !== 'standalone') return;
		expect(outcome.optimized).toBe(1);
		expect(outcome.bytes).toBeLessThan(beforeBytes);
		const record = manifest.standalone['web/static/promo.jpg'];
		expect(record.sha256).toBe(sha256(await readFile(path)));
		expect(record.bytes).toBe(outcome.bytes);

		const second = await optimizeStandalone(path, {
			layout,
			manifest,
			scorer,
			tmpDir: root,
			targets: TARGETS,
			force: false
		});
		expect(second.kind).toBe('skip');
		expect(sha256(await readFile(path))).toBe(record.sha256);
	});

	it('shrinks an unoptimized webp', async () => {
		const path = join(layout.staticDir, 'hero.webp');
		const beforeBytes = (await readFile(path)).length;
		const outcome = await optimizeStandalone(path, {
			layout,
			manifest,
			scorer,
			tmpDir: root,
			targets: TARGETS,
			force: false
		});
		expect(outcome.kind).toBe('standalone');
		if (outcome.kind !== 'standalone') return;
		expect(outcome.optimized).toBe(1);
		expect(outcome.bytes).toBeLessThan(beforeBytes);
		expect(manifest.standalone['web/static/hero.webp'].sha256).toBe(sha256(await readFile(path)));
	});
});
