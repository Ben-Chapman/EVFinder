<script lang="ts">
	import { fly } from 'svelte/transition';
	import Star from '@lucide/svelte/icons/star';
	import X from '@lucide/svelte/icons/x';
	import { MAX_MODELS, plainName } from '#lib/catalog.ts';
	import { delta, miles, money } from '#lib/format.ts';
	import { effectivePrice, priceDelta, useResults } from '#lib/results.svelte.ts';
	import { resultsHref } from '#lib/search-url.ts';
	import type { Vehicle } from '#lib/types.ts';
	import { SHORTLIST_MAX, shortlist } from '#lib/ui.svelte.ts';
	import Disclaimer from '../ui/Disclaimer.svelte';
	import PaintChip from '../ui/PaintChip.svelte';
	import ShareButton from '../ui/ShareButton.svelte';
	import Sheet from '../ui/Sheet.svelte';
	import Availability from './Availability.svelte';
	import VehicleMedia from './VehicleMedia.svelte';

	// The Comparator: floating ★ Comparator (N) pill and the side-by-side comparison of up to 5 starred VINs.
	const results = useResults();
	const list = $derived(shortlist.vehicles);

	const best = $derived.by(() => {
		const comparablePrices =
			list.length > 1 &&
			list.every((v) => v.pricing.advertised != null && (results.metaFor(v.modelKey)?.totalsAllowed ?? true));
		const prices = comparablePrices
			? list.map((v) => v.pricing.advertised).filter((p): p is number => p != null)
			: [];
		const dists = list.map((v) => v.distanceMiles).filter((d): d is number => d != null);
		const ranges = list.map((v) => v.specs.rangeMiles).filter((r): r is number => r != null);
		const minPrice = prices.length > 1 ? Math.min(...prices) : null;
		const maxPrice = prices.length > 1 ? Math.max(...prices) : null;
		const minDist = dists.length > 1 ? Math.min(...dists) : null;
		const maxDist = dists.length > 1 ? Math.max(...dists) : null;
		const minRange = ranges.length > 1 ? Math.min(...ranges) : null;
		const maxRange = ranges.length > 1 ? Math.max(...ranges) : null;
		return {
			price: minPrice != null && maxPrice != null && maxPrice > minPrice ? minPrice : null,
			dist: minDist != null && maxDist != null && maxDist > minDist ? minDist : null,
			range: minRange != null && maxRange != null && maxRange - minRange >= 5 ? maxRange : null
		};
	});

	const ROWS: { label: string; cell: (v: Vehicle) => string; best?: (v: Vehicle) => boolean }[] = [
		{ label: 'Price', cell: (v) => money(effectivePrice(v)), best: (v) => best.price != null && v.pricing.advertised === best.price },
		{ label: 'MSRP', cell: (v) => money(v.msrp) },
		{ label: 'vs MSRP', cell: (v) => { const d = priceDelta(v); return d == null ? 'MSRP only' : d === 0 ? 'At MSRP' : delta(d); } },
		{ label: 'Trim', cell: (v) => v.trim ?? 'Not listed' },
		{ label: 'Drivetrain', cell: (v) => (v.drivetrain === 'UNKNOWN' ? 'Not listed' : (v.drivetrainLabel ?? v.drivetrain)) },
		{ label: 'EPA range', cell: (v) => (v.specs.rangeMiles ? `${v.specs.rangeMiles} mi` : 'Not listed'), best: (v) => best.range != null && v.specs.rangeMiles === best.range },
		{ label: 'Horsepower', cell: (v) => (v.specs.horsepower ? `${v.specs.horsepower} hp` : 'Not listed') },
		{ label: 'Interior', cell: (v) => v.interiorColor ?? 'Not listed' },
		{ label: 'Status', cell: () => '' },
		{ label: 'Dealer', cell: (v) => v.dealer.name },
		{ label: 'Distance', cell: (v) => miles(v.distanceMiles), best: (v) => best.dist != null && v.distanceMiles === best.dist },
		{ label: 'VIN', cell: (v) => v.vin }
	];

	// A shared link carries the pinned VINs plus every model needed to load them (pinned models first).
	function shareUrl() {
		const models = [...new Set([...list.map((v) => v.modelKey), ...results.query.models])].slice(0, MAX_MODELS);
		const href = resultsHref({ models, zip: results.query.zip, radius: results.query.radius });
		return `${location.origin}${href}&pins=${list.map((v) => v.vin).join(',')}&compare=1`;
	}
