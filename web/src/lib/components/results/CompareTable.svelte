<script lang="ts">
	import ArrowDown from '@lucide/svelte/icons/arrow-down';
	import ArrowUp from '@lucide/svelte/icons/arrow-up';
	import type { SortKey } from '#lib/api/types.ts';
	import { miles, money } from '#lib/format/format.ts';
	import { effectivePrice, useResults } from '#lib/state/results.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import PaintChip from '../ui/PaintChip.svelte';
	import PriceDelta from '../ui/PriceDelta.svelte';
	import Availability from './Availability.svelte';
	import EmptyState from './EmptyState.svelte';
	import StarButton from './StarButton.svelte';

	// Desktop Compare: dense, sortable (RES-005, aria-sort), sticky header, tabular numerals.
	const results = useResults();
	let limit = $state(120);
	// Cross-shopping: name the make so rows from different brands read apart without color codes.
	const multi = $derived(results.query.models.length > 1);

	// Header clicks drive the same sort as the rail's menu (results.setSort), so the two never disagree.
	const COLS: { id: string; sort: SortKey; label: string; width: string }[] = [
		{ id: 'vehicle', sort: 'vehicle', label: 'Vehicle', width: '21%' },
		{ id: 'color', sort: 'color', label: 'Exterior / Interior', width: '22%' },
		{ id: 'drive', sort: 'drive', label: 'Drive', width: '56px' },
		{ id: 'price', sort: 'price', label: 'Price', width: '19.5%' },
		{ id: 'status', sort: 'stock', label: 'Availability', width: '16.5%' },
		{ id: 'dealer', sort: 'distance', label: 'Dealer · Distance', width: '21%' }
	];
	/** Column showing the current sort; the dealer column also stands for the menu's sort by dealer name. */
	const activeId = $derived(results.sort === 'dealer' ? 'dealer' : COLS.find((c) => c.sort === results.sort)?.id);
</script>

