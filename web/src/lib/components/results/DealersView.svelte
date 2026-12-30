<script lang="ts">
	import { slide } from 'svelte/transition';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import ExternalLink from '@lucide/svelte/icons/external-link';
	import Navigation from '@lucide/svelte/icons/navigation';
	import Phone from '@lucide/svelte/icons/phone';
	import { dealerKindLabel, locatedCityLabel } from '#lib/api/mappers.ts';
	import { delta, miles, money, phone as formatPhone, plural } from '#lib/format/format.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { effectivePrice, useResults, type DealerGroup } from '#lib/state/results.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import PaintChip from '../ui/PaintChip.svelte';
	import PriceDelta from '../ui/PriceDelta.svelte';
	import Availability from './Availability.svelte';
	import EmptyState from './EmptyState.svelte';
	import StarButton from './StarButton.svelte';

	// Dealer-grouped view: rank by distance, on-lot stock or average discount; expand for vehicles.
	const results = useResults();
	const multi = $derived(results.query.models.length > 1);
	type Rank = 'distance' | 'stock' | 'discount';
	let rank = $state<Rank>('distance');
	let open = $state<Record<string, boolean>>({});

	const ranked = $derived.by(() => {
		const list = [...results.dealers];
		if (rank === 'stock')
			list.sort((a, b) => b.onLot - a.onLot || (a.distance ?? Infinity) - (b.distance ?? Infinity));
		else if (rank === 'discount')
			list.sort((a, b) => (a.avgDiscount ?? Infinity) - (b.avgDiscount ?? Infinity));
		else list.sort((a, b) => (a.distance ?? Infinity) - (b.distance ?? Infinity));
		return list;
	});

	/** Rows are dealers (all franchise), delivery sellers (all unpinned direct), or locations (any direct center or a mix). */
	const countWord = $derived(
		ranked.every((d) => !d.isDirect)
			? 'dealer'
			: ranked.every((d) => d.isDirect && !d.pinnable)
				? 'seller'
				: 'location'
	);

	const mapsHref = (d: DealerGroup) =>
		`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent([d.dealer.name, d.dealer.address, d.dealer.city, d.dealer.state, d.dealer.zip].filter(Boolean).join(', '))}`;
</script>

