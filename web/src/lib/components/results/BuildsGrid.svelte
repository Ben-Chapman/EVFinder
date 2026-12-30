<script lang="ts">
	import { Switch } from 'bits-ui';
	import { slide } from 'svelte/transition';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import {
		hasVin,
		isDirect,
		isLocalVehicle,
		locatedCityLabel,
		vehicleDisclaimer,
		vehicleDisclaimerSource
	} from '#lib/api/mappers.ts';
	import { buildCountTier, count, delta, miles, money, plural } from '#lib/format/format.ts';
	import {
		effectivePrice,
		priceDelta,
		useResults,
		type BuildGroup
	} from '#lib/state/results.svelte.ts';
	import { writeStoredGroup } from '#lib/state/ui.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import Disclaimer from '../ui/Disclaimer.svelte';
	import PaintChip from '../ui/PaintChip.svelte';
	import PriceDelta from '../ui/PriceDelta.svelte';
	import Availability from './Availability.svelte';
	import EmptyState from './EmptyState.svelte';
	import StarButton from './StarButton.svelte';
	import VehicleMedia from './VehicleMedia.svelte';

	// Builds: 16:10 showroom cards. Identical (year, model, trim, drivetrain, paint) collapse into one
	// card by default; "Every VIN" shows each car with a Dealer · Distance · Price-delta ribbon.
	const results = useResults();
	let expanded = $state<Record<string, boolean>>({});
	let limit = $state(48);
	const items = $derived(results.groupBuilds ? results.groups : results.sorted);
	const anyNoVin = $derived(results.sorted.some((v) => v.vin == null));
</script>

<div class="builds-toolbar mt-3 flex flex-wrap items-center justify-between gap-2">
	<label class="flex h-11 cursor-pointer items-center gap-2.5 text-[0.875rem] font-semibold">
		<Switch.Root
			bind:checked={results.groupBuilds}
			onCheckedChange={(v) => writeStoredGroup(v)}
			class="relative inline-flex h-6 w-11 shrink-0 items-center rounded-full bg-line-strong p-0.5 transition-colors data-[state=checked]:bg-volt-ink"
		>
			<Switch.Thumb
				class="block size-5 rounded-full bg-surface shadow-hair transition-transform data-[state=checked]:translate-x-5"
			/>
		</Switch.Root>
		Group identical builds
	</label>
	<p class="num text-[0.8125rem] text-ink-3">
		{#if results.groupBuilds}{plural(results.groups.length, 'build')} from {plural(
				results.sorted.length,
				'vehicle'
			)}{:else}{anyNoVin ? 'Every listing' : 'Every VIN'} · {plural(
				results.sorted.length,
				'vehicle'
			)}{/if}
	</p>
</div>