{#if results.loading && !results.sorted.length}
	<div class="mt-3 grid grid-cols-1 gap-1" aria-hidden="true">
		{#each Array(10) as _, i (i)}<div class="h-[52px] animate-pulse rounded-[6px] bg-surface"></div>{/each}
	</div>
{:else if !results.sorted.length}
	<EmptyState />
{:else}
	<div class="wrap mt-3 rounded-[10px] border border-line bg-surface">
		<table class="w-full table-fixed border-separate border-spacing-0 text-[0.8125rem]">
			<colgroup>
				<col class="col-star" style="width: 44px" />
				{#each COLS as c (c.id)}<col class="col-{c.id}" style="width: {c.width}" />{/each}
			</colgroup>
			<caption class="sr-only">Matching vehicles, {results.sorted.length} rows. Column headers sort.</caption>
			<thead>
				<tr>
					<th scope="col" class="col-star w-11"><span class="sr-only">Compare</span></th>
					{#each COLS as c (c.id)}
						{@const on = activeId === c.id}
						<th scope="col" class="col-{c.id}" aria-sort={on ? (results.sortDir === 1 ? 'ascending' : 'descending') : 'none'}>
							<button type="button" class="th-sort inline-flex items-center gap-0.5 hover:text-ink" onclick={() => results.setSort(c.sort)}>
								<span class="th-label">{c.label}</span>
								{#if on}
									{#if results.sortDir === 1}<ArrowUp size={12} strokeWidth={2.5} class="shrink-0" />{:else}<ArrowDown size={12} strokeWidth={2.5} class="shrink-0" />{/if}
								{/if}
							</button>
						</th>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each results.sorted.slice(0, limit) as v (v.vin)}
					<tr class="group" onclick={() => (results.selected = v)}>
						<td class="col-star w-11"><StarButton vehicle={v} /></td>
						<td class="col-vehicle">
							<button type="button" class="block w-full min-w-0 text-left" onclick={(e) => { e.stopPropagation(); results.selected = v; }}>
								<span
									class="display block truncate text-[0.9688rem] leading-tight font-semibold group-hover:underline group-hover:decoration-line-strong group-hover:underline-offset-4"
									title="{v.modelYear} {v.make} {plainName(v.model)}{v.trim ? ` ${v.trim}` : ''}"
								>
									<span class="num text-ink-3">{v.modelYear}</span>{#if multi}&nbsp;<span class="text-ink-2">{v.make}</span>{/if} {plainName(v.model)}{#if v.trim}&nbsp;<span class="text-ink-2">{v.trim}</span>{/if}
								</span>
							</button>
							<div class="mt-0.5 min-w-0" onclick={(e) => e.stopPropagation()} role="presentation">
								<span class="num block truncate font-sans text-[0.8125rem] text-ink-3 select-text cursor-text" data-table-vin title={v.vin}>{v.vin}</span>
							</div>
						</td>
						<td class="col-color">
							<div class="color-grid">
								<span class="label-micro">EXT</span>
								<PaintChip swatch={v.exteriorSwatch} size={14} />
								<span class="truncate text-ink">{v.exteriorColor ?? 'N/A'}</span>
								<span class="label-micro">INT</span>
								<PaintChip swatch={v.interiorSwatch ? { hex: v.interiorSwatch } : null} size={14} />
								<span class="truncate text-ink" title={v.interiorColor ?? 'Not listed by manufacturer'}>{v.interiorColor ?? 'Not listed'}</span>
							</div>
						</td>
						<td class="col-drive font-medium text-ink-2">{v.drivetrain === 'UNKNOWN' ? '—' : v.drivetrain}</td>
						<td class="col-price text-left">
							<span class="num block text-[0.9375rem] font-bold">{money(effectivePrice(v))}</span>
							<span class="mt-0.5 flex flex-wrap items-center justify-start gap-x-1.5 gap-y-0.5">
								{#if v.pricing.advertised != null}<span class="num whitespace-nowrap text-ink-3">MSRP {money(v.msrp)}</span>{/if}
								<PriceDelta vehicle={v} />
							</span>
						</td>
						<td class="col-status text-ink-2"><Availability vehicle={v} /></td>
						<td class="col-dealer">
							<span class="block truncate font-medium">{v.dealer.name}</span>
							<span class="num block text-ink-3">{miles(v.distanceMiles)}{v.dealer.city ? ` · ${v.dealer.city}` : ''}</span>
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
	{#if results.sorted.length > limit}
		<button type="button" class="btn-ghost mt-3 h-11 w-full" onclick={() => (limit += 120)}>Show more</button>
	{/if}
{/if}

<style>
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
	.th-sort {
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
	.wrap {
		container-type: inline-size;
	}
	@container (max-width: 820px) {
		th {
			padding: 0 4px;
		}
		td {
			padding: 7px 5px;
		}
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
	/* Shared compact-table breakpoint: phone landscape (667x375, 844x390, 932x430) and tablet portrait
	   (768-1023px, e.g. 768x1024, 820x1180, 834x1194). Full multi-column table inside its own horizontal
	   scroller with pinned Star + Vehicle columns; desktop (>= 1024px) and portrait phones remain unchanged. */
	@media (orientation: landscape) and (max-height: 500px), (min-width: 768px) and (max-width: 1023px) {
		.wrap {
			margin-top: 0.5rem;
			max-width: 100%;
			overflow-x: auto;
			-webkit-overflow-scrolling: touch;
		}
		table {
			width: 980px;
			min-width: 980px;
		}
		col.col-star {
			width: 44px !important;
		}
		col.col-vehicle {
			width: 184px !important;
		}
		col.col-color {
			width: 180px !important;
		}
		col.col-drive {
			width: 64px !important;
		}
		col.col-price {
			width: 164px !important;
		}
		col.col-status {
			width: 152px !important;
		}
		col.col-dealer {
			width: 192px !important;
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
</style>