<div class="mt-3 flex flex-wrap items-center justify-between gap-2">
	<div
		class="scrollbar-none flex min-w-0 max-w-full items-center gap-1 overflow-x-auto"
		role="radiogroup"
		aria-label="Rank dealers by"
	>
		{#each [['distance', 'Distance', 'Distance'], ['stock', 'Most on lot', 'Most on lot'], ['discount', 'Biggest avg discount', 'Discount']] as [id, label, short] (id)}
			<button
				type="button"
				role="radio"
				aria-checked={rank === id}
				class="chip-toggle shrink-0"
				data-active={rank === id}
				onclick={() => (rank = id as Rank)}
			>
				<span class="max-[399px]:hidden">{label}</span><span class="min-[400px]:hidden">
					{short}
				</span>
			</button>
		{/each}
	</div>
	<p class="num text-[0.8125rem] text-ink-3">{plural(ranked.length, countWord)}</p>
</div>

<!-- Columns follow the list's own width, so opening or closing the filter rail re-flows the cards. -->
<div class="@container">
	{#if results.loading && !ranked.length}
		<div
			class="mt-3 grid grid-cols-1 gap-3 @[640px]:grid-cols-2 @[1200px]:grid-cols-3"
			aria-hidden="true"
		>
			{#each Array(4) as _, i (i)}<div
					class="h-[168px] animate-pulse rounded-[12px] bg-surface"
				></div>{/each}
		</div>
	{:else if !ranked.length}
		<EmptyState />
	{:else}
		<ol class="mt-3 grid grid-cols-1 items-start gap-3 @[640px]:grid-cols-2 @[1200px]:grid-cols-3">
			{#each ranked as d, i (d.key)}
				{@const total = d.vehicles.length}
				{@const isOpen = !!open[d.key]}
				<li class="card">
					<div class="flex items-start gap-3 p-4">
						<span class="rank num" aria-hidden="true">{String(i + 1).padStart(2, '0')}</span>
						<div class="min-w-0 flex-1">
							<p class="label-micro flex min-w-0 items-center gap-1.5">
								<span class="truncate">
									{d.make}{d.isDirect && d.hasLocation
										? ` · ${dealerKindLabel(d.dealer, true)}`
										: ''}{multi
										? ` · ${d.models.map((k) => plainName(catalog.get(k)?.model ?? k)).join(' + ')}`
										: ''}
								</span>
								{#if d.dealer.geo?.precision === 'ZIP' || d.dealer.geo?.precision === 'CITY'}<span
										class="shrink-0 text-warn"
									>
										· approx. location
									</span>{/if}
							</p>
							<h3 class="display mt-0.5 truncate text-[1.25rem] leading-tight font-semibold">
								{d.dealer.name}
							</h3>
							<p class="truncate text-[0.8125rem] text-ink-3">
								{#if d.isDirect && !d.hasLocation}
									Direct delivery to {results.query.zip}
								{:else}
									{[d.dealer.address, d.dealer.city, d.dealer.zip].filter(Boolean).join(', ') ||
										'Address not provided by manufacturer'}
								{/if}
							</p>
						</div>
						<p class="num shrink-0 text-right font-mono text-[0.9375rem] font-bold">
							{d.isDirect && !d.hasLocation ? 'Direct' : miles(d.distance)}
						</p>
					</div>

					<div class="px-4">
						{#if d.totalsAllowed}
							<div
								class="bar"
								role="img"
								aria-label="{d.onLot} on lot, {d.inTransit} in transit, {d.inProduction} in production"
							>
								{#if d.onLot}<span class="seg lot" style="flex: {d.onLot}"></span>{/if}
								{#if d.inTransit}<span class="seg transit" style="flex: {d.inTransit}"></span>{/if}
								{#if d.inProduction}<span class="seg prod" style="flex: {d.inProduction}"
									></span>{/if}
							</div>
							<p class="num mt-1.5 flex flex-wrap gap-x-3 text-[0.8125rem] text-ink-2">
								<span>
									<b class="text-volt-ink">{d.onLot}</b>
									{d.isDirect ? 'in stock' : 'on lot'}
								</span>
								<span><b class="text-ink">{d.inTransit}</b> in transit</span>
								{#if d.inProduction}<span>
										<b class="text-ink">{d.inProduction}</b> in production
									</span>{/if}
								{#if d.avgDiscount != null}
									<span
										class="ml-auto font-semibold {d.avgDiscount < 0
											? 'text-savings'
											: d.avgDiscount > 0
												? 'text-markup'
												: 'text-ink-3'}"
									>
										Avg {d.avgDiscount === 0 ? 'at MSRP' : `${delta(d.avgDiscount)} vs MSRP`}
									</span>
								{/if}
							</p>
						{:else}
							{@const scope = results.metaFor(d.models[0])?.scopeLabel?.trim() || undefined}
							<p class="rounded-md bg-surface-2 px-3 py-2 text-[0.8125rem] text-ink-2">
								{scope
									? `Nearest listings (${scope}).`
									: `Nearest listings from this ${d.vehicles[0].attribution?.sourceLabel ?? 'dealer'}.`}
								Totals aren't provided by {d.make}.
							</p>
						{/if}
					</div>

					<div class="mt-3 flex flex-wrap gap-1.5 border-t border-line px-3 py-2.5">
						<button
							type="button"
							class="chip-toggle"
							aria-expanded={isOpen}
							onclick={() => (open[d.key] = !isOpen)}
						>
							{d.totalsAllowed
								? `${total} ${total === 1 ? 'vehicle' : 'vehicles'}`
								: 'View listings'}
							<ChevronDown size={15} class="transition-transform {isOpen ? 'rotate-180' : ''}" />
						</button>
						{#if d.hasLocation}<a
								class="chip-toggle"
								href={mapsHref(d)}
								target="_blank"
								rel="noopener noreferrer"
							>
								<Navigation size={14} />Directions
							</a>{/if}
						{#if d.dealer.phone}<a
								class="chip-toggle"
								href="tel:{d.dealer.phone.replace(/\D/g, '')}"
							>
								<Phone size={14} />{formatPhone(d.dealer.phone)}
							</a>{/if}
						{#if d.dealer.websiteUrl}<a
								class="chip-toggle"
								href={d.dealer.websiteUrl}
								target="_blank"
								rel="noopener noreferrer"
							>
								<ExternalLink size={14} />Website
							</a>{/if}
					</div>

					{#if isOpen}
						<ul class="grid grid-cols-1 gap-1 px-3 pb-3" transition:slide={{ duration: 180 }}>
							{#each d.vehicles as v (v.id)}
								<li class="flex items-center rounded-md bg-surface-2">
									<button
										type="button"
										class="flex min-h-12 min-w-0 flex-1 items-center gap-2.5 px-2.5 py-1.5 text-left"
										onclick={() => (results.selected = v)}
									>
										<PaintChip swatch={v.exteriorSwatch} size={14} />
										<span class="min-w-0 flex-1">
											<span class="flex items-center gap-1.5 text-[0.875rem] font-semibold">
												<span class="min-w-0 truncate">
													<span class="num text-ink-3">{v.modelYear}</span>
													{plainName(v.model)}
													{v.trim ?? ''}
												</span>
												{#if v.drivetrain !== 'UNKNOWN'}<span class="drive-tag shrink-0">
														{v.drivetrain}
													</span>{/if}
											</span>
											<span class="mt-0.5 flex items-center gap-1 text-[0.75rem] text-ink-3">
												<Availability vehicle={v} />
												{#if d.isDirect && !d.hasLocation}
													<span class="shrink-0">·</span>
													<span class="min-w-0 truncate">
														{locatedCityLabel(v.dealer) ?? 'Direct delivery'}
													</span>
												{/if}
											</span>
										</span>
										<span class="shrink-0 text-right">
											<span class="num block text-[0.875rem] font-bold">
												{money(effectivePrice(v))}
											</span>
											<PriceDelta vehicle={v} />
										</span>
									</button>
									<StarButton vehicle={v} />
								</li>
							{/each}
						</ul>
					{/if}
				</li>
			{/each}
		</ol>
	{/if}
</div>

<style>
	.card {
		border-radius: 12px;
		background: var(--surface);
		box-shadow: inset 0 0 0 1px var(--line);
	}
	.rank {
		font-family: var(--font-mono);
		font-size: 0.75rem;
		font-weight: 700;
		color: var(--ink-3);
		padding-top: 2px;
	}
	.bar {
		display: flex;
		gap: 2px;
		height: 10px;
		border-radius: 3px;
		overflow: hidden;
		background: var(--bg-sunken);
	}
	.seg.lot {
		background: var(--volt-ink);
	}
	.seg.transit {
		background: repeating-linear-gradient(
			135deg,
			var(--transit) 0 3px,
			color-mix(in oklab, var(--transit) 45%, transparent) 3px 6px
		);
	}
	.seg.prod {
		box-shadow: inset 0 0 0 1.5px var(--ink-3);
	}
</style>
