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
