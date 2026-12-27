<script lang="ts">
	import type { CatalogModel } from '#lib/api/types.ts';
	import { photoSrc } from '#lib/state/catalog.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';

	// Real model photography thumbnail; typographic plate when the catalog has no photo yet.
	let {
		model,
		class: klass = '',
		eager = false
	}: { model: CatalogModel; class?: string; eager?: boolean } = $props();
	// Wide scenes leave the car small at thumbnail size: scale the photo up around its focus point.
	// A catalog `zoom` on the photo overrides this (1 = none).
	const THUMB_ZOOM = 1.3;
	const photo = $derived(model.photos[0]);
	const plate = $derived(plainName(model.model).split(' ')[0]);
</script>

<span class="thumb {klass}">
	{#if photo}
		<picture class="contents">
			<source type="image/avif" srcset={photoSrc(photo, 480, 'avif')} />
			<img
				src={photoSrc(photo, 480)}
				alt=""
				loading={eager ? 'eager' : 'lazy'}
				decoding="async"
				style="object-position: {photo.focus}; transform-origin: {photo.focus}; transform: scale({photo.zoom ??
					THUMB_ZOOM})"
				class="size-full object-cover"
			/>
		</picture>
	{:else}
		<!-- First word of the model name only ("A6", "BrightDrop"): it must fit a 64px plate. -->
		<span class="plate display" class:long={plate.length > 5} aria-hidden="true">{plate}</span>
	{/if}
</span>

<style>
	.thumb {
		position: relative;
		display: block;
		overflow: hidden;
		flex: none;
		border-radius: 6px;
		background: var(--bg-sunken);
		box-shadow: inset 0 0 0 1px var(--line);
	}
	.plate {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		padding: 0 6px;
		text-align: center;
		font-weight: 700;
		font-size: 0.8125rem;
		line-height: 1;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--ink-3);
		background:
			repeating-linear-gradient(90deg, var(--tick) 0 1px, transparent 1px 8px) bottom / 100% 5px
				no-repeat,
			linear-gradient(180deg, var(--surface-2), var(--bg-sunken));
	}
	.plate.long {
		font-size: 0.625rem;
		letter-spacing: 0.02em;
	}
</style>
