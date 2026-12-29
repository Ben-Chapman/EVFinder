<script lang="ts">
	import { compactCityLabel, isLocalVehicle, locatedCityLabel } from '#lib/api/mappers.ts';
	import { miles, money } from '#lib/format/format.ts';
	import { effectivePrice, useResults } from '#lib/state/results.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import PaintChip from '../ui/PaintChip.svelte';
	import PriceDelta from '../ui/PriceDelta.svelte';
	import Availability from './Availability.svelte';
	import EmptyState from './EmptyState.svelte';
	import StarButton from './StarButton.svelte';

	// Mobile Compare: 3-line rows, no photos — 7+ vehicles per screen at 375px.
	const results = useResults();
	let limit = $state(60);
	// Cross-shopping: name the make so rows from different brands read apart without color codes.
	const multi = $derived(results.query.models.length > 1);
</script>

{#if results.loading && !results.sorted.length}
	<ul class="mt-2 grid grid-cols-1 gap-1.5" aria-hidden="true">
		{#each Array(7) as _, i (i)}<li
				class="h-[78px] animate-pulse rounded-[10px] bg-surface"
			></li>{/each}
	</ul>
{:else if !results.sorted.length}
	<EmptyState />
{:else}
	<ul class="mt-2 grid grid-cols-1 gap-1.5" aria-label="Vehicles">
		{#each results.sorted.slice(0, limit) as v (v.id)}
			{@const local = isLocalVehicle(v, results.query.radius)}
			{@const site = local ? v.dealer.name : `${v.make} Direct`}
			{@const delivered = locatedCityLabel(v.dealer) ?? 'Direct delivery'}
			{@const compactDelivered = compactCityLabel(v.dealer) ?? 'Direct delivery'}
			<li class="row relative rounded-[10px] bg-surface">
				<button
					type="button"
					class="absolute inset-0 rounded-[10px]"
					aria-label="{v.modelYear} {v.make} {plainName(v.model)} {v.trim ?? ''}{v.drivetrain !==
					'UNKNOWN'
						? ` ${v.drivetrain}`
						: ''}, {v.exteriorColor ?? ''}, {money(effectivePrice(v))}, {site}{local
						? `, ${miles(v.distanceMiles)}`
						: `, ${delivered}`}. Open details"
					onclick={() => (results.selected = v)}
				></button>
				<div class="pointer-events-none grid grid-cols-1 gap-[3px] py-2.5 pr-12 pl-3">
					<p class="flex items-center gap-1.5">
						<span class="display min-w-0 truncate text-[1rem] leading-tight font-semibold">
							<span class="num text-ink-3">{v.modelYear}</span>{#if multi}&nbsp;<span
									class="text-ink-2"
								>
									{v.make}
								</span>{/if}
							{plainName(v.model)} <span class="font-medium text-ink-2">{v.trim ?? ''}</span>
						</span>
						{#if v.drivetrain !== 'UNKNOWN'}<span class="drive-tag shrink-0">
								{v.drivetrain}
							</span>{/if}
						<span class="num ml-auto shrink-0 text-[1rem] font-bold">
							{money(effectivePrice(v))}
						</span>
					</p>
					<p class="flex items-center gap-1.5 text-[0.8125rem] text-ink-2">
						<PaintChip swatch={v.exteriorSwatch} size={13} />
						<span class="min-w-0 truncate">{v.exteriorColor ?? 'Color N/A'}</span>
						{#if v.interiorColor}<span class="min-w-0 truncate text-ink-3">
								{`· ${v.interiorColor}`}
							</span>{/if}
						<span class="pointer-events-auto relative z-[1] ml-auto shrink-0">
							<PriceDelta vehicle={v} />
						</span>
					</p>
					<p class="flex items-center gap-1.5 text-[0.8125rem] text-ink-2">
						<Availability vehicle={v} />
						<span class="shrink-0 text-ink-3">·</span>
						{#if local}
							<span class="min-w-0 truncate">{site}</span>
							<span class="num shrink-0 text-ink-3">{miles(v.distanceMiles)}</span>
						{:else}
							<span class="shrink-0">{site}</span>
							<span class="shrink-0 text-ink-3">·</span>
							<span class="min-w-0 truncate text-ink-3">{compactDelivered}</span>
						{/if}
					</p>
				</div>
				<div class="absolute top-1/2 right-1 z-[1] -translate-y-1/2">
					<StarButton vehicle={v} />
				</div>
			</li>
		{/each}
	</ul>
	{#if results.sorted.length > limit}
		<button type="button" class="btn-ghost mt-3 h-12 w-full" onclick={() => (limit += 60)}>
			Show more ({results.sorted.length - limit} left)
		</button>
	{/if}
{/if}

<style>
	.row {
		box-shadow: inset 0 0 0 1px var(--line);
		transition: box-shadow 0.12s;
	}
	.row:hover {
		box-shadow: inset 0 0 0 1px var(--line-strong);
	}
	.row:has(> button:focus-visible) {
		outline: 2px solid var(--focus);
		outline-offset: 1px;
	}
	.row > button:focus-visible {
		outline: none;
	}
</style>
