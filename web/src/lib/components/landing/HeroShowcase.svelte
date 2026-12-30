<script lang="ts">
	import { type Snippet, untrack } from 'svelte';
	import { cubicInOut } from 'svelte/easing';
	import type { CatalogModel } from '#lib/api/types.ts';
	import { catalog, photoSrc, photoSrcset } from '#lib/state/catalog.svelte.ts';
	import { landscape, phoneLandscape } from '#lib/state/ui.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';

	// Editorial showroom stage: one model full-bleed, morphing into a full-bleed varied-square
	// mosaic of 2–5 models on every viewport (portrait or landscape orientation).
	let {
		models,
		consoleClear = 0,
		children
	}: { models: string[]; consoleClear?: number; children?: Snippet } = $props();

	const list = $derived(
		models.map((k) => catalog.get(k)).filter((m): m is CatalogModel => m != null)
	);
	const single = $derived(list.length === 1);

	// Emptying the picker keeps the primary photo on a single full-bleed stage (the headline reverts
	// to the generic one) until another vehicle is picked.
	let retained = $state<CatalogModel[]>(untrack(() => list));
	$effect.pre(() => {
		if (list.length > 0) retained = list;
	});
	const shown = $derived(list.length > 0 ? list : retained.slice(0, 1));

	function prefersReducedMotion(): boolean {
		return (
			typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
		);
	}

	// Height-aware `sizes` per slot in each mosaic layout: accounts for both horizontal track share
	// and vertical `object-fit: cover` fill (~1.5x tile height for 3:2 photos) so 1x desktop square
	// and tall tiles never upscale a smaller rendition.
	const PORTRAIT_SIZES: Record<number, string[]> = {
		2: ['max(100vw, 60dvh)', 'max(100vw, 64dvh)'],
		3: ['max(100vw, 60dvh)', 'max(50vw, 56dvh)', 'max(50vw, 56dvh)'],
		4: ['max(100vw, 72dvh)', 'max(34vw, 44dvh)', 'max(34vw, 44dvh)', 'max(34vw, 44dvh)'],
		5: [
			'max(67vw, 68dvh)',
			'max(34vw, 34dvh)',
			'max(34vw, 34dvh)',
			'max(50vw, 52dvh)',
			'max(50vw, 52dvh)'
		]
	};
	const LANDSCAPE_SIZES: Record<number, string[]> = {
		2: ['max(50vw, 128dvh)', 'max(50vw, 128dvh)'],
		3: ['max(67vw, 128dvh)', 'max(34vw, 65dvh)', 'max(34vw, 65dvh)'],
		4: ['max(74vw, 128dvh)', 'max(26vw, 44dvh)', 'max(26vw, 44dvh)', 'max(26vw, 44dvh)'],
		5: [
			'max(52vw, 128dvh)',
			'max(25vw, 65dvh)',
			'max(25vw, 65dvh)',
			'max(25vw, 65dvh)',
			'max(25vw, 65dvh)'
		]
	};
	function tileSizes(count: number, slot: number, isLandscape: boolean): string {
		if (count < 2) return '100vw';
		return (isLandscape ? LANDSCAPE_SIZES : PORTRAIT_SIZES)[count]?.[slot] ?? '100vw';
	}

	function clearPinnedExitStyles(el: HTMLElement): void {
		delete el.dataset.exiting;
		el.style.removeProperty('position');
		el.style.removeProperty('left');
		el.style.removeProperty('top');
		el.style.removeProperty('right');
		el.style.removeProperty('bottom');
		el.style.removeProperty('width');
		el.style.removeProperty('height');
		el.style.removeProperty('z-index');
		el.style.removeProperty('pointer-events');
		el.style.removeProperty('grid-column');
		el.style.removeProperty('grid-row');
		el.style.removeProperty('transform');
	}

	/**
	 * Smoothly morphs surviving tiles between CSS Grid mosaic layouts (position + size with live
	 * object-fit: cover re-framing and zero aspect distortion).
	 */
	function tileMorph(
		node: Element,
		{ from, to }: { from: DOMRect; to: DOMRect },
		{ duration = 420 } = {}
	) {
		if (prefersReducedMotion()) return { duration: 0 };

		const dx = from.left - to.left;
		const dy = from.top - to.top;
		const dw = from.width - to.width;
		const dh = from.height - to.height;
		if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5 && Math.abs(dw) < 0.5 && Math.abs(dh) < 0.5) {
			return { duration: 0 };
		}

		const parent = node.parentElement;
		if (!parent) return { duration: 0 };
		const parentRect = parent.getBoundingClientRect();
		const fromX = from.left - parentRect.left;
		const fromY = from.top - parentRect.top;
		const toX = to.left - parentRect.left;
		const toY = to.top - parentRect.top;

		// Reset grid-column/grid-row to auto during the abspos morph so the containing block is
		// always `.slices`, never an explicit grid area with a non-zero origin.
		return {
			duration,
			easing: cubicInOut,
			css: (t: number) => {
				const left = fromX + (toX - fromX) * t;
				const top = fromY + (toY - fromY) * t;
				const width = from.width + (to.width - from.width) * t;
				const height = from.height + (to.height - from.height) * t;
				return `position: absolute; grid-column: auto; grid-row: auto; right: auto; bottom: auto; left: ${left}px; top: ${top}px; width: ${width}px; height: ${height}px; z-index: 2;`;
			}
		};
	}

	function tileEnter(node: Element, { duration = 420 } = {}) {
		if (node instanceof HTMLElement) clearPinnedExitStyles(node);
		if (prefersReducedMotion()) return { duration: 0 };
		return {
			duration,
			easing: cubicInOut,
			css: (t: number) => `opacity: ${t}; transform: scale(${0.94 + 0.06 * t});`
		};
	}

	function tileExit(node: Element, { duration = 300 } = {}) {
		if (prefersReducedMotion()) return { duration: 0 };
		if (node instanceof HTMLElement) {
			// Measure visual rect before cancelling any in-flight animations or Svelte's flip transform,
			// then take the exiting tile out of CSS Grid flow at its exact on-screen coordinates.
			const parent = node.parentElement;
			const rect = node.getBoundingClientRect();
			const parentRect = parent?.getBoundingClientRect();
			for (const anim of node.getAnimations()) anim.cancel();
			node.dataset.exiting = 'true';
			node.style.removeProperty('transform');
			node.style.position = 'absolute';
			node.style.gridColumn = 'auto';
			node.style.gridRow = 'auto';
			node.style.right = 'auto';
			node.style.bottom = 'auto';
			node.style.left = `${parentRect ? rect.left - parentRect.left : node.offsetLeft}px`;
			node.style.top = `${parentRect ? rect.top - parentRect.top : node.offsetTop}px`;
			node.style.width = `${rect.width}px`;
			node.style.height = `${rect.height}px`;
			node.style.zIndex = '1';
			node.style.pointerEvents = 'none';
			return {
				duration,
				easing: cubicInOut,
				css: (t: number) => `opacity: ${t}; transform: scale(${0.94 + 0.06 * t});`
			};
		}
		return { duration: 0 };
	}
