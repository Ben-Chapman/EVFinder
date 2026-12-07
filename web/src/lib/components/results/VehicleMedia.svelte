<script lang="ts">
	import { BY_KEY, photoSrc, photoSrcset, plainName } from '#lib/catalog.ts';
	import type { Vehicle } from '#lib/types.ts';
	import PaintChip from '../ui/PaintChip.svelte';

	// Exact-VIN studio render on a showroom plinth when the upstream provides one; otherwise a real
	// representative model photo, labelled as such, with the listing's actual paint chip.
	let {
		vehicle,
		angle = 'render',
		size = 'card',
		eager = false,
		class: klass = ''
	}: { vehicle: Vehicle; angle?: 'render' | 'profile'; size?: 'card' | 'hero' | 'thumb'; eager?: boolean; class?: string } = $props();

	let failedSrc = $state<string | null>(null);
	const src = $derived(angle === 'profile' ? (vehicle.media.profile ?? vehicle.media.render) : (vehicle.media.render ?? vehicle.media.profile));
	const photos = $derived(BY_KEY[vehicle.modelKey]?.photos ?? []);
	const photo = $derived.by(() => {
		if (!photos.length) return null;
		let h = 0;
		for (const c of `${vehicle.trim}${vehicle.exteriorColor}`) h = (h * 31 + c.charCodeAt(0)) >>> 0;
		return photos[h % photos.length];
	});
</script>

<span class="media {size} {klass}">
	{#if src && failedSrc !== src}
		<span class="plinth absolute inset-0"></span>
		<span class="horizon" aria-hidden="true"></span>
		<img
			{src}
			alt="{vehicle.modelYear} {vehicle.make} {vehicle.model} {vehicle.trim ?? ''} in {vehicle.exteriorColor ?? 'unlisted color'}"
			loading={eager ? 'eager' : 'lazy'}
			decoding="async"
			class="render"
			onerror={() => (failedSrc = src)}
		/>
	{:else if photo}
		<img
			src={photoSrc(photo, size === 'hero' ? 960 : 480)}
			srcset={size === 'hero' ? photoSrcset(photo) : undefined}
			sizes={size === 'hero' ? '(min-width: 768px) 560px, 100vw' : undefined}
			alt="Representative photo of a {vehicle.make} {vehicle.model}"
			loading={eager ? 'eager' : 'lazy'}
			decoding="async"
			class="photo"
			style="object-position: {photo.focus}"
		/>
		<span class="rep label-micro">Representative photo</span>
	{:else}
		<span class="plinth absolute inset-0"></span>
		<span class="horizon" aria-hidden="true"></span>
		<span class="fallback" role="img" aria-label="{vehicle.make} {plainName(vehicle.model)} — image unavailable">
			<span class="display fallback-name">{vehicle.make} {plainName(vehicle.model)}</span>
			{#if size !== 'thumb'}
				<span class="label-micro fallback-sub">Image unavailable</span>
			{/if}
		</span>
	{/if}
	{#if size !== 'thumb' && !(src && failedSrc !== src)}
		<span class="paint" title="Listing paint: {vehicle.exteriorColor ?? 'not listed'}">
			<PaintChip swatch={vehicle.exteriorSwatch} size={size === 'hero' ? 26 : 20} />
		</span>
	{/if}
</span>

<style>
	.media {
		display: block;
		position: relative;
		overflow: hidden;
		aspect-ratio: 16 / 10;
		background: var(--bg-sunken);
		isolation: isolate;
	}
	.thumb {
		aspect-ratio: 16 / 10;
	}
	.horizon {
		position: absolute;
		left: 6%;
		right: 6%;
		top: 74%;
		height: 1px;
		background: linear-gradient(90deg, transparent, var(--line-strong), transparent);
		opacity: 0.6;
	}
	.render {
		position: absolute;
		left: 50%;
		bottom: 9%;
		width: 92%;
		height: 80%;
		object-fit: contain;
		object-position: 50% 100%;
		translate: -50% 0;
		filter: drop-shadow(0 10px 14px rgb(0 0 0 / 0.18));
		transition: transform 0.5s var(--ease-snap);
	}
	:global(.group:hover) .render {
		transform: translateX(-1.5%) scale(1.015);
	}
	/* Model-level photo standing in for a VIN, in natural color: the "Representative photo" label and
	   the listing's paint chip say which paint the actual car has. */
	.photo {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		object-fit: cover;
		transition: transform 0.5s var(--ease-snap);
	}
	:global(.group:hover) .photo {
		transform: scale(1.02);
	}
	.rep {
		position: absolute;
		left: 8px;
		bottom: 8px;
		padding: 2px 6px;
		border-radius: 3px;
		background: rgb(6 8 11 / 0.66);
		color: rgb(255 255 255 / 0.85);
		font-size: 0.5625rem;
	}
	/* The listing's paint floats over the photo: no backing disc, just a deeper shadow than on flat surfaces. */
	.paint {
		position: absolute;
		right: 10px;
		bottom: 10px;
		display: grid;
		place-items: center;
		--chip-shadow: 0 1px 3px rgb(0 0 0 / 0.45), 0 4px 12px rgb(0 0 0 / 0.3);
	}
	.fallback {
		position: absolute;
		inset: 0;
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 4px;
		padding: 12px;
		text-align: center;
	}
	.fallback-name {
		font-size: clamp(0.875rem, 2.5vw, 1.25rem);
		font-weight: 700;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--ink-2);
		opacity: 0.72;
		line-height: 1.1;
	}
	.thumb .fallback-name {
		font-size: 0.75rem;
	}
	.fallback-sub {
		font-size: 0.625rem;
		color: var(--ink-3);
	}
</style>
