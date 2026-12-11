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

import { svelte } from '@sveltejs/vite-plugin-svelte';
import { resolve } from 'node:path';
import { defineConfig } from 'vitest/config';

export default defineConfig({
	plugins: [
		svelte({
			compilerOptions: {
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			}
		})
	],
	resolve: {
		alias: {
			'#lib': resolve(import.meta.dirname, 'src/lib')
		},
		conditions: ['browser']
	},
	test: {
		environment: 'jsdom',
		setupFiles: ['tests/unit/setup.ts'],
		include: ['tests/unit/**/*.test.ts'],
		coverage: {
			provider: 'v8',
			include: [
				'src/lib/api/client.ts',
				'src/lib/api/mappers.ts',
				'src/lib/format/**/*.ts',
				'src/lib/state/**/*.ts',
				'src/lib/url/**/*.ts',
				'src/lib/vin/**/*.ts'
			],
			exclude: ['src/lib/api/schema.generated.ts'],
			reporter: ['text', 'json-summary'],
			thresholds: {
				lines: 80,
				branches: 75,
				'src/lib/**/*.ts': {
					lines: 70,
					perFile: true
				}
			}
		}
	}
});
