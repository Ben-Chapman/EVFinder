<script lang="ts">
	import { type Snippet, untrack } from 'svelte';
	import { cubicInOut } from 'svelte/easing';
	import type { CatalogModel } from '#lib/api/types.ts';
	import { catalog, photoSrc, photoSrcset } from '#lib/state/catalog.svelte.ts';
	import { phoneLandscape } from '#lib/state/ui.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';

	// Editorial showroom stage: one model full-bleed, morphing into a 2–5 slice filmstrip on desktop
	// or a full-bleed varied-square mosaic on mobile portrait and phone landscape.
	let { models, children }: { models: string[]; children?: Snippet } = $props();

	const list = $derived(
		models.map((k) => catalog.get(k)).filter((m): m is CatalogModel => m != null)
	);
	const single = $derived(list.length === 1);

	// Emptying the picker keeps the last photo on stage (the headline reverts to the generic one)
	// until another vehicle is picked.
	let retained = $state<CatalogModel[]>(untrack(() => list));
	$effect.pre(() => {
		if (list.length > 0) retained = list;
	});
	const shown = $derived(list.length > 0 ? list : retained);
	const shownSingle = $derived(shown.length === 1);

	function prefersReducedMotion(): boolean {
		return (
			typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
		);
	}

	function isMosaicViewport(): boolean {
		return (
			phoneLandscape.current ||
			(typeof window !== 'undefined' && window.matchMedia('(max-width: 767px)').matches)
		);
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
	 * object-fit: cover re-framing and zero aspect distortion) and horizontally on desktop flex.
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

		if (!isMosaicViewport()) {
			return {
				duration,
				easing: cubicInOut,
				css: (_t: number, u: number) => `transform: translate(${dx * u}px, ${dy * u}px);`
			};
		}

		const parent = node.parentElement;
		if (!parent) return { duration: 0 };
		const parentRect = parent.getBoundingClientRect();
		const fromX = from.left - parentRect.left;
		const fromY = from.top - parentRect.top;
		const toX = to.left - parentRect.left;
		const toY = to.top - parentRect.top;

		// Reset grid-column/grid-row to auto during the abspos morph so the containing block is
		// always `.slices` (CSS Grid Level 1, Section 9.1), never a non-zero-origin grid area.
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
		if (isMosaicViewport()) {
			return {
				duration,
				easing: cubicInOut,
				css: (t: number) => `opacity: ${t}; transform: scale(${0.94 + 0.06 * t});`
			};
		}
		return {
			duration,
			easing: cubicInOut,
			css: (t: number) => `flex-grow: ${t}; opacity: ${0.4 + 0.6 * t};`
		};
	}

	function tileExit(node: Element, { duration = 300 } = {}) {
		if (prefersReducedMotion()) return { duration: 0 };
		if (isMosaicViewport() && node instanceof HTMLElement) {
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
		return {
			duration,
			easing: cubicInOut,
			css: (t: number) => `opacity: ${t};`
		};
	}
</script>

<section
	class="stage"
	data-slices={shown.length}
	data-phone-landscape={phoneLandscape.current ? '' : undefined}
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
						{@const sizes = shownSingle ? '100vw' : 'min(960px, 100vw)'}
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
			<div class="multi-titles" aria-hidden="true">
				<p class="label-micro kicker multi-kicker">Cross-shop · {list.length} EVs</p>
				<div class="multi-slices-row">
					{#each shown as m (m.key)}
						<div class="slice-caption">
							<span class="display title slice-title">
								<span class="slice-make">{m.make}</span>
								<span class="slice-name">{plainName(m.model)}</span>
							</span>
						</div>
					{/each}
				</div>
			</div>
		{/if}
		{@render children?.()}
	</div>
</section>

<style>
	.stage {
		--photo-h: clamp(330px, 46dvh, 440px);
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
		display: flex;
		gap: 3px;
	}
	.slice {
		position: relative;
		flex: 1 1 0;
		min-width: 0;
		margin: 0;
		overflow: hidden;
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
	.slice:hover img {
		transform: scale(1.02);
	}
	/* Per-tile captions: shown on mobile portrait and phone landscape where multi-vehicle slices
	   become a full-bleed mosaic; desktop keeps .multi-titles below. */
	.tile-caption {
		display: none;
		position: absolute;
		inset: auto 0 0;
		z-index: 2;
		flex-direction: column;
		align-items: flex-start;
		padding: 28px 10px 9px;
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
		font-size: 0.72rem;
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
		font-size: 1.125rem;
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
	/* Bottom-left display title per slice in multi-model cross-shop mode,
	   kept in normal flow inside .content above the Search Console so it never collides
	   with taller tablet or wrapped-chip console states. */
	.multi-titles {
		width: 100%;
		padding-bottom: 18px;
		color: #fff;
		pointer-events: none;
	}
	.multi-kicker {
		padding: 0 24px;
		font-size: 0.9375rem;
		margin-bottom: 6px;
	}
	.multi-slices-row {
		display: flex;
		gap: 3px;
		width: 100%;
	}
	.slice-caption {
		flex: 1 1 0;
		min-width: 0;
		padding: 0 16px 0 24px;
		display: flex;
		flex-direction: column;
		justify-content: flex-end;
		align-items: flex-start;
	}
	.slice-title {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		max-width: 100%;
		margin-top: 0;
		text-shadow: 0 2px 18px rgb(0 0 0 / 0.55);
	}
	.slice-make {
		font-size: clamp(0.95rem, 1.6vw, 1.4rem);
		font-weight: 500;
		letter-spacing: 0.02em;
		line-height: 1.05;
		color: rgb(255 255 255 / 0.88);
	}
	.slice-name {
		max-width: 100%;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: clamp(2.1rem, 4.6vw, 4.5rem);
		font-weight: 700;
		letter-spacing: -0.01em;
		line-height: 0.92;
	}
	.stage[data-slices='3'] .slice-make {
		font-size: clamp(0.875rem, 1.3vw, 1.2rem);
	}
	.stage[data-slices='3'] .slice-name {
		font-size: clamp(1.75rem, 3.6vw, 3.4rem);
	}
	.stage[data-slices='4'] .slice-make,
	.stage[data-slices='5'] .slice-make {
		font-size: clamp(0.75rem, 1vw, 0.95rem);
	}
	.stage[data-slices='4'] .slice-name,
	.stage[data-slices='5'] .slice-name {
		font-size: clamp(1.4rem, 2.4vw, 2.3rem);
	}
	.stage[data-slices='5'] .slice-caption {
		padding: 0 10px 0 16px;
	}
	.stage[data-slices='5'] .multi-kicker {
		padding: 0 16px;
	}
	.scrim {
		position: absolute;
		inset: 0;
		z-index: 1;
		pointer-events: none;
		background: linear-gradient(
			180deg,
			rgb(6 8 11 / 0.34) 0%,
			transparent 18%,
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
	   the stretchy first row; the console sits in the second row, pinned to the footer.
	   Multi-vehicle cross-shop switches from vertical slices to a 100%-fill varied-square mosaic. */
	@media (max-width: 767px) {
		.stage {
			flex: 1 1 auto;
			display: grid;
			grid-template-columns: minmax(0, 1fr);
			grid-template-rows: minmax(220px, 1fr) auto;
		}
		.stage[data-slices='2'],
		.stage[data-slices='3'],
		.stage[data-slices='4'],
		.stage[data-slices='5'] {
			grid-template-rows: minmax(340px, 1fr) auto;
		}
		.stage:not([data-slices='1']) .poster span {
			display: none;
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
		.multi-titles {
			display: none;
		}
		.tile-caption {
			display: flex;
		}
		.scrim.multi-active {
			background: linear-gradient(180deg, rgb(6 8 11 / 0.62) 0%, transparent 22%);
		}
		.content > :global(:not(.headline):not(.multi-titles):not(.sr-only)) {
			grid-area: 2 / 1;
		}

		/* 2 EVs portrait: full-bleed stacked 2-up (bottom row absorbs the 24px console overlap). */
		.stage[data-slices='2'] .slices {
			display: grid;
			grid-template-columns: minmax(0, 1fr);
			grid-template-rows: minmax(0, 1fr) minmax(0, 1.12fr);
		}
		.stage[data-slices='2'] .tile-caption {
			padding: 32px 14px 11px;
		}
		.stage[data-slices='2'] .slice[data-slot='2']:not([data-exiting]) .tile-caption {
			padding-bottom: 34px;
		}
		.stage[data-slices='2'] .tile-make {
			font-size: 0.8125rem;
		}
		.stage[data-slices='2'] .tile-name {
			font-size: clamp(1.35rem, 6.2vw, 1.65rem);
		}

		/* 3 EVs portrait: 1 wide hero on top + 2 squares below. */
		.stage[data-slices='3'] .slices {
			display: grid;
			grid-template-columns: repeat(2, minmax(0, 1fr));
			grid-template-rows: minmax(0, 1.08fr) minmax(0, 1fr);
		}
		.stage[data-slices='3'] .slice[data-slot='1']:not([data-exiting]) {
			grid-column: 1 / 3;
		}
		.stage[data-slices='3'] .slice[data-slot='1']:not([data-exiting]) .tile-caption {
			padding: 32px 14px 11px;
		}
		.stage[data-slices='3'] .slice[data-slot='1']:not([data-exiting]) .tile-make {
			font-size: 0.8125rem;
		}
		.stage[data-slices='3'] .slice[data-slot='1']:not([data-exiting]) .tile-name {
			font-size: clamp(1.4rem, 6.4vw, 1.7rem);
		}
		.stage[data-slices='3'] .slice:not([data-slot='1']):not([data-exiting]) .tile-caption {
			padding: 28px 10px 34px;
		}
		.stage[data-slices='3'] .slice:not([data-slot='1']):not([data-exiting]) .tile-name {
			font-size: clamp(0.95rem, 4.4vw, 1.15rem);
		}

		/* 4 EVs portrait (Option B): 1 large hero on top + 3 equal squares below. */
		.stage[data-slices='4'] .slices {
			display: grid;
			grid-template-columns: repeat(3, minmax(0, 1fr));
			grid-template-rows: minmax(0, 1.9fr) minmax(0, 1fr);
		}
		.stage[data-slices='4'] .slice[data-slot='1']:not([data-exiting]) {
			grid-column: 1 / 4;
		}
		.stage[data-slices='4'] .slice[data-slot='1']:not([data-exiting]) .tile-caption {
			padding: 36px 14px 12px;
		}
		.stage[data-slices='4'] .slice[data-slot='1']:not([data-exiting]) .tile-make {
			font-size: 0.875rem;
		}
		.stage[data-slices='4'] .slice[data-slot='1']:not([data-exiting]) .tile-name {
			font-size: clamp(1.55rem, 7.2vw, 1.95rem);
		}
		.stage[data-slices='4'] .slice:not([data-slot='1']):not([data-exiting]) .tile-caption {
			padding: 24px 7px 30px;
		}
		.stage[data-slices='4'] .slice:not([data-slot='1']):not([data-exiting]) .tile-make {
			font-size: 0.625rem;
		}
		.stage[data-slices='4'] .slice:not([data-slot='1']):not([data-exiting]) .tile-name {
			font-size: clamp(0.75rem, 3.3vw, 0.875rem);
		}

		/* 5 EVs portrait: exact 6x7 Mondrian tiling (4x4, two 2x2, two 3x3). */
		.stage[data-slices='5'] .slices {
			display: grid;
			grid-template-columns: repeat(6, minmax(0, 1fr));
			grid-template-rows: repeat(7, minmax(0, 1fr));
		}
		.stage[data-slices='5'] .slice[data-slot='1']:not([data-exiting]) {
			grid-column: 1 / 5;
			grid-row: 1 / 5;
		}
		.stage[data-slices='5'] .slice[data-slot='1']:not([data-exiting]) .tile-caption {
			padding: 32px 12px 10px;
		}
		.stage[data-slices='5'] .slice[data-slot='1']:not([data-exiting]) .tile-make {
			font-size: 0.8125rem;
		}
		.stage[data-slices='5'] .slice[data-slot='1']:not([data-exiting]) .tile-name {
			font-size: clamp(1.25rem, 5.8vw, 1.55rem);
		}
		.stage[data-slices='5'] .slice[data-slot='2']:not([data-exiting]) {
			grid-column: 5 / 7;
			grid-row: 1 / 3;
		}
		.stage[data-slices='5'] .slice[data-slot='3']:not([data-exiting]) {
			grid-column: 5 / 7;
			grid-row: 3 / 5;
		}
		.stage[data-slices='5'] .slice[data-slot='2']:not([data-exiting]) .tile-caption,
		.stage[data-slices='5'] .slice[data-slot='3']:not([data-exiting]) .tile-caption {
			padding: 20px 7px 6px;
		}
		.stage[data-slices='5'] .slice[data-slot='2']:not([data-exiting]) .tile-make,
		.stage[data-slices='5'] .slice[data-slot='3']:not([data-exiting]) .tile-make {
			font-size: 0.625rem;
		}
		.stage[data-slices='5'] .slice[data-slot='2']:not([data-exiting]) .tile-name,
		.stage[data-slices='5'] .slice[data-slot='3']:not([data-exiting]) .tile-name {
			font-size: clamp(0.72rem, 3.1vw, 0.82rem);
		}
		.stage[data-slices='5'] .slice[data-slot='4']:not([data-exiting]) {
			grid-column: 1 / 4;
			grid-row: 5 / 8;
		}
		.stage[data-slices='5'] .slice[data-slot='5']:not([data-exiting]) {
			grid-column: 4 / 7;
			grid-row: 5 / 8;
		}
		.stage[data-slices='5'] .slice[data-slot='4']:not([data-exiting]) .tile-caption,
		.stage[data-slices='5'] .slice[data-slot='5']:not([data-exiting]) .tile-caption {
			padding: 28px 10px 34px;
		}
		.stage[data-slices='5'] .slice[data-slot='4']:not([data-exiting]) .tile-name,
		.stage[data-slices='5'] .slice[data-slot='5']:not([data-exiting]) .tile-name {
			font-size: clamp(0.95rem, 4.4vw, 1.125rem);
		}
	}

	/* Phone landscape (667x375, 768x450, 844x390, 932x430): keyed off data-phone-landscape (driven
	   by the reactive phoneLandscape MediaQuery) so both live browsers and static full-page Percy
	   Cloud snapshots render the rotated landscape mosaic cleanly above the SearchConsole. */
	.stage[data-phone-landscape],
	.stage[data-phone-landscape][data-slices] {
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
	.stage[data-phone-landscape] .multi-titles {
		display: none;
	}
	.stage[data-phone-landscape] .tile-caption {
		display: flex;
	}
	.stage[data-phone-landscape]:not([data-slices='1']) .poster span {
		display: none;
	}
	.stage[data-phone-landscape] .scrim.multi-active {
		background: linear-gradient(180deg, rgb(6 8 11 / 0.62) 0%, transparent 24%);
	}
	.stage[data-phone-landscape]
		.content
		> :global(:not(.headline):not(.multi-titles):not(.sr-only)) {
		grid-area: 2 / 1;
	}
	/* Reset portrait grid placements (e.g. 667x375 matches both max-width: 767px and landscape). */
	.stage[data-phone-landscape][data-slices] .slice[data-slot]:not([data-exiting]) {
		grid-column: auto;
		grid-row: auto;
	}

	/* 2 EVs landscape: side-by-side 2-up. */
	.stage[data-phone-landscape][data-slices='2'] .slices {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		grid-template-rows: minmax(0, 1fr);
	}
	.stage[data-phone-landscape][data-slices='2']
		.slice[data-slot]:not([data-exiting])
		.tile-caption {
		padding: 36px 16px 32px;
	}
	.stage[data-phone-landscape][data-slices='2']
		.slice[data-slot='1']:not([data-exiting])
		.tile-caption {
		padding-left: 20px;
	}
	.stage[data-phone-landscape][data-slices='2'] .tile-make {
		font-size: 0.85rem;
	}
	.stage[data-phone-landscape][data-slices='2'] .tile-name {
		font-size: clamp(1.35rem, 3.2vw, 1.75rem);
	}

	/* 3 EVs landscape: rotated 1+2 (left hero + 2 stacked right). */
	.stage[data-phone-landscape][data-slices='3'] .slices {
		display: grid;
		grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr) minmax(0, 1.12fr);
	}
	.stage[data-phone-landscape][data-slices='3'] .slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 2;
		grid-row: 1 / 3;
	}
	.stage[data-phone-landscape][data-slices='3']
		.slice[data-slot='1']:not([data-exiting])
		.tile-caption {
		padding: 36px 16px 32px 20px;
	}
	.stage[data-phone-landscape][data-slices='3']
		.slice[data-slot='1']:not([data-exiting])
		.tile-make {
		font-size: 0.875rem;
	}
	.stage[data-phone-landscape][data-slices='3']
		.slice[data-slot='1']:not([data-exiting])
		.tile-name {
		font-size: clamp(1.5rem, 3.6vw, 2rem);
	}
	.stage[data-phone-landscape][data-slices='3']
		.slice[data-slot='2']:not([data-exiting])
		.tile-caption {
		padding: 24px 12px 9px;
	}
	.stage[data-phone-landscape][data-slices='3']
		.slice[data-slot='3']:not([data-exiting])
		.tile-caption {
		padding: 24px 12px 32px;
	}
	.stage[data-phone-landscape][data-slices='3']
		.slice:not([data-slot='1']):not([data-exiting])
		.tile-make {
		font-size: 0.6875rem;
	}
	.stage[data-phone-landscape][data-slices='3']
		.slice:not([data-slot='1']):not([data-exiting])
		.tile-name {
		font-size: clamp(0.95rem, 2.1vw, 1.15rem);
	}

	/* 4 EVs landscape (Option B Rotated): 1 large hero left + 3 stacked right. */
	.stage[data-phone-landscape][data-slices='4'] .slices {
		display: grid;
		grid-template-columns: minmax(0, 2.85fr) minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.2fr);
	}
	.stage[data-phone-landscape][data-slices='4'] .slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 2;
		grid-row: 1 / 4;
	}
	.stage[data-phone-landscape][data-slices='4']
		.slice[data-slot='1']:not([data-exiting])
		.tile-caption {
		padding: 36px 16px 32px 20px;
	}
	.stage[data-phone-landscape][data-slices='4']
		.slice[data-slot='1']:not([data-exiting])
		.tile-make {
		font-size: 0.875rem;
	}
	.stage[data-phone-landscape][data-slices='4']
		.slice[data-slot='1']:not([data-exiting])
		.tile-name {
		font-size: clamp(1.5rem, 3.6vw, 2rem);
	}
	.stage[data-phone-landscape][data-slices='4']
		.slice[data-slot='2']:not([data-exiting])
		.tile-caption,
	.stage[data-phone-landscape][data-slices='4']
		.slice[data-slot='3']:not([data-exiting])
		.tile-caption {
		padding: 18px 10px 7px;
	}
	.stage[data-phone-landscape][data-slices='4']
		.slice[data-slot='4']:not([data-exiting])
		.tile-caption {
		padding: 18px 10px 30px;
	}
	.stage[data-phone-landscape][data-slices='4']
		.slice:not([data-slot='1']):not([data-exiting])
		.tile-make {
		font-size: 0.625rem;
	}
	.stage[data-phone-landscape][data-slices='4']
		.slice:not([data-slot='1']):not([data-exiting])
		.tile-name {
		font-size: clamp(0.8rem, 1.75vw, 0.925rem);
	}

	/* 5 EVs landscape: left hero + 2x2 grid on the right. */
	.stage[data-phone-landscape][data-slices='5'] .slices {
		display: grid;
		grid-template-columns: minmax(0, 2.15fr) repeat(2, minmax(0, 1fr));
		grid-template-rows: minmax(0, 1fr) minmax(0, 1.14fr);
	}
	.stage[data-phone-landscape][data-slices='5'] .slice[data-slot='1']:not([data-exiting]) {
		grid-column: 1 / 2;
		grid-row: 1 / 3;
	}
	.stage[data-phone-landscape][data-slices='5']
		.slice[data-slot='1']:not([data-exiting])
		.tile-caption {
		padding: 36px 16px 32px 20px;
	}
	.stage[data-phone-landscape][data-slices='5']
		.slice[data-slot='1']:not([data-exiting])
		.tile-make {
		font-size: 0.875rem;
	}
	.stage[data-phone-landscape][data-slices='5']
		.slice[data-slot='1']:not([data-exiting])
		.tile-name {
		font-size: clamp(1.45rem, 3.4vw, 1.9rem);
	}
	.stage[data-phone-landscape][data-slices='5']
		.slice[data-slot='2']:not([data-exiting])
		.tile-caption,
	.stage[data-phone-landscape][data-slices='5']
		.slice[data-slot='3']:not([data-exiting])
		.tile-caption {
		padding: 20px 10px 8px;
	}
	.stage[data-phone-landscape][data-slices='5']
		.slice[data-slot='4']:not([data-exiting])
		.tile-caption,
	.stage[data-phone-landscape][data-slices='5']
		.slice[data-slot='5']:not([data-exiting])
		.tile-caption {
		padding: 20px 10px 30px;
	}
	.stage[data-phone-landscape][data-slices='5']
		.slice:not([data-slot='1']):not([data-exiting])
		.tile-make {
		font-size: 0.625rem;
	}
	.stage[data-phone-landscape][data-slices='5']
		.slice:not([data-slot='1']):not([data-exiting])
		.tile-name {
		font-size: clamp(0.8rem, 1.8vw, 0.95rem);
	}
</style>
