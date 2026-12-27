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

import { realpathSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const rootDir = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);

// Resolve prettier-plugin-svelte from the active Prettier install (covers pre-commit's
// isolated node env even when web/node_modules is absent), falling back to web/node_modules
// for editors and repo-root invocations.
function resolveSveltePlugin() {
	const searchPaths = [];
	if (process.argv[1]) {
		try {
			searchPaths.push(dirname(realpathSync(process.argv[1])));
		} catch {
			// Ignore non-filesystem argv[1] values (e.g. editor hosts).
		}
	}
	searchPaths.push(resolve(rootDir, 'web/node_modules'));
	try {
		return require.resolve('prettier-plugin-svelte', { paths: searchPaths });
	} catch {
		return 'prettier-plugin-svelte';
	}
}

export default {
	useTabs: true,
	singleQuote: true,
	trailingComma: 'none',
	printWidth: 100,
	plugins: [resolveSveltePlugin()],
	overrides: [
		{
			files: '*.svelte',
			options: {
				parser: 'svelte'
			}
		}
	]
};
