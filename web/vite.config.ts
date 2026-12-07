import tailwindcss from '@tailwindcss/vite';
import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

export default defineConfig({
	plugins: [
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			// Landing is prerendered; result routes are client-rendered from the SPA fallback.
			adapter: adapter({ fallback: '200.html', precompress: false })
		})
	],
	// MapLibre GL (~1.1 MB minified) is already its own chunk, dynamic-imported only by the Map view.
	build: { chunkSizeWarningLimit: 1200 },
	server: { host: true, port: 5180, strictPort: false },
	preview: { host: true, port: 5181 }
});