{#snippet groupSummary(g: BuildGroup)}
	{@const groupMeta = results.metaFor(g.lead.modelKey)}
	{@const disclaimer = vehicleDisclaimer(g.lead, groupMeta)}
	{@const disclaimerSource = vehicleDisclaimerSource(g.lead, groupMeta)}
	{@const groupNearest =
		g.nearest == null && g.vehicles.some(isDirect)
			? 'Direct delivery'
			: `Nearest ${miles(g.nearest)}`}
	{#if !g.totalsAllowed}
		<p class="num flex flex-wrap items-center gap-x-1.5 text-ink-2">
			<span class="inline-flex items-center gap-0.5">
				<span>
					{g.vehicles.length > 1 ? 'From ' : ''}<b class="font-semibold text-ink">
						{money(g.minPrice)}
					</b> <span class="font-mono text-[0.6875rem] tracking-[0.06em] text-ink-3">MSRP</span>
				</span>
				{#if disclaimer}
					<Disclaimer text={disclaimer} source={disclaimerSource} />
				{/if}
			</span>
			<span class="text-ink-3">·</span>
			<span>{g.vehicles.length > 1 ? 'Multiple nearby' : 'Nearby listing'}</span>
			<span class="text-ink-3">·</span>
			<span>{groupNearest}</span>
		</p>
	{:else}
		<div class="num text-ink-2">
			<p class="flex flex-wrap gap-x-1.5">
				<span>
					<b class="font-semibold text-ink">{g.vehicles.length}</b> matching {g.vehicles.length ===
					1
						? 'vehicle'
						: 'vehicles'}
				</span>
				<span class="text-ink-3">·</span>{#if disclaimer}<span
						class="inline-flex items-center gap-0.5"
					>
						<span>From <b class="font-semibold text-ink">{money(g.minPrice)}</b></span><Disclaimer
							text={disclaimer}
							source={disclaimerSource}
						/>
					</span>{:else}<span>
						From <b class="font-semibold text-ink">{money(g.minPrice)}</b>
					</span>{/if}
			</p>
			<p class="flex flex-wrap gap-x-1.5">
				<span class={g.onLot ? 'text-volt-ink font-semibold' : ''}>
					{g.onLot}
					{isDirect(g.lead) ? 'in stock' : 'on lot'}
				</span>
				<span class="text-ink-3">·</span><span>{groupNearest}</span>
			</p>
		</div>
	{/if}
{/snippet}

<!-- Columns follow the grid's own width, so opening or closing the filter rail re-flows the cards. -->
<div class="@container">
	{#if results.loading && !items.length}
		<div
			class="builds-grid mt-3 grid grid-cols-1 gap-3 @[600px]:grid-cols-2 @[900px]:grid-cols-3 @[1180px]:grid-cols-4"
			aria-hidden="true"
		>
			{#each Array(6) as _, i (i)}<div
					class="aspect-[16/14] animate-pulse rounded-[12px] bg-surface"
				></div>{/each}
		</div>
	{:else if !items.length}
		<EmptyState />
	{:else}
		<ul
			class="builds-grid mt-3 grid grid-cols-1 gap-3 @[600px]:grid-cols-2 @[900px]:grid-cols-3 @[1180px]:grid-cols-4"
			aria-label={results.groupBuilds ? 'Builds' : 'Vehicles'}
		>
			{#if results.groupBuilds}
				{#each results.groups.slice(0, limit) as g (g.key)}
					{@const v = g.lead}
					{@const single = g.vehicles.length === 1}
					{@const open = !!expanded[g.key]}
					<li class="card group flex flex-col">
						<button
							type="button"
							class="block text-left"
							onclick={() => (single ? (results.selected = v) : (expanded[g.key] = !open))}
							aria-expanded={single ? undefined : open}
						>
							<span class="relative block">
								<VehicleMedia vehicle={v} />
								<span class="tag-pill tag-year num">{v.modelYear}</span>
								{#if !single}
									<span
										class="tag-pill tag-count num"
										data-tier={buildCountTier(g.vehicles.length)}
										role="img"
										aria-label="{g.vehicles.length} identical builds"
									>
										×{g.vehicles.length}
									</span>
								{/if}
							</span>
							<span class="builds-card-body block px-3.5 pt-3">
								<span class="label-micro block">{v.make}</span>
								<span
									class="builds-card-title display block text-[1.25rem] leading-tight font-semibold"
								>
									{plainName(v.model)}
									{v.trim ?? ''}
									<span class="text-ink-3">{v.drivetrain === 'UNKNOWN' ? '' : v.drivetrain}</span>
								</span>
								<span class="mt-1 flex items-center gap-1.5 text-[0.8125rem] text-ink-2">
									<PaintChip swatch={v.exteriorSwatch} size={14} />{v.exteriorColor ??
										'Color not listed'}
								</span>
							</span>
						</button>
						<div class="builds-card-foot mt-auto px-3.5 pt-2 pb-3 text-[0.8125rem]">
							{@render groupSummary(g)}
							{#if single}
								<p class="mt-1 flex items-center gap-1.5 text-ink-3">
									<Availability vehicle={v} /><span class="shrink-0">·</span><span
										class="min-w-0 truncate"
									>
										{isLocalVehicle(v, results.query.radius)
											? v.dealer.name
											: (locatedCityLabel(v.dealer) ?? 'Direct delivery')}
									</span>
								</p>
							{:else}
								<button
									type="button"
									class="builds-expand-btn mt-2 flex h-11 w-full items-center justify-between rounded-md px-3 font-semibold shadow-[inset_0_0_0_1px_var(--line-strong)] hover:bg-surface-2"
									aria-expanded={open}
									onclick={() => (expanded[g.key] = !open)}
								>
									{#if g.vehicles.every((x) => !hasVin(x))}
										{open ? 'Hide' : 'Choose'} configuration
									{:else if g.vehicles.every(isDirect)}
										{open ? 'Hide' : 'Choose'} exact VIN &amp; location
									{:else}
										{open ? 'Hide' : 'Choose'} exact VIN &amp; dealer
									{/if}
									<ChevronDown size={16} class="transition-transform {open ? 'rotate-180' : ''}" />
								</button>
								{#if open}
									<ul class="mt-2 grid grid-cols-1 gap-1" transition:slide={{ duration: 180 }}>
										{#each g.vehicles as x (x.id)}
											<li class="flex items-center gap-1 rounded-md bg-surface-2">
												<button
													type="button"
													class="flex min-h-11 min-w-0 flex-1 items-center gap-2 px-2.5 py-1.5 text-left"
													onclick={() => (results.selected = x)}
												>
													<span class="min-w-0 flex-1">
														<span class="block truncate font-medium">
															{isLocalVehicle(x, results.query.radius)
																? x.dealer.name
																: (locatedCityLabel(x.dealer) ?? x.interiorColor ?? x.dealer.name)}
														</span>
														<span class="num flex items-center gap-1.5 text-[0.75rem] text-ink-3">
															<Availability
																vehicle={x}
																detailed={!isLocalVehicle(x, results.query.radius)}
															/>{#if isLocalVehicle(x, results.query.radius)}
																· {miles(x.distanceMiles)}{/if}
														</span>
													</span>
													<span class="text-right">
														<span class="num block font-bold">{money(effectivePrice(x))}</span>
														<PriceDelta vehicle={x} />
													</span>
													<ChevronRight size={15} class="shrink-0 text-ink-3" />
												</button>
												<StarButton vehicle={x} />
											</li>
										{/each}
									</ul>
								{/if}
							{/if}
						</div>
					</li>
				{/each}
			{:else}
				{#each results.sorted.slice(0, limit) as v (v.id)}
					{@const d = priceDelta(v)}
					<li class="card group relative flex flex-col">
						<button type="button" class="block text-left" onclick={() => (results.selected = v)}>
							<span class="relative block">
								<VehicleMedia vehicle={v} />
								<span class="tag-pill tag-year num">{v.modelYear}</span>
								<span class="ribbon num">
									<span class="truncate">
										{isLocalVehicle(v, results.query.radius)
											? v.dealer.name
											: (locatedCityLabel(v.dealer) ?? v.dealer.name)}
									</span>
									<span>
										{isLocalVehicle(v, results.query.radius) ? miles(v.distanceMiles) : 'Direct'}
									</span>
									<span
										class={d == null
											? 'text-white/70'
											: d < 0
												? 'text-[#9ff26a]'
												: d > 0
													? 'text-[#ffb199]'
													: ''}
									>
										{d == null ? 'MSRP only' : d === 0 ? 'At MSRP' : delta(d)}
									</span>
								</span>
							</span>
							<span class="builds-card-body block px-3.5 pt-3 pb-3">
								<span class="label-micro block">{v.make}</span>
								<span
									class="builds-card-title display block text-[1.1875rem] leading-tight font-semibold"
								>
									{plainName(v.model)}
									{v.trim ?? ''}
									<span class="text-ink-3">{v.drivetrain === 'UNKNOWN' ? '' : v.drivetrain}</span>
								</span>
								<span class="mt-1 flex items-center gap-1.5 text-[0.8125rem] text-ink-2">
									<PaintChip swatch={v.exteriorSwatch} size={14} />{v.exteriorColor}
								</span>
								<span class="num mt-1.5 flex items-center justify-between text-[0.8125rem]">
									<Availability vehicle={v} />
									<b class="text-[1rem]">{money(effectivePrice(v))}</b>
								</span>
							</span>
						</button>
						<div class="absolute top-1.5 right-1.5">
							<StarButton vehicle={v} class="bg-surface/80 backdrop-blur" />
						</div>
					</li>
				{/each}
			{/if}
		</ul>
		{#if items.length > limit}
			<button type="button" class="btn-ghost mt-3 h-12 w-full" onclick={() => (limit += 48)}>
				Show more ({count(items.length - limit)} left)
			</button>
		{/if}
	{/if}
</div>

<style>
	.card {
		overflow: hidden;
		border-radius: 12px;
		background: var(--surface);
		box-shadow:
			inset 0 0 0 1px var(--line),
			var(--shadow-sm);
		transition: box-shadow 0.15s;
	}
	.card:hover {
		box-shadow:
			inset 0 0 0 1px var(--line-strong),
			var(--shadow-lg);
	}
	.tag-pill {
		position: absolute;
		top: 10px;
		padding: 4px 11px;
		border-radius: 99px;
		background: color-mix(in oklab, var(--surface) 88%, transparent);
		backdrop-filter: blur(6px);
		font-family: var(--font-mono);
		font-size: 0.9375rem;
		line-height: 1.2;
		letter-spacing: 0.01em;
		font-weight: 700;
		box-shadow: inset 0 0 0 1px var(--line);
	}
	.tag-year {
		left: 10px;
	}
	.tag-count {
		right: 10px;
		backdrop-filter: none;
	}
	.tag-count[data-tier='1'] {
		background: var(--count-t1-bg);
		color: var(--count-t1-fg);
		box-shadow:
			var(--shadow-sm),
			inset 0 0 0 1.5px var(--count-t1-border);
	}
	.tag-count[data-tier='2'] {
		background: var(--count-t2-bg);
		color: var(--count-t2-fg);
		box-shadow:
			var(--shadow-sm),
			inset 0 0 0 1.5px var(--count-t2-border);
	}
	.tag-count[data-tier='3'] {
		background: var(--count-t3-bg);
		color: var(--count-t3-fg);
		box-shadow:
			var(--shadow-sm),
			inset 0 0 0 1.5px var(--count-t3-border);
	}
	.tag-count[data-tier='4'] {
		background: var(--count-t4-bg);
		color: var(--count-t4-fg);
		box-shadow:
			var(--shadow-sm),
			inset 0 0 0 1.5px var(--count-t4-border);
	}
	/* Phone landscape (667x375, 844x390, 932x430): 3–4 dense build columns; portrait/tablet/desktop unchanged. */
	@media (orientation: landscape) and (max-height: 500px) {
		.builds-toolbar {
			margin-top: 0.375rem;
		}
		.builds-toolbar label {
			height: 2.25rem;
			font-size: 0.8125rem;
		}
		.builds-grid {
			margin-top: 0.375rem;
			grid-template-columns: repeat(3, minmax(0, 1fr));
			gap: 0.5rem;
		}
		.builds-card-body {
			padding: 0.5rem 0.625rem 0;
		}
		.builds-card-foot {
			padding: 0.375rem 0.625rem 0.5rem;
			font-size: 0.75rem;
		}
		.builds-card-title {
			font-size: 0.9688rem;
		}
		.builds-expand-btn {
			height: 2.25rem;
			padding: 0 0.5rem;
			font-size: 0.75rem;
		}
		.tag-pill {
			top: 6px;
			padding: 3px 8px;
			font-size: 0.8125rem;
		}
		.tag-year {
			left: 6px;
		}
		.tag-count {
			right: 6px;
		}
	}
	@media (orientation: landscape) and (max-height: 500px) and (min-width: 820px) {
		.builds-grid {
			grid-template-columns: repeat(4, minmax(0, 1fr));
		}
	}
	.ribbon {
		position: absolute;
		left: 0;
		right: 0;
		bottom: 0;
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto auto;
		gap: 10px;
		align-items: center;
		padding: 6px 10px;
		background: rgb(8 10 14 / 0.86);
		color: #fff;
		font-size: 0.75rem;
		font-weight: 700;
		letter-spacing: 0.01em;
	}
</style>
