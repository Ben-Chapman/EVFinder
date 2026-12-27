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

// Perceptual optimizer entry point.
//   node scripts/optimize-images.ts --all
//   node scripts/optimize-images.ts --all --summary-md report.md
//   node scripts/optimize-images.ts web/assets/heroes/2023-audi-q4-etron-1.jpg
//   node scripts/optimize-images.ts web/static/promo.jpg --force
//
// Encodes every showcase rendition (480/960/1600w avif + webp) down to the lowest quality that
// still clears its format's SSIMULACRA2 floor (avif 75 / webp 72 / jpeg 75 by default), and
// re-encodes standalone web images at the same floors.
// Idempotent by SHA-256 manifest: an already-optimized tree costs 0 writes and exits 0.
// sharp encodes queue on the libuv threadpool, so export UV_THREADPOOL_SIZE >= --concurrency.
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import os, { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
	DEFAULT_TARGETS,
	Ssimulacra2Scorer,
	catalogHeroFiles,
	classifyPath,
	defaultLayout,
	normalizeTargets,
	optimizeHero,
	optimizeStandalone,
	pruneManifest,
	readManifest,
	runPool,
	scanStandaloneImages,
	writeManifest,
	type ImageLayout,
	type ImageManifest,
	type Outcome,
	type TargetMap
} from './lib/image-optimizer.ts';

/** Renders a target map for logs and usage text. */
function targetText(targets: TargetMap): string {
	return `avif ${targets.avif} / webp ${targets.webp} / jpeg ${targets.jpeg}`;
}

/**
 * The global target map advances only after a complete `--all` pass has settled every hero: a
 * subset or interrupted run records the renditions it did encode, but must never claim the heroes
 * it never reached already sit at the new floors.
 */
export function nextTargets(recorded: TargetMap, active: TargetMap, complete: boolean): TargetMap {
	return normalizeTargets(complete ? active : recorded);
}

const USAGE = `Usage: node scripts/optimize-images.ts [options] [paths...]

  --all                  optimize every catalog showcase hero + standalone static image
  --force                re-optimize even when the manifest SHA-256 already matches
  --target <number>      uniform SSIMULACRA2 floor for every format (default: ${targetText(DEFAULT_TARGETS)})
  --concurrency <number> worker pool size (default min(4, cpus))
  --summary-md <path>    write a Markdown summary table
  --                     treat every following argument as a path

Paths may be repo-relative (web/assets/heroes/foo.jpg), web-relative (static/promo.jpg), or absolute.`;

const CHECKPOINT_INTERVAL_MS = 20_000;

interface CliOptions {
	paths: string[];
	all: boolean;
	force: boolean;
	target: number | null;
	concurrency: number;
	summaryMd: string | null;
}

/**
 * Reads an option's value and reports whether it consumed the next argv entry: `--flag=value`
 * carries its own value, so the loop must not skip the argument that follows it.
 */
function optionValue(
	argv: string[],
	index: number,
	flag: string
): { value: string; consumedNext: boolean } {
	const arg = argv[index];
	const equals = arg.indexOf('=');
	if (equals >= 0) return { value: arg.slice(equals + 1), consumedNext: false };
	const value = argv[index + 1];
	if (value === undefined) throw new Error(`${flag} requires a value`);
	return { value, consumedNext: true };
}

/** Exported for the unit tests: routing is where a `--flag=value` form used to eat a path. */
export function parseArgs(argv: string[]): CliOptions {
	const options: CliOptions = {
		paths: [],
		all: false,
		force: false,
		target: null,
		concurrency: Math.min(4, os.cpus().length),
		summaryMd: null
	};
	for (let i = 0; i < argv.length; i++) {
		const arg = argv[i];
		if (arg === '--') {
			options.paths.push(...argv.slice(i + 1));
			break;
		}
		if (arg === '--all') options.all = true;
		else if (arg === '--force') options.force = true;
		else if (arg === '--target' || arg.startsWith('--target=')) {
			const option = optionValue(argv, i, '--target');
			options.target = Number(option.value);
			if (option.consumedNext) i++;
		} else if (arg === '--concurrency' || arg.startsWith('--concurrency=')) {
			const option = optionValue(argv, i, '--concurrency');
			options.concurrency = Math.floor(Number(option.value));
			if (option.consumedNext) i++;
		} else if (arg === '--summary-md' || arg.startsWith('--summary-md=')) {
			const option = optionValue(argv, i, '--summary-md');
			options.summaryMd = option.value;
			if (option.consumedNext) i++;
		} else if (arg.startsWith('-')) throw new Error(`Unknown option: ${arg}`);
		else options.paths.push(arg);
	}
	if (
		options.target !== null &&
		(!Number.isFinite(options.target) || options.target <= 0 || options.target > 100)
	) {
		throw new Error(`--target must be a number in (0, 100], got ${options.target}`);
	}
	if (!Number.isFinite(options.concurrency) || options.concurrency < 1) {
		throw new Error(`--concurrency must be a positive integer, got ${options.concurrency}`);
	}
	return options;
}

