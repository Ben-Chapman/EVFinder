<script lang="ts">
	import { phoneLandscape } from '#lib/state/ui.svelte.ts';

	let { overlay = false }: { overlay?: boolean } = $props();
	const year = new Date().getFullYear();
</script>

<!-- One centered band: two stacked lines below 768px, a single row from 768px up. -->
<footer
	data-phone-landscape={phoneLandscape.current ? '' : undefined}
	class="shrink-0 overflow-clip border-t border-line pt-2 pb-[max(6px,env(safe-area-inset-bottom))] text-[0.75rem] leading-tight text-ink-3 md:py-3 md:text-[0.8125rem] md:leading-snug {overlay
		? 'footer-overlay md:absolute md:inset-x-0 md:bottom-0 md:z-20 md:border-t-0 md:text-white/80 md:[text-shadow:0_1px_6px_rgb(0_0_0_/_0.55)]'
		: ''}"
>
	<div
		class="mx-auto flex max-w-[1240px] flex-col items-center justify-center gap-0.5 px-3 text-center md:flex-row md:gap-2 md:px-6"
	>
		<p class="num inline-flex items-center justify-center gap-1.5">
			<span>© 2022–{year} The EVFinder</span>
			<span aria-hidden="true">·</span>
			<a
				class="hit relative -m-1.5 inline-flex items-center justify-center rounded-md p-1.5 transition-colors focus-visible:ring-2 focus-visible:ring-[var(--focus)] focus-visible:outline-none {overlay
					? 'text-ink-2 hover:text-ink md:text-white/90 md:hover:text-white'
					: 'text-ink-2 hover:text-ink'}"
				href="https://github.com/Ben-Chapman/EVFinder"
				rel="noopener noreferrer"
				target="_blank"
				aria-label="The EVFinder on GitHub"
				title="GitHub"
			>
				<svg
					viewBox="0 0 16 16"
					width="16"
					height="16"
					fill="currentColor"
					class={overlay ? 'md:drop-shadow-[0_1px_4px_rgb(0_0_0_/_0.55)]' : undefined}
					aria-hidden="true"
					focusable="false"
				>
					<path
						d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"
					/>
				</svg>
			</a>
		</p>
		<span class="hidden md:inline" aria-hidden="true">·</span>
		<p>Not affiliated with or endorsed by any vehicle manufacturer.</p>
	</div>
</footer>

<style>
	/* Phone landscape (667x375, 844x390, 932x430): landing stage stacks the hero above the console,
	   so the overlay footer reverts to standard grounded surface contrast. Mirror via
	   data-phone-landscape so static Percy Cloud captures preserve grounded footer styling. */
	.footer-overlay[data-phone-landscape] {
		position: static;
		inset: auto;
		z-index: auto;
		border-top-width: 1px;
		color: var(--ink-3);
		text-shadow: none;
	}
	.footer-overlay[data-phone-landscape] a {
		color: var(--ink-2);
	}
	.footer-overlay[data-phone-landscape] a:hover {
		color: var(--ink);
	}
	.footer-overlay[data-phone-landscape] svg {
		filter: none;
	}
	@media (orientation: landscape) and (max-height: 500px) {
		.footer-overlay {
			position: static;
			inset: auto;
			z-index: auto;
			border-top-width: 1px;
			color: var(--ink-3);
			text-shadow: none;
		}
		.footer-overlay a {
			color: var(--ink-2);
		}
		.footer-overlay a:hover {
			color: var(--ink);
		}
		.footer-overlay svg {
			filter: none;
		}
	}
</style>
