<script lang="ts">
	import ArrowDown from '@lucide/svelte/icons/arrow-down';
	import ArrowUp from '@lucide/svelte/icons/arrow-up';
	import {
		isDirect,
		isLocalVehicle,
		locatedCityLabel,
		vehicleDisclaimer,
		vehicleDisclaimerSource
	} from '#lib/api/mappers.ts';
	import type { SortKey } from '#lib/api/types.ts';
	import { miles, money } from '#lib/format/format.ts';
	import { effectivePrice, useResults } from '#lib/state/results.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import Disclaimer from '../ui/Disclaimer.svelte';
	import PaintChip from '../ui/PaintChip.svelte';
	import PriceDelta from '../ui/PriceDelta.svelte';
	import Availability from './Availability.svelte';
	import EmptyState from './EmptyState.svelte';
	import StarButton from './StarButton.svelte';

	// Desktop Compare: dense, sortable (aria-sort), sticky header, tabular numerals.
	const results = useResults();
	let limit = $state(120);
	// Cross-shopping: name the make so rows from different brands read apart without color codes.
	const multi = $derived(results.query.models.length > 1);
	const allDirect = $derived(results.sorted.length > 0 && results.sorted.every(isDirect));
	const anyLocalDirect = $derived(
		results.sorted.some((v) => isLocalVehicle(v, results.query.radius))
	);
	const allNoVin = $derived(
		results.sorted.length > 0 && results.sorted.every((v) => v.vin == null)
	);
	const anyNoVin = $derived(results.sorted.some((v) => v.vin == null));

	// Header clicks drive the same sort as the rail's menu (results.setSort), so the two never disagree.
	const COLS = $derived<
		{
			id: string;
			sort: SortKey | null;
			label: string;
			fullLabel?: string;
			width: string;
		}[]
	>([
		{ id: 'vehicle', sort: 'vehicle', label: 'Vehicle', width: '23%' },
		{ id: 'color', sort: 'color', label: 'Exterior / Interior', width: '26%' },
		{ id: 'drive', sort: 'drive', label: 'Drive', fullLabel: 'Drivetrain', width: '56px' },
		// Fits a six-figure MSRP and a five-figure delta badge on one line; with a disclaimer icon too, the
		// badge wraps under the MSRP instead of being clipped.
		{ id: 'price', sort: 'price', label: 'Price', width: '192px' },
		{ id: 'status', sort: 'stock', label: 'Availability', width: '25%' },
		{
			id: 'dealer',
			sort: 'distance',
			label: allDirect ? (anyLocalDirect ? 'Location · Distance' : 'Seller') : 'Dealer · Distance',
			width: '26%'
		},
		{
			id: 'vin',
			sort: null,
			label: allNoVin ? 'Listing ID' : anyNoVin ? 'VIN / ID' : 'VIN',
			width: '160px'
		}
	]);
	/** Column showing the current sort; the dealer column also stands for the menu's sort by dealer name. */
	const activeId = $derived(
		results.sort === 'dealer' ? 'dealer' : COLS.find((c) => c.sort === results.sort)?.id
	);
</script>