type WorkItem =
	| { kind: 'hero'; file: string }
	| { kind: 'standalone'; abs: string }
	| { kind: 'skip'; path: string; reason: string };

function planWork(
	options: CliOptions,
	layout: ImageLayout,
	catalog: Set<string>,
	manifest: ImageManifest
): WorkItem[] {
	if (options.all) {
		const items: WorkItem[] = [...catalog].sort().map((file) => ({ kind: 'hero', file }));
		for (const abs of scanStandaloneImages(layout)) items.push({ kind: 'standalone', abs });
		const pruned = pruneManifest(manifest, layout, catalog);
		if (pruned.length > 0) {
			console.log(
				`pruned ${pruned.length} stale manifest entr${pruned.length === 1 ? 'y' : 'ies'}`
			);
		}
		return items;
	}

	const items: WorkItem[] = [];
	const seen = new Set<string>();
	for (const input of options.paths) {
		const routed = classifyPath(input, layout, catalog);
		if (routed.kind === 'skip') {
			items.push({ kind: 'skip', path: input, reason: routed.reason });
			continue;
		}
		const key = routed.kind === 'hero' ? `hero:${routed.heroFile}` : `file:${routed.abs}`;
		if (seen.has(key)) continue;
		seen.add(key);
		items.push(
			routed.kind === 'hero'
				? { kind: 'hero', file: routed.heroFile ?? '' }
				: { kind: 'standalone', abs: routed.abs ?? '' }
		);
	}
	return items;
}

function percent(before: number, after: number): string {
	if (before <= 0) return 'new';
	return `${(((after - before) / before) * 100).toFixed(1)}%`;
}

interface Row {
	image: string;
	rendition: string;
	before: number;
	after: number;
	quality: number | null;
	ssim2: number;
}

function collectRows(outcomes: Outcome[]): Row[] {
	const rows: Row[] = [];
	for (const outcome of outcomes) {
		if (outcome.kind === 'skip') continue;
		if (outcome.kind === 'standalone') {
			if (outcome.optimized === 0) continue;
			rows.push({
				image: outcome.path,
				rendition: 'standalone',
				before: outcome.beforeBytes,
				after: outcome.bytes,
				quality: outcome.quality,
				ssim2: outcome.ssim2
			});
			continue;
		}
		for (const rendition of outcome.renditions) {
			if (!rendition.written && rendition.bytes === rendition.previousBytes) continue;
			rows.push({
				image: outcome.file,
				rendition: `${rendition.width}w ${rendition.format}`,
				before: rendition.previousBytes,
				after: rendition.bytes,
				quality: rendition.quality,
				ssim2: rendition.ssim2
			});
		}
	}
	return rows;
}

function scoreStats(rows: Row[]): { min: number; median: number; max: number } {
	const scores = rows.map((row) => row.ssim2).sort((a, b) => a - b);
	return {
		min: scores[0] ?? 0,
		median: scores[Math.floor(scores.length / 2)] ?? 0,
		max: scores.at(-1) ?? 0
	};
}

function markdown(rows: Row[]): string {
	if (rows.length === 0) return 'All committed images are already optimized - no changes needed.\n';
	const header =
		'| Image | Rendition | Before (B) | After (B) | Δ | Quality | SSIMULACRA2 |\n| --- | --- | --- | --- | --- | --- | --- |';
	const body = rows.map(
		(row) =>
			`| ${row.image} | ${row.rendition} | ${row.before} | ${row.after} | ${percent(row.before, row.after)} | ${row.quality ?? '-'} | ${row.ssim2} |`
	);
	const before = rows.reduce((total, row) => total + row.before, 0);
	const after = rows.reduce((total, row) => total + row.after, 0);
	const stats = scoreStats(rows);
	body.push('');
	body.push(`Totals: **${before} B → ${after} B** (${percent(before, after)}).`);
	body.push(`SSIMULACRA2 min ${stats.min} / median ${stats.median} / max ${stats.max}.`);
	return `${header}\n${body.join('\n')}\n`;
}

