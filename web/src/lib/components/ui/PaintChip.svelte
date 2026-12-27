<script lang="ts">
	import type { Swatch } from '#lib/api/types.ts';

	// Flat paint chip: the listing's color as an example swatch (no gloss; the finish is named in text where
	// it matters), with an optional two-tone roof.
	let {
		swatch,
		size = 16,
		class: klass = ''
	}: { swatch: Pick<Swatch, 'hex' | 'roof'> | null; size?: number; class?: string } = $props();
</script>

{#if swatch}
	<span
		class="chip {klass}"
		style="--hex: {swatch.hex}; --s: {size}px; {swatch.roof ? `--roof: ${swatch.roof}` : ''}"
		class:two-tone={!!swatch.roof}
		aria-hidden="true"
	></span>
{:else}
	<span class="chip none {klass}" style="--s: {size}px" aria-hidden="true"></span>
{/if}

<style>
	/* Floats on its theme's --chip-shadow with no ring; the hairline (above any two-tone roof) keeps white
	   chips on light surfaces and black chips on dark ones from dissolving. */
	.chip {
		display: inline-block;
		flex: none;
		width: var(--s);
		height: var(--s);
		border-radius: 999px;
		background-color: var(--hex);
		box-shadow: var(--chip-shadow);
		position: relative;
		overflow: hidden;
	}
	.chip::after {
		content: '';
		position: absolute;
		inset: 0;
		z-index: 2;
		border-radius: inherit;
		box-shadow: inset 0 0 0 1px var(--chip-hairline);
	}
	.two-tone::before {
		content: '';
		position: absolute;
		inset: 0 0 62% 0;
		background: var(--roof);
		z-index: 1;
	}
	/* Paint not listed: a flat hatched disc, no elevation. */
	.none {
		background: repeating-linear-gradient(135deg, transparent 0 3px, var(--line-strong) 3px 4px);
		box-shadow: none;
	}
</style>
