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

import tailwindcss from '@tailwindcss/vite';
import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
	const env = loadEnv(mode, '.', 'EVF_');
	const apiTarget = env.EVF_API_ORIGIN || 'http://127.0.0.1:8000';
	const allowedHosts = env.EVF_ALLOWED_HOSTS
		? env.EVF_ALLOWED_HOSTS.split(',')
				.map((h) => h.trim())
				.filter(Boolean)
		: undefined;

	return {
		plugins: [
			tailwindcss(),
			sveltekit({
				compilerOptions: {
					// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
					runes: ({ filename }) =>
						filename.split(/[/\\]/).includes('node_modules') ? undefined : true
				},
				// Pure SPA bundle with root-relative asset paths served by FastAPI (OPS-001, SEO-002).
				paths: { relative: false },
				adapter: adapter({ fallback: '200.html', precompress: false })
			})
		],
		// MapLibre GL (~1.1 MB minified) is already its own chunk, dynamic-imported only by the Map view.
		build: { chunkSizeWarningLimit: 1200 },
		server: {
			host: true,
			port: 5180,
			strictPort: false,
			...(allowedHosts?.length ? { allowedHosts } : {}),
			proxy: {
				'/api': {
					target: apiTarget,
					changeOrigin: false
				}
			}
		},
		preview: {
			host: true,
			port: 5181,
			...(allowedHosts?.length ? { allowedHosts } : {}),
			proxy: {
				'/api': {
					target: apiTarget,
					changeOrigin: false
				}
			}
		}
	};
});