async function main(): Promise<void> {
	const started = performance.now();
	const options = parseArgs(process.argv.slice(2));
	if (!options.all && options.paths.length === 0) {
		console.log(USAGE);
		return;
	}

	const layout = defaultLayout(resolve(import.meta.dirname, '..'));
	const catalog = catalogHeroFiles(layout.catalogDir);
	const manifest = readManifest(layout.manifestPath);
	const targets: TargetMap =
		options.target === null
			? DEFAULT_TARGETS
			: { avif: options.target, webp: options.target, jpeg: options.target };
	const active = targetText(targets);
	const recorded = targetText(manifest.targets);
	console.log(
		`SSIMULACRA2 targets: ${active}${recorded === active ? '' : ` (manifest recorded ${recorded}, so recorded renditions are re-encoded)`}`
	);

	const items = planWork(options, layout, catalog, manifest);
	if (items.length === 0) {
		console.log('Nothing to do.');
		return;
	}
	// checkHero compares the targets recorded in the manifest against the active ones, so the
	// recorded map is left alone until the run has settled every hero it was asked to touch.

	const scratch = await mkdtemp(join(tmpdir(), 'evfinder-optimize-'));
	const scorer = new Ssimulacra2Scorer(scratch);
	console.log(
		`optimizing ${items.length} item${items.length === 1 ? '' : 's'} (targets ${active}, concurrency ${options.concurrency})`
	);

	// A full pass runs for an hour on the 65-photo catalog, so completed work is recorded as it
	// lands; an interrupted run resumes from the manifest instead of re-encoding everything.
	let lastCheckpoint = 0;
	let manifestWritten = false;
	const checkpoint = async (done: number, total: number): Promise<void> => {
		if (Date.now() - lastCheckpoint < CHECKPOINT_INTERVAL_MS) return;
		lastCheckpoint = Date.now();
		manifestWritten = (await writeManifest(layout.manifestPath, manifest)) || manifestWritten;
		console.log(`checkpoint: ${done}/${total} items recorded`);
	};

	try {
		const outcomes = await runPool(
			items,
			options.concurrency,
			async (item): Promise<Outcome> => {
				if (item.kind === 'skip') return { kind: 'skip', path: item.path, reason: item.reason };
				const shared = { layout, manifest, scorer, tmpDir: scratch, targets, force: options.force };
				if (item.kind === 'hero') {
					const outcome = await optimizeHero(item.file, shared);
					console.log(
						outcome.optimized === 0 && outcome.reason === 'up to date'
							? `skip hero ${outcome.file}: up to date`
							: `optimized hero ${outcome.file}: ${outcome.optimized} files written (${outcome.reason}), ${outcome.previousBytes} → ${outcome.bytes} B, ssim2 min ${outcome.ssim2Min}`
					);
					return outcome;
				}
				const outcome = await optimizeStandalone(item.abs, shared);
				console.log(
					outcome.kind === 'skip' || outcome.optimized === 0
						? `skip ${outcome.path}: ${outcome.reason}`
						: `optimized ${outcome.path}: ${outcome.beforeBytes} → ${outcome.bytes} B (${percent(outcome.beforeBytes, outcome.bytes)}), q${outcome.quality}, ssim2 ${outcome.ssim2}`
				);
				return outcome;
			},
			(_outcome, done, total) => checkpoint(done, total)
		);

		manifest.targets = nextTargets(manifest.targets, targets, options.all);
		manifestWritten = (await writeManifest(layout.manifestPath, manifest)) || manifestWritten;
		const rows = collectRows(outcomes);
		const files = outcomes.filter(
			(outcome) => outcome.kind !== 'skip' && outcome.optimized > 0
		).length;
		const renditionFiles = outcomes.reduce(
			(total, outcome) => total + (outcome.kind === 'hero' ? outcome.optimized : 0),
			0
		);
		const standaloneFiles = outcomes.reduce(
			(total, outcome) => total + (outcome.kind === 'standalone' ? outcome.optimized : 0),
			0
		);
		const unchanged = outcomes.filter(
			(outcome) => outcome.kind === 'skip' || outcome.optimized === 0
		).length;

		if (rows.length === 0) {
			console.log('All committed images are already optimized - no changes needed.');
		} else {
			const before = rows.reduce((total, row) => total + row.before, 0);
			const after = rows.reduce((total, row) => total + row.after, 0);
			const stats = scoreStats(rows);
			console.log(
				`\ntotals: ${before} → ${after} B (${percent(before, after)}), ${files} images, ${renditionFiles} renditions + ${standaloneFiles} standalone files written`
			);
			console.log(`SSIMULACRA2 min ${stats.min} / median ${stats.median} / max ${stats.max}`);
		}
		console.log(
			`manifest ${manifestWritten ? 'updated' : 'unchanged'}; unchanged items: ${unchanged}; runtime ${((performance.now() - started) / 1000).toFixed(1)}s`
		);

		if (options.summaryMd) {
			const path = resolve(options.summaryMd);
			await mkdir(dirname(path), { recursive: true });
			await writeFile(path, markdown(rows));
			console.log(`summary written to ${path}`);
		}
	} finally {
		await rm(scratch, { recursive: true, force: true });
	}
}

// Importing this module (the unit tests pull in parseArgs) must never start a run.
if (process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	main().catch((error: unknown) => {
		console.error(`optimize-images failed: ${(error as Error).message}`);
		process.exitCode = 1;
	});
}
