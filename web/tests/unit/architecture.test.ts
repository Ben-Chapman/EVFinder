import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const WEB_SRC = resolve(__dirname, '../../src');

function walk(dir: string): string[] {
	const out: string[] = [];
	for (const entry of readdirSync(dir)) {
		const full = join(dir, entry);
		const st = statSync(full);
		if (st.isDirectory()) out.push(...walk(full));
		else out.push(full);
	}
	return out;
}

describe('web architecture boundaries (CAT-004, TST-001)', () => {
	const allSrcFiles = walk(WEB_SRC).filter((f) => /\.(ts|svelte|js)$/.test(f));

	it('never imports from the Python api/ tree, ships static /data/ loads, or cites private spec docs', () => {
		for (const file of allSrcFiles) {
			const text = readFileSync(file, 'utf8');
			expect(text, file).not.toMatch(/from\s+['"][^'"]*\/api\/evfinder/);
			expect(text, file).not.toContain('PrototypeBar');
			expect(text, file).not.toContain('/data/${');
			expect(text, file).not.toContain('simulateUpstreamDelay');
			expect(text, file).not.toMatch(/\b(ARCHITECTURE|REQUIREMENTS)\.md\b/);
			expect(text, file).not.toMatch(/docs\/(rewrite|private)/);
		}
	});

	it('holds no hardcoded make names or make slugs inside UI components (CAT-004)', () => {
		const uiFiles = allSrcFiles.filter(
			(f) => f.includes('/components/') || f.includes('/routes/')
		);
		const makePattern = /\b(hyundai|kia|ford|bmw|chevrolet|audi|cadillac|genesis|gmc|volkswagen)\b/i;

		for (const file of uiFiles) {
			// Strip comments before checking executable/template text
			const stripped = readFileSync(file, 'utf8')
				.replace(/\/\*[\s\S]*?\*\//g, '')
				.replace(/<!--[\s\S]*?-->/g, '')
				.replace(/(^|\s)\/\/.*$/gm, '');
			expect(stripped, `Hardcoded make name found in ${file}`).not.toMatch(makePattern);
		}
	});
});