</script>

<!-- data-mosaic-orientation / data-phone-landscape mirror reactive media queries (not only CSS
     @media) so live resizes and static full-page Percy Cloud captures resolve the same layout. -->
<section
	class="stage"
	data-slices={shown.length}
	data-multi={shown.length > 1 ? '' : undefined}
	data-mosaic-orientation={landscape.current ? 'landscape' : 'portrait'}
	data-phone-landscape={phoneLandscape.current ? '' : undefined}
	style={consoleClear > 0 ? `--console-clear: ${consoleClear}px` : undefined}
>
	<div class="media">
		<div class="slices" role="group" aria-label="Selected vehicles">
			{#each shown as m, i (m.key)}
				{@const photo = m.photos[0]}
				<figure
					class="slice"
					data-slot={i + 1}
					animate:tileMorph={{ duration: 420 }}
					in:tileEnter={{ duration: 420 }}
					out:tileExit={{ duration: 300 }}
				>
					{#if photo}
						{@const sizes = tileSizes(shown.length, i, landscape.current)}
						<picture>
							<source type="image/avif" srcset={photoSrcset(photo, 'avif')} {sizes} />
							<img
								src={photoSrc(photo, 960)}
								srcset={photoSrcset(photo)}
								{sizes}
								alt="{m.make} {plainName(m.model)}"
								style="object-position: {photo.focus}"
								loading={i === 0 ? 'eager' : 'lazy'}
								fetchpriority={i === 0 ? 'high' : 'auto'}
								decoding="async"
							/>
						</picture>
					{:else}
						<div
							class="poster"
							role="img"
							aria-label="{m.make} {plainName(m.model)} (no photo yet)"
						>
							<span class="display">{plainName(m.model)}</span>
						</div>
					{/if}
					{#if list.length > 1}
						<figcaption class="tile-caption" aria-hidden="true">
							<span class="display tile-make">{m.make}</span>
							<span class="display tile-name">{plainName(m.model)}</span>
						</figcaption>
					{/if}
				</figure>
			{/each}
		</div>
		<div class="scrim" class:multi-active={list.length > 1} aria-hidden="true"></div>
	</div>

	<div class="content">
		{#if list.length === 0}
			<div class="headline">
				<p class="label-micro kicker">Find your new</p>
				<h1 class="display title">
					<span class="model">Electric Vehicle</span>
				</h1>
			</div>
		{:else if single}
			<div class="headline">
				<p class="label-micro kicker">Find your new</p>
				<h1 class="display title">
					<span class="make">{list[0].make}</span>
					<span class="model">{plainName(list[0].model)}</span>
				</h1>
			</div>
		{:else}
			<h1 class="sr-only">
				Cross-shop · {list.length} EVs: {list
					.map((m) => `${m.make} ${plainName(m.model)}`)
					.join(', ')}
			</h1>
		{/if}
		{@render children?.()}
	</div>
</section>

<style>
	.stage {
		--photo-h: clamp(330px, 46dvh, 440px);
		/* Typography/padding scale for mosaic captions (raised on tablet and desktop below). */
		--k: 1;
		/* Clearance for bottom-row mosaic captions above the overlapping/floating SearchConsole. */
		--lift-base: 1.5rem;
		position: relative;
		display: flex;
		flex-direction: column;
		isolation: isolate;
	}
	.media {
		position: absolute;
		inset: 0 0 auto;
		z-index: 1;
		height: var(--photo-h);
		overflow: hidden;
		background: #07090c;
	}
	@media (min-width: 768px) {
		.stage {
			flex: 1 1 auto;
			min-height: max(540px, 100dvh);
		}
		.media {
			bottom: 0;
			height: auto;
		}
	}
	.slices {
		position: absolute;
		inset: 0;
		z-index: 1;
		isolation: isolate;
		display: flex;
		gap: 3px;
	}
	.slice {
		position: relative;
		flex: 1 1 0;
		min-width: 0;
		margin: 0;
		overflow: hidden;
		/* Caption roles; each mosaic layout below overrides them per slot. Padding and type are
		   multiplied by --k; --c-lift clears the SearchConsole that overlaps the mosaic's bottom edge. */
		--c-pt: 28px;
		--c-pr: 10px;
		--c-pb: 9px;
		--c-pl: 10px;
		--c-lift: 0px;
		--c-make: 0.72rem;
		--c-name: 1.125rem;
	}
	.slice picture {
		display: contents;
	}
	.slice img {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		object-fit: cover;
		transition: transform 0.9s var(--ease-snap);
	}
	.stage:not([data-multi]) .slice:hover img {
		transform: scale(1.02);
	}
	.tile-caption {
		position: absolute;
		inset: auto 0 0;
		z-index: 2;
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		padding: calc(var(--c-pt) * var(--k)) calc(var(--c-pr) * var(--k))
			calc(var(--c-pb) * var(--k) + var(--c-lift)) calc(var(--c-pl) * var(--k));
		color: #fff;
		pointer-events: none;
		background: linear-gradient(
			180deg,
			transparent 0%,
			rgb(6 8 11 / 0.56) 38%,
			rgb(6 8 11 / 0.88) 100%
		);
		transition: padding 320ms cubic-bezier(0.45, 0, 0.55, 1);
	}
	.tile-make {
		max-width: 100%;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: calc(var(--c-make) * var(--k));
		font-weight: 500;
		letter-spacing: 0.02em;
		line-height: 1.05;
		color: rgb(255 255 255 / 0.82);
		text-shadow: 0 1px 8px rgb(0 0 0 / 0.8);
		transition: font-size 320ms cubic-bezier(0.45, 0, 0.55, 1);
	}
	.tile-name {
		max-width: 100%;
		overflow: hidden;
		overflow-wrap: break-word;
		display: -webkit-box;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		-webkit-box-orient: vertical;
		font-size: calc(var(--c-name) * var(--k));
		font-weight: 700;
		letter-spacing: -0.005em;
		line-height: 1;
		text-shadow: 0 1px 12px rgb(0 0 0 / 0.82);
		transition: font-size 320ms cubic-bezier(0.45, 0, 0.55, 1);
	}
	.poster {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		background:
			repeating-linear-gradient(90deg, rgb(255 255 255 / 0.06) 0 1px, transparent 1px 12px),
			radial-gradient(120% 80% at 50% 30%, #222a35, #07090c);
	}
	.poster span {
		font-size: clamp(2rem, 8vw, 5rem);
		font-weight: 700;
		color: transparent;
		-webkit-text-stroke: 1px rgb(255 255 255 / 0.35);
		text-transform: uppercase;
		letter-spacing: 0.04em;
		text-align: center;
		line-height: 0.95;
		padding: 0 1rem;
	}
	.scrim {
		position: absolute;
		inset: 0;
		z-index: 2;
		pointer-events: none;
		background: linear-gradient(
			180deg,
			rgb(6 8 11 / 0.68) 0px,
			rgb(6 8 11 / 0.44) 56px,
			transparent 128px,
			transparent 68%,
			rgb(6 8 11 / 0.58) 100%
		);
	}
	.content {
		position: relative;
		z-index: 2;
		display: flex;
		flex: 1 1 auto;
		flex-direction: column;
		justify-content: flex-end;
	}
	.headline {
		display: flex;
		flex-direction: column;
		justify-content: flex-end;
		width: 100%;
		max-width: 1240px;
		min-height: var(--photo-h);
		margin: 0 auto;
		padding: 64px 20px 56px;
		color: #fff;
	}
	@media (min-width: 768px) {
		.headline {
			min-height: 0;
			padding: 80px 34px 22px;
		}
	}
	.kicker {
		color: #9df24a;
		text-shadow:
			0 1px 4px rgb(0 0 0 / 0.85),
			0 2px 12px rgb(0 0 0 / 0.6);
		font-size: 1rem;
	}
	.title {
		margin-top: 6px;
		line-height: 0.92;
		text-shadow: 0 2px 18px rgb(0 0 0 / 0.45);
	}
	.make {
		display: block;
		font-size: clamp(1.25rem, 3.2vw, 2rem);
		font-weight: 500;
		letter-spacing: 0.02em;
		color: rgb(255 255 255 / 0.86);
	}
	.model {
		display: block;
		font-size: clamp(3rem, 10vw, 7rem);
		font-weight: 700;
		letter-spacing: -0.005em;
	}
	/* Phones: the stage fills the space between header and footer. The photo and headline share
	   the stretchy first row; the console sits in the second row, pinned to the footer. */
	@media (max-width: 767px) {
		.stage {
			flex: 1 1 auto;
			display: grid;
			grid-template-columns: minmax(0, 1fr);
			grid-template-rows: minmax(220px, 1fr) auto;
		}
		.stage[data-multi] {
			grid-template-rows: minmax(340px, 1fr) auto;
		}
		.media {
			position: relative;
			inset: auto;
			grid-area: 1 / 1;
			height: auto;
		}
		.content {
			display: contents;
		}
		.headline {
			position: relative;
			z-index: 2;
			grid-area: 1 / 1;
			align-self: end;
			min-height: 0;
			padding-bottom: 40px;
		}
		.content > :global(:not(.headline):not(.sr-only)) {
			grid-area: 2 / 1;
		}
	}

	/* Phone landscape (667x375, 844x390, 932x430): keyed off data-phone-landscape (driven by the
	   reactive phoneLandscape MediaQuery) so both live browsers and static full-page Percy Cloud
	   snapshots stack the stage cleanly above the SearchConsole. */
	.stage[data-phone-landscape] {
		flex: 1 1 auto;
		min-height: 0;
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		grid-template-rows: clamp(280px, 84dvh, 356px) auto;
	}
	.stage[data-phone-landscape] .media {
		position: relative;
		inset: auto;
		grid-area: 1 / 1;
		height: auto;
	}
	.stage[data-phone-landscape] .content {
		display: contents;
	}
	.stage[data-phone-landscape] .headline {
		position: relative;
		z-index: 2;
		grid-area: 1 / 1;
		align-self: end;
		min-height: 0;
		padding: 64px 20px 38px;
	}
	.stage[data-phone-landscape] .content > :global(:not(.headline):not(.sr-only)) {
		grid-area: 2 / 1;
	}

	/* Multi-vehicle cross-shop (2–5 EVs): phones and tablet portrait (< 1024px, where the console
	   stacks into multiple rows) place the mosaic above the console; desktop and tablet landscape
	   (>= 1024px, sleek 1-row console) keep the mosaic full-bleed to the bottom of the viewport
	   behind the floating SearchConsole and overlay SiteFooter, lifting bottom-row captions clear. */
	@media (max-width: 1023px) {
		.stage[data-multi] {
			flex: 1 1 auto;
			min-height: 0;
			display: grid;
			grid-template-columns: minmax(0, 1fr);
			grid-template-rows: minmax(340px, 1fr) auto;
		}
		.stage[data-multi] .media {
			position: relative;
			inset: auto;
			grid-area: 1 / 1;
			height: auto;
		}
		.stage[data-multi] .content {
			display: contents;
		}
		.stage[data-multi] .content > :global(:not(.headline):not(.sr-only)) {
			grid-area: 2 / 1;
		}
	}
	@media (min-width: 768px) and (max-width: 1023px) {
		.stage[data-multi] {
			--k: 1.4;
			grid-template-rows: minmax(420px, 1fr) auto;
		}
	}
	.stage[data-multi] .poster span {
		display: none;
	}
	.scrim.multi-active {
		background: linear-gradient(
			180deg,
			rgb(6 8 11 / 0.68) 0px,
			rgb(6 8 11 / 0.44) 56px,
			transparent 128px
		);
	}

	/* Desktop & tablet landscape (>= 1024px, non-phone-landscape): full-bleed mosaic to viewport
	   bottom behind floating 1-row SearchConsole + overlay SiteFooter. */
	@media (min-width: 1024px) {
		.stage[data-multi] {
			--k: 1.4;
			--lift-base: var(--console-clear, 146px);
		}
		.stage[data-multi]:not([data-phone-landscape]) .scrim.multi-active {
			background: linear-gradient(
				180deg,
				rgb(6 8 11 / 0.68) 0px,
				rgb(6 8 11 / 0.44) 56px,
				transparent 128px,
				transparent calc(100% - 110px),
				rgb(6 8 11 / 0.62) 100%
			);
		}
	}
	@media (min-width: 1200px) and (min-height: 700px) {
		.stage[data-multi] {
			--k: 1.75;
		}
	}
	@media (min-width: 1600px) and (min-height: 900px) {
		.stage[data-multi] {
			--k: 2.1;
		}
	}
	.stage[data-multi][data-phone-landscape] {
		--k: 1;
		--lift-base: 1.5rem;
		grid-template-rows: clamp(280px, 84dvh, 356px) auto;
	}

	/* ---- Portrait mosaic (height >= width): phones and tablet portrait. ---- */

	/* 2 EVs: stacked 2-up (bottom row absorbs console clearance). */
	.stage[data-mosaic-orientation='portrait'][data-slices='2'] .slices {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr) minmax(0, 1.12fr);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='2'] .slice:not([data-exiting]) {
		--c-pt: 32px;
		--c-pr: 14px;
		--c-pb: 11px;
		--c-pl: 14px;
		--c-make: 0.8125rem;
		--c-name: clamp(1.35rem, 6.2vw, 1.65rem);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='2']
		.slice[data-slot='2']:not([data-exiting]) {
		--c-lift: var(--lift-base);
	}

	/* 3 EVs: 1 wide hero on top + 2 squares below. */
	.stage[data-mosaic-orientation='portrait'][data-slices='3'] .slices {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		grid-template-rows: minmax(0, 1.08fr) minmax(0, 1fr);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='3'] .slice:not([data-exiting]) {
		--c-pt: 28px;
		--c-pr: 10px;
		--c-pb: 10px;
		--c-pl: 10px;
		--c-lift: var(--lift-base);
		--c-make: 0.6875rem;
		--c-name: clamp(0.95rem, 4.4vw, 1.15rem);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='3']
		.slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 3;
		--c-pt: 32px;
		--c-pr: 14px;
		--c-pb: 11px;
		--c-pl: 14px;
		--c-lift: 0px;
		--c-make: 0.8125rem;
		--c-name: clamp(1.4rem, 6.4vw, 1.7rem);
	}

	/* 4 EVs: 1 large hero on top + 3 equal squares below. */
	.stage[data-mosaic-orientation='portrait'][data-slices='4'] .slices {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		grid-template-rows: minmax(0, 1.7fr) minmax(0, 1fr);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='4'] .slice:not([data-exiting]) {
		--c-pt: 24px;
		--c-pr: 7px;
		--c-pb: 10px;
		--c-pl: 7px;
		--c-lift: var(--lift-base);
		--c-make: 0.625rem;
		--c-name: clamp(0.75rem, 3.3vw, 0.875rem);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='4']
		.slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 4;
		--c-pt: 36px;
		--c-pr: 14px;
		--c-pb: 12px;
		--c-pl: 14px;
		--c-lift: 0px;
		--c-make: 0.875rem;
		--c-name: clamp(1.55rem, 7.2vw, 1.95rem);
	}

	/* 5 EVs: exact 6x7 Mondrian tiling (4x4, two 2x2, two 3x3). */
	.stage[data-mosaic-orientation='portrait'][data-slices='5'] .slices {
		display: grid;
		grid-template-columns: repeat(6, minmax(0, 1fr));
		grid-template-rows: repeat(7, minmax(0, 1fr));
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='5'] .slice:not([data-exiting]) {
		--c-pt: 28px;
		--c-pr: 10px;
		--c-pb: 10px;
		--c-pl: 10px;
		--c-lift: var(--lift-base);
		--c-make: 0.72rem;
		--c-name: clamp(0.95rem, 4.4vw, 1.125rem);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='5']
		.slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 5;
		grid-row: 1 / 5;
		--c-pt: 32px;
		--c-pr: 12px;
		--c-pb: 10px;
		--c-pl: 12px;
		--c-lift: 0px;
		--c-make: 0.8125rem;
		--c-name: clamp(1.25rem, 5.8vw, 1.55rem);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='5']
		.slice[data-slot='2']:not([data-exiting]),
	.stage[data-mosaic-orientation='portrait'][data-slices='5']
		.slice[data-slot='3']:not([data-exiting]) {
		grid-column: 5 / 7;
		--c-pt: 20px;
		--c-pr: 7px;
		--c-pb: 6px;
		--c-pl: 7px;
		--c-lift: 0px;
		--c-make: 0.625rem;
		--c-name: clamp(0.72rem, 3.1vw, 0.82rem);
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='5']
		.slice[data-slot='2']:not([data-exiting]) {
		grid-row: 1 / 3;
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='5']
		.slice[data-slot='3']:not([data-exiting]) {
		grid-row: 3 / 5;
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='5']
		.slice[data-slot='4']:not([data-exiting]) {
		grid-column: 1 / 4;
		grid-row: 5 / 8;
	}
	.stage[data-mosaic-orientation='portrait'][data-slices='5']
		.slice[data-slot='5']:not([data-exiting]) {
		grid-column: 4 / 7;
		grid-row: 5 / 8;
	}

	/* ---- Landscape mosaic (width > height): phone landscape, tablet landscape, desktop. ---- */

	/* 2 EVs: side-by-side 2-up. */
	.stage[data-mosaic-orientation='landscape'][data-slices='2'] .slices {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		grid-template-rows: minmax(0, 1fr);
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='2'] .slice:not([data-exiting]) {
		--c-pt: 36px;
		--c-pr: 16px;
		--c-pb: 8px;
		--c-pl: 16px;
		--c-lift: var(--lift-base);
		--c-make: 0.85rem;
		--c-name: clamp(1.35rem, 3.2vw, 1.75rem);
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='2']
		.slice[data-slot='1']:not([data-exiting]) {
		--c-pl: 20px;
	}

	/* 3 EVs: left hero + 2 stacked right. */
	.stage[data-mosaic-orientation='landscape'][data-slices='3'] .slices {
		display: grid;
		grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr) minmax(0, 1.12fr);
	}
	@media (min-width: 1024px) {
		.stage[data-mosaic-orientation='landscape'][data-slices='3']:not([data-phone-landscape])
			.slices {
			grid-template-rows: minmax(0, 1fr) minmax(0, 1.45fr);
		}
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='3'] .slice:not([data-exiting]) {
		--c-pt: 24px;
		--c-pr: 12px;
		--c-pb: 9px;
		--c-pl: 12px;
		--c-make: 0.6875rem;
		--c-name: clamp(0.95rem, 2.1vw, 1.15rem);
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='3']
		.slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 2;
		grid-row: 1 / 3;
		--c-pt: 36px;
		--c-pr: 16px;
		--c-pb: 8px;
		--c-pl: 20px;
		--c-lift: var(--lift-base);
		--c-make: 0.875rem;
		--c-name: clamp(1.5rem, 3.6vw, 2rem);
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='3']
		.slice[data-slot='3']:not([data-exiting]) {
		--c-pb: 8px;
		--c-lift: var(--lift-base);
	}

	/* 4 EVs: 1 large hero left + 3 stacked right. */
	.stage[data-mosaic-orientation='landscape'][data-slices='4'] .slices {
		display: grid;
		grid-template-columns: minmax(0, 2.85fr) minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.2fr);
	}
	@media (min-width: 1024px) {
		.stage[data-mosaic-orientation='landscape'][data-slices='4']:not([data-phone-landscape])
			.slices {
			grid-template-rows: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.85fr);
		}
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='4'] .slice:not([data-exiting]) {
		--c-pt: 18px;
		--c-pr: 10px;
		--c-pb: 7px;
		--c-pl: 10px;
		--c-make: 0.625rem;
		--c-name: clamp(0.8rem, 1.75vw, 0.925rem);
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='4']
		.slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 2;
		grid-row: 1 / 4;
		--c-pt: 36px;
		--c-pr: 16px;
		--c-pb: 8px;
		--c-pl: 20px;
		--c-lift: var(--lift-base);
		--c-make: 0.875rem;
		--c-name: clamp(1.5rem, 3.6vw, 2rem);
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='4']
		.slice[data-slot='4']:not([data-exiting]) {
		--c-pb: 8px;
		--c-lift: var(--lift-base);
	}

	/* 5 EVs: left hero + 2x2 grid on the right. */
	.stage[data-mosaic-orientation='landscape'][data-slices='5'] .slices {
		display: grid;
		grid-template-columns: minmax(0, 2.15fr) repeat(2, minmax(0, 1fr));
		grid-template-rows: minmax(0, 1fr) minmax(0, 1.14fr);
	}
	@media (min-width: 1024px) {
		.stage[data-mosaic-orientation='landscape'][data-slices='5']:not([data-phone-landscape])
			.slices {
			grid-template-rows: minmax(0, 1fr) minmax(0, 1.45fr);
		}
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='5'] .slice:not([data-exiting]) {
		--c-pt: 20px;
		--c-pr: 10px;
		--c-pb: 8px;
		--c-pl: 10px;
		--c-make: 0.625rem;
		--c-name: clamp(0.8rem, 1.8vw, 0.95rem);
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='5']
		.slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 2;
		grid-row: 1 / 3;
		--c-pt: 36px;
		--c-pr: 16px;
		--c-pb: 8px;
		--c-pl: 20px;
		--c-lift: var(--lift-base);
		--c-make: 0.875rem;
		--c-name: clamp(1.45rem, 3.4vw, 1.9rem);
	}
	.stage[data-mosaic-orientation='landscape'][data-slices='5']
		.slice[data-slot='4']:not([data-exiting]),
	.stage[data-mosaic-orientation='landscape'][data-slices='5']
		.slice[data-slot='5']:not([data-exiting]) {
		--c-lift: var(--lift-base);
	}
</style>
