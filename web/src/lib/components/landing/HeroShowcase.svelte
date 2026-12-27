<script lang="ts">
	import { type Snippet, untrack } from 'svelte';
	import { flip } from 'svelte/animate';
	import { cubicOut } from 'svelte/easing';
	import type { CatalogModel } from '#lib/api/types.ts';
	import { catalog, photoSrc, photoSrcset } from '#lib/state/catalog.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';

	// Editorial showroom stage: one model full-bleed, morphing into a 2–5 slice filmstrip.
	// Below 768px the photo and headline stretch above the search console, which sits pinned to the
	// footer; from 768px the stage fills the viewport and the console docks over its lower edge.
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

	function grow(_node: Element, { duration = 420 } = {}) {
		return {
			duration,
			easing: cubicOut,
			css: (t: number) => `flex-grow: ${t}; opacity: ${0.4 + 0.6 * t}`
		};
	}
</script>

<section class="stage" data-slices={shown.length}>
	<div class="media">
		<div class="slices" role="group" aria-label="Selected vehicles">
			{#each shown as m, i (m.key)}
				{@const photo = m.photos[0]}
				<figure class="slice" animate:flip={{ duration: 380 }} in:grow out:grow={{ duration: 260 }}>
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
				</figure>
			{/each}
		</div>
		<div class="scrim" aria-hidden="true"></div>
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
								<span class="slice-make max-md:sr-only">{m.make}</span>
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
	@media (max-width: 767px) {
		.multi-kicker {
			padding: 0 12px;
			font-size: 0.72rem;
			margin-bottom: 4px;
		}
		.slice-caption {
			padding: 0 6px 0 10px;
		}
		.stage[data-slices='5'] .slice-caption {
			padding: 0 5px 0 8px;
		}
		.stage[data-slices='5'] .multi-kicker {
			padding: 0 8px;
		}
		.slice-name {
			display: -webkit-box;
			-webkit-line-clamp: 2;
			-webkit-box-orient: vertical;
			white-space: normal;
			line-height: 1.02;
			font-size: clamp(1rem, 4.2vw, 1.35rem);
		}
		.stage[data-slices='4'] .slice-name,
		.stage[data-slices='5'] .slice-name {
			font-size: 0.9rem;
		}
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
	   the stretchy first row; the console sits in the second row, pinned to the footer. */
	@media (max-width: 767px) {
		.stage {
			flex: 1 1 auto;
			display: grid;
			grid-template-columns: minmax(0, 1fr);
			grid-template-rows: minmax(220px, 1fr) auto;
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
		.headline,
		.multi-titles {
			position: relative;
			z-index: 2;
			grid-area: 1 / 1;
			align-self: end;
			min-height: 0;
			padding-bottom: 40px;
		}
		.content > :global(:not(.headline):not(.multi-titles):not(.sr-only)) {
			grid-area: 2 / 1;
		}
	}
</style>
