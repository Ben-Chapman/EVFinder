import tailwindcss from '@tailwindcss/vite';
import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
	const env = loadEnv(mode, '.', 'EVF_');
	const apiTarget = env.EVF_API_ORIGIN || 'http://127.0.0.1:8000';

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
			proxy: {
				'/api': {
					target: apiTarget,
					changeOrigin: false
				}
			}
		}
	};
});