{#if results.loading && !results.sorted.length}
	<div class="mt-3 grid grid-cols-1 gap-1" aria-hidden="true">
		{#each Array(10) as _, i (i)}<div
				class="h-[52px] animate-pulse rounded-[6px] bg-surface"
			></div>{/each}
	</div>
{:else if !results.sorted.length}
	<EmptyState />
{:else}
	<div class="table-region mt-3">
		<div class="wrap rounded-[10px] border border-line bg-surface">
			<table class="w-full table-fixed border-separate border-spacing-0 text-[0.8125rem]">
				<colgroup>
					<col class="col-star" style="width: 44px" />
					{#each COLS as c (c.id)}<col class="col-{c.id}" style="width: {c.width}" />{/each}
				</colgroup>
				<caption class="sr-only">
					Matching vehicles, {results.sorted.length} rows. Column headers sort.
				</caption>
				<thead>
					<tr>
						<th scope="col" class="col-star w-11"><span class="sr-only">Compare</span></th>
						{#each COLS as c (c.id)}
							{@const on = activeId === c.id}
							<th
								scope="col"
								class="col-{c.id}"
								title={c.fullLabel}
								aria-sort={c.sort
									? on
										? results.sortDir === 1
											? 'ascending'
											: 'descending'
										: 'none'
									: undefined}
							>
								{#if c.sort}
									{@const key = c.sort}
									<button
										type="button"
										class="th-sort inline-flex items-center gap-0.5 hover:text-ink"
										aria-label={c.fullLabel}
										title={c.fullLabel}
										onclick={() => results.setSort(key)}
									>
										<span class="th-label">{c.label}</span>
										{#if on}
											{#if results.sortDir === 1}<ArrowUp
													size={12}
													strokeWidth={2.5}
													class="shrink-0"
												/>{:else}<ArrowDown size={12} strokeWidth={2.5} class="shrink-0" />{/if}
										{/if}
									</button>
								{:else}
									<span class="th-static inline-flex items-center">
										<span class="th-label">{c.label}</span>
									</span>
								{/if}
							</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each results.sorted.slice(0, limit) as v (v.id)}
						{@const rowMeta = results.metaFor(v.modelKey)}
						{@const rowDisclaimer = vehicleDisclaimer(v, rowMeta)}
						{@const rowDisclaimerSource = vehicleDisclaimerSource(v, rowMeta)}
						{@const local = isLocalVehicle(v, results.query.radius)}
						<tr class="group" onclick={() => (results.selected = v)}>
							<td class="col-star w-11"><StarButton vehicle={v} /></td>
							<td class="col-vehicle">
								<button
									type="button"
									class="block w-full min-w-0 text-left"
									onclick={(e) => {
										e.stopPropagation();
										results.selected = v;
									}}
								>
									<span
										class="display block truncate text-[0.9688rem] leading-tight font-semibold group-hover:underline group-hover:decoration-line-strong group-hover:underline-offset-4"
										title="{v.modelYear} {v.make} {plainName(v.model)}"
									>
										<span class="num text-ink-3">{v.modelYear}</span>{#if multi}&nbsp;<span
												class="text-ink-2"
											>
												{v.make}
											</span>{/if}
										{plainName(v.model)}
									</span>
									{#if v.trim}<span class="block truncate text-ink-2" title={v.trim}>
											{v.trim}
										</span>{/if}
								</button>
							</td>
							<td class="col-color">
								<div class="color-grid">
									<span class="label-micro">EXT</span>
									<PaintChip swatch={v.exteriorSwatch} size={14} />
									<span class="truncate text-ink">{v.exteriorColor ?? 'N/A'}</span>
									<span class="label-micro">INT</span>
									<PaintChip
										swatch={v.interiorSwatch ? { hex: v.interiorSwatch } : null}
										size={14}
									/>
									<span
										class="truncate text-ink"
										title={v.interiorColor ?? 'Not listed by manufacturer'}
									>
										{v.interiorColor ?? 'Not listed'}
									</span>
								</div>
							</td>
							<td
								class="col-drive whitespace-nowrap font-medium text-ink-2"
								title={v.drivetrainLabel ?? v.drivetrain}
							>
								{v.drivetrain === 'UNKNOWN' ? '—' : v.drivetrain}
							</td>
							<td class="col-price text-left">
								<span class="num block whitespace-nowrap text-[0.9375rem] font-bold">
									{money(effectivePrice(v))}
								</span>
								<span class="mt-0.5 flex flex-wrap items-center justify-start gap-x-1.5 gap-y-0.5">
									{#if v.pricing.advertised != null}
										<span class="num whitespace-nowrap text-ink-3">MSRP {money(v.msrp)}</span>
										{#if rowDisclaimer}
											<Disclaimer text={rowDisclaimer} source={rowDisclaimerSource} />
										{/if}
									{/if}
									<PriceDelta vehicle={v} showDisclaimer={v.pricing.advertised == null} />
								</span>
							</td>
							<td class="col-status text-ink-2"><Availability vehicle={v} /></td>
							<td class="col-dealer">
								<span class="block truncate font-medium">
									{local ? v.dealer.name : `${v.make} Direct`}
								</span>
								{#if !local}
									<span class="block truncate text-ink-3">
										{locatedCityLabel(v.dealer) ?? 'Direct delivery'}
									</span>
								{:else}
									<span class="num block truncate text-ink-3">
										{miles(v.distanceMiles)}{v.dealer.city ? ` · ${v.dealer.city}` : ''}
									</span>
								{/if}
							</td>
							<td class="col-vin" onclick={(e) => e.stopPropagation()}>
								{#if v.vin}
									<span
										class="num block whitespace-nowrap font-sans text-[0.8125rem] text-ink-2 select-text cursor-text"
										data-table-vin
										title={v.vin}
									>
										{v.vin}
									</span>
								{:else}
									<span
										class="num block whitespace-nowrap font-mono text-[0.8125rem] text-ink-2 select-text cursor-text"
										data-table-vin
										title="Listing ID: {v.id} (VIN assigned after order)"
									>
										{v.id.slice(0, 8)}…
									</span>
								{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	</div>
	{#if results.sorted.length > limit}
		<button type="button" class="btn-ghost mt-3 h-11 w-full" onclick={() => (limit += 120)}>
			Show more
		</button>
	{/if}
{/if}

<style>
	.table-region {
		container-type: inline-size;
	}
	th {
		position: sticky;
		top: 108px;
		z-index: 2;
		height: 40px;
		padding: 0 8px;
		text-align: left;
		background: var(--surface-2);
		border-bottom: 1px solid var(--line-strong);
		font-family: var(--font-display);
		font-size: 0.875rem;
		line-height: 1.2;
		font-weight: 600;
		letter-spacing: 0.01em;
		color: var(--ink-2);
	}
	th.col-star {
		padding: 0;
	}
	th.col-drive,
	td.col-drive {
		padding-left: 5px;
		padding-right: 5px;
	}
	.th-sort,
	.th-static {
		min-height: 36px;
		max-width: 100%;
		text-align: left;
		line-height: 1.2;
	}
	th:first-child {
		border-top-left-radius: 10px;
	}
	th:last-child {
		border-top-right-radius: 10px;
	}
	th[aria-sort='ascending'],
	th[aria-sort='descending'] {
		color: var(--ink);
		box-shadow: inset 0 -2px 0 var(--volt-ink);
	}
	td {
		padding: 7px 8px;
		overflow: hidden;
		border-bottom: 1px solid var(--line);
		vertical-align: middle;
		cursor: pointer;
	}
	td.col-star {
		padding: 0;
	}
	td.col-vin {
		cursor: text;
	}
	.color-grid {
		display: grid;
		grid-template-columns: auto 14px minmax(0, 1fr);
		align-items: center;
		gap: 2px 6px;
	}
	.col-price :global(.badge) {
		height: 21px;
		font-size: 0.8125rem;
	}
	.col-price :global(.badge.flat) {
		font-size: 0.8125rem;
		letter-spacing: 0.04em;
	}
	tbody tr:last-child td {
		border-bottom: 0;
	}
	tbody tr:hover td {
		background: color-mix(in oklab, var(--volt) 6%, var(--surface));
	}
	/* Narrow desktop fit (e.g. 1024px with filters closed, ~983px): tighten cell padding slightly so all 8 columns
	   fit cleanly on one line without horizontal scrolling. */
	@container (max-width: 1060px) {
		th {
			padding: 0 6px;
		}
		td {
			padding: 7px 6px;
		}
		th.col-star,
		td.col-star {
			padding: 0;
		}
		th.col-drive,
		td.col-drive {
			padding-left: 4px;
			padding-right: 4px;
		}
	}
	/* Horizontal scroller with sticky Star + Vehicle whenever the available table container is narrower than the
	   full 8-column zero-wrap width (covers desktop 1024/1280 with Filters open, tablet portrait 768-1023px,
	   and phone landscape 667-932px via one consistent sticky-column pattern). */
	@container (max-width: 960px) {
		.wrap {
			max-width: 100%;
			overflow-x: auto;
			-webkit-overflow-scrolling: touch;
		}
		table {
			width: 1054px;
			min-width: 1054px;
		}
		col.col-star {
			width: 44px !important;
		}
		col.col-vehicle {
			width: 150px !important;
		}
		col.col-color {
			width: 162px !important;
		}
		col.col-drive {
			width: 56px !important;
		}
		col.col-price {
			width: 192px !important;
		}
		col.col-status {
			width: 142px !important;
		}
		col.col-dealer {
			width: 150px !important;
		}
		col.col-vin {
			width: 158px !important;
		}
		th {
			top: 0;
			height: 36px;
			padding: 0 7px;
		}
		td {
			padding: 5px 7px;
		}
		th.col-star,
		td.col-star {
			position: sticky;
			left: 0;
			padding-left: 0;
			padding-right: 0;
		}
		th.col-vehicle,
		td.col-vehicle {
			position: sticky;
			left: 44px;
			box-shadow:
				4px 0 8px -4px rgb(0 0 0 / 0.22),
				inset -1px 0 0 var(--line);
		}
		th.col-star,
		th.col-vehicle {
			z-index: 4;
			background: var(--surface-2);
		}
		td.col-star,
		td.col-vehicle {
			z-index: 2;
			background: var(--surface);
		}
		tbody tr:hover td.col-star,
		tbody tr:hover td.col-vehicle {
			background: color-mix(in oklab, var(--volt) 6%, var(--surface));
		}
	}
	@media (orientation: landscape) and (max-height: 500px),
		(min-width: 768px) and (max-width: 1023px) {
		.table-region {
			margin-top: 0.5rem;
		}
	}
</style>