</script>

{#if list.length && !shortlist.dismissed}
	<div class="pointer-events-none fixed inset-x-0 bottom-0 z-40 flex justify-center px-3 pb-[max(12px,env(safe-area-inset-bottom))]" transition:fly={{ y: 40, duration: 220 }}>
		<div class="pointer-events-auto flex max-w-full items-center gap-1 rounded-[12px] bg-[#0c0f14] p-1.5 text-white shadow-lift ring-1 ring-white/10">
			<button type="button" class="btn-volt h-11 px-4 text-[0.9375rem]" onclick={() => (shortlist.open = true)}>
				<Star size={16} fill="currentColor" /> Comparator ({list.length})
			</button>
			<button
				type="button"
				class="grid size-11 place-items-center rounded-md text-white/70 hover:bg-white/10 hover:text-white"
				aria-label="Hide Comparator bar (starred vehicles stay starred)"
				onclick={() => shortlist.dismiss()}
			>
				<X size={18} />
			</button>
		</div>
	</div>
{/if}

<!-- Desktop width fits the label column plus 260px per vehicle, so 2 cars never sit in a 1120px void. -->
<Sheet
	bind:open={shortlist.open}
	title="Compare {list.length} of {SHORTLIST_MAX} VINs"
	kicker="Comparator"
	variant="center"
	width={list.length ? `min(calc(116px + ${list.length} * 260px), 94vw)` : 'min(560px, 94vw)'}
>
	{#snippet actions()}
		{#if list.length}<ShareButton url={shareUrl} message="Comparator link copied to clipboard" ariaLabel="Share Comparator link" />{/if}
	{/snippet}

	{#if list.length}
		<div class="scroller overflow-x-auto" style="--n: {list.length}">
			<table class="border-separate border-spacing-0 text-[0.8125rem]">
				<colgroup>
					<col class="label-col" />
					{#each list as v (v.vin)}<col />{/each}
				</colgroup>
				<thead>
					<tr>
						<th class="corner" scope="col"><span class="sr-only">Attribute</span></th>
						{#each list as v (v.vin)}
							<th scope="col" class="vcol">
								<div class="relative">
									<button type="button" class="block w-full min-w-0 text-left" onclick={() => { shortlist.open = false; results.selected = v; }}>
										<VehicleMedia vehicle={v} size="thumb" class="w-full rounded-[8px]" />
										<span class="label-micro mt-2 block truncate">{v.make} · {v.modelYear}</span>
										<span class="display block text-[1.0625rem] leading-tight font-semibold">{plainName(v.model)}</span>
										<span class="mt-1 flex min-w-0 items-center gap-1.5 text-[0.75rem] font-medium text-ink-2">
											<PaintChip swatch={v.exteriorSwatch} size={12} />
											<span class="min-w-0 truncate" title={v.exteriorColor ?? undefined}>{v.exteriorColor ?? 'Not listed'}</span>
										</span>
									</button>
									<button
										type="button"
										class="absolute -top-1.5 -right-1.5 grid size-11 place-items-center text-ink-2 hover:text-ink"
										aria-label="Remove {v.vin} from Comparator"
										onclick={() => shortlist.toggle(v)}
									>
										<span class="grid size-8 place-items-center rounded-full bg-surface/90 shadow-hair"><X size={15} /></span>
									</button>
								</div>
							</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each ROWS as r (r.label)}
						<tr>
							<th scope="row" class="rowh label-micro">{r.label}</th>
							{#each list as v (v.vin)}
								{@const isBest = r.best?.(v) ?? false}
								<td class="num {isBest ? 'best' : ''}">
									{#if r.label === 'Price'}
										<span class="inline-flex flex-wrap items-center gap-1">
											<span>{r.cell(v)}</span>
											{#if v.pricing.advertised == null}
												{@const disclaimer = v.attribution?.disclaimer ?? results.metaFor(v.modelKey)?.disclaimer}
												{@const sourceLabel = v.attribution?.sourceLabel ?? results.metaFor(v.modelKey)?.sourceLabel}
												<span class="msrp-tag">MSRP</span>
												{#if disclaimer}
													<Disclaimer text={disclaimer} source={sourceLabel ? `Source: ${sourceLabel}` : undefined} />
												{/if}
											{/if}
										</span>
									{:else if r.label === 'Status'}
										<span class="block min-w-0 [&>span]:whitespace-normal"><Availability vehicle={v} /></span>
									{:else if r.label === 'Interior'}
										<span class="line-clamp-2" title={v.interiorColor ?? 'Not listed'}>{r.cell(v)}</span>
									{:else if r.label === 'VIN'}
										<span class="break-all">{r.cell(v)}</span>
									{:else}
										{r.cell(v)}
									{/if}
									{#if isBest}<span class="sr-only"> (best)</span>{/if}
								</td>
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{:else}
		<p class="p-8 text-center text-ink-3">Star vehicles in any view to compare them here.</p>
	{/if}
	{#snippet footer()}
		<div class="flex justify-end">
			<button type="button" class="btn-ghost h-11 px-4" onclick={() => shortlist.clear()}>Clear all</button>
		</div>
	{/snippet}
</Sheet>

<style>
	/* Positioned so absolutely positioned descendants (sr-only "(best)" notes) scroll and clip with the table
	   instead of widening the sheet. */
	.scroller {
		position: relative;
		--label: 76px;
	}
	/* Fixed layout: a 76px (phone) / 116px label column and equal vehicle columns, so every image box is the
	   same size. Phones scroll sideways inside .scroller, never the page; the label column stays pinned. */
	table {
		table-layout: fixed;
		width: 100%;
		/* 160px per vehicle keeps a full VIN on one line. */
		min-width: calc(var(--label) + var(--n) * 160px);
	}
	.label-col {
		width: var(--label);
	}
	.corner,
	.rowh {
		position: sticky;
		left: 0;
		z-index: 1;
		background: var(--surface);
		text-align: left;
		padding: 8px 6px;
		font-size: 0.625rem;
		letter-spacing: 0.04em;
		border-right: 1px solid var(--line);
		overflow-wrap: anywhere;
	}
	.vcol {
		padding: 8px;
		text-align: left;
		font-weight: 400;
		vertical-align: top;
		border-bottom: 1px solid var(--line-strong);
	}
	td {
		padding: 8px;
		border-bottom: 1px solid var(--line);
		color: var(--ink);
		vertical-align: top;
		overflow-wrap: anywhere;
	}
	@media (min-width: 768px) {
		.scroller {
			--label: 116px;
		}
		.corner,
		.rowh {
			padding: 8px 12px;
			font-size: var(--text-micro);
			letter-spacing: 0.08em;
		}
		.vcol {
			padding: 12px;
		}
		td {
			padding: 9px 12px;
		}
	}
	.msrp-tag {
		display: inline-flex;
		align-items: center;
		height: 18px;
		padding: 0 5px;
		border-radius: var(--radius-plate);
		color: var(--ink-3);
		box-shadow: inset 0 0 0 1px var(--line-strong);
		font-family: var(--font-mono);
		font-size: 0.625rem;
		font-weight: 650;
		letter-spacing: 0.08em;
		white-space: nowrap;
	}
	tbody tr:nth-child(odd) td,
	tbody tr:nth-child(odd) .rowh {
		background: var(--surface-2);
	}
	.best {
		font-weight: 700;
		color: var(--savings);
		box-shadow: inset 3px 0 0 var(--volt-ink);
	}
</style>
