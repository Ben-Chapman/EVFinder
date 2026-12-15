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

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const WEB_ROOT = resolve(__dirname, '../..');
const WEB_SRC = join(WEB_ROOT, 'src');

// Requirement IDs, decision-log section marks and narrative about who decided
// what belong in the private docs, never in public sources.
const PRIVATE_DOC_CITATION =
	/(?<![\w-])(?:MFR-[A-Z0-9]{2,3}|(?:UPS|API|RES|NFR|UX|URL|SRCH|TST|FLT|CAT|VIEW|OPS|HIST|DET|MSG|SEO|DOC|A11Y|ANL|SEC|PERF|CMP|BL)-\d{2,3})\b|\u00a7|\bowner[- ](?:approved|decision|directed|accepted)\b/i;
const SKIP_DIRS = new Set(['node_modules', '__screenshots__', 'raw']);

function walk(dir: string): string[] {
	const out: string[] = [];
	for (const entry of readdirSync(dir)) {
		if (SKIP_DIRS.has(entry)) continue;
		const full = join(dir, entry);
		const st = statSync(full);
		if (st.isDirectory()) out.push(...walk(full));
		else out.push(full);
	}
	return out;
}

describe('web architecture boundaries', () => {
	const allSrcFiles = walk(WEB_SRC).filter((f) => /\.(ts|svelte|js)$/.test(f));

	it('never imports from the Python api/ tree, ships static /data/ loads, or cites private docs', () => {
		for (const file of allSrcFiles) {
			const text = readFileSync(file, 'utf8');
			expect(text, file).not.toMatch(/from\s+['"][^'"]*\/api\/evfinder/);
			expect(text, file).not.toContain('PrototypeBar');
			expect(text, file).not.toContain('/data/${');
			expect(text, file).not.toContain('simulateUpstreamDelay');
			expect(text, file).not.toContain('cartocdn.com');
			expect(text, file).not.toMatch(/\b(ARCHITECTURE|REQUIREMENTS)\.md\b/);
			expect(text, file).not.toMatch(/docs\/(rewrite|private)/);
		}
	});

	it('carries no requirement IDs or decision citations in sources, tests, scripts or configs', () => {
		const configFiles = readdirSync(WEB_ROOT)
			.filter((f) => /\.(ts|js|mjs|json|ya?ml)$/.test(f) && f !== 'package-lock.json')
			.map((f) => join(WEB_ROOT, f));
		const files = [
			...['src', 'tests', 'scripts'].flatMap((d) => walk(join(WEB_ROOT, d))),
			...configFiles
		].filter((f) => /\.(ts|svelte|js|mjs|css|html|json|ya?ml)$/.test(f));
		const leaks = files.flatMap((file) =>
			readFileSync(file, 'utf8')
				.split('\n')
				.flatMap((line, i) => {
					const m = PRIVATE_DOC_CITATION.exec(line);
					return m ? [`${file.slice(WEB_ROOT.length + 1)}:${i + 1}: ${m[0]}`] : [];
				})
		);
		expect(leaks).toEqual([]);
	});

	it('holds no hardcoded make names or make slugs inside UI components', () => {
		const uiFiles = allSrcFiles.filter(
			(f) => f.includes('/components/') || f.includes('/routes/')
		);
		const makePattern = /\b(hyundai|kia|ford|bmw|chevrolet|audi|cadillac|genesis|gmc|honda|mini|nissan|volkswagen)\b/i;

		for (const file of uiFiles) {
			// Strip comments before checking executable/template text
			const stripped = readFileSync(file, 'utf8')
				.replace(/\/\*[\s\S]*?\*\//g, '')
				.replace(/<!--[\s\S]*?-->/g, '')
				.replace(/(^|\s)\/\/.*$/gm, '');
			expect(stripped, `Hardcoded make name found in ${file}`).not.toMatch(makePattern);
		}
	});

	it('enforces viewport zoom accessibility, Percy dev-only usage, and env-only secrets', () => {
		const webRoot = resolve(__dirname, '../..');
		const appHtml = readFileSync(join(webRoot, 'src/app.html'), 'utf8');
		expect(appHtml).toContain('width=device-width');
		expect(appHtml).not.toMatch(/maximum-scale/i);
		expect(appHtml).not.toMatch(/user-scalable\s*=\s*no/i);

		// Percy PR visual testing: devDependencies only, never shipped, and its
		// token comes from the CI environment (PERCY_TOKEN), never from a committed file.
		const approvedPercyDevDeps = ['@percy/cli', '@percy/playwright'];
		const pkg = JSON.parse(readFileSync(join(webRoot, 'package.json'), 'utf8')) as {
			dependencies?: Record<string, string>;
			devDependencies?: Record<string, string>;
		};
		const percyDevDeps = Object.keys(pkg.devDependencies ?? {}).filter((name) => /percy/i.test(name));
		expect(percyDevDeps.length).toBeGreaterThan(0);
		for (const name of percyDevDeps) {
			expect(approvedPercyDevDeps, `${name} is not an approved Percy package`).toContain(name);
		}
		expect(Object.keys(pkg.dependencies ?? {}).filter((name) => /percy/i.test(name))).toEqual([]);

		const percyYml = readFileSync(join(webRoot, '.percy.yml'), 'utf8');
		expect(percyYml, '.percy.yml must not hardcode a Percy token or secret').not.toMatch(
			/\b(?:token|secret|api[_-]?key|access[_-]?key)\s*:\s*(?!\$\{?)[^\s#]+/i
		);

		const bsYaml = readFileSync(join(webRoot, 'browserstack.yml'), 'utf8');
		expect(bsYaml).toContain('${BROWSERSTACK_USERNAME}');
		expect(bsYaml).toContain('${BROWSERSTACK_ACCESS_KEY}');
		expect(bsYaml).not.toMatch(/accessKey:\s*(?!\$\{BROWSERSTACK_ACCESS_KEY\})\S+/);
	});
});
