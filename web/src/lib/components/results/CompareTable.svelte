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
	const COLS: { id: string; sort: SortKey | null; label: string; class?: string; width: string }[] = [
		{ id: 'vehicle', sort: 'vehicle', label: 'Vehicle', width: '21%' },
		{ id: 'color', sort: 'color', label: 'Exterior / Interior', width: '19%' },
		{ id: 'drive', sort: 'drive', label: 'Drive', width: '64px' },
		{ id: 'price', sort: 'price', label: 'Price', class: 'text-right', width: '156px' },
		{ id: 'status', sort: 'stock', label: 'Availability', width: '16%' },
		{ id: 'dealer', sort: 'distance', label: 'Dealer · Distance', width: '20%' },
		{ id: 'vin', sort: null, label: 'VIN', class: 'col-vin', width: '168px' }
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
				<col style="width: 48px" />
				{#each COLS as c (c.id)}<col class={c.id === 'vin' ? 'col-vin' : ''} style="width: {c.width}" />{/each}
			</colgroup>
			<caption class="sr-only">Matching vehicles, {results.sorted.length} rows. Column headers sort.</caption>
			<thead>
				<tr>
					<th scope="col" class="w-11"><span class="sr-only">Compare</span></th>
					{#each COLS as c (c.id)}
						{@const on = activeId === c.id}
						<th scope="col" class={c.class} aria-sort={c.sort ? (on ? (results.sortDir === 1 ? 'ascending' : 'descending') : 'none') : undefined}>
							{#if c.sort}
								{@const key = c.sort}
								<button type="button" class="inline-flex h-9 items-center gap-1 hover:text-ink {c.class === 'text-right' ? 'flex-row-reverse' : ''}" onclick={() => results.setSort(key)}>
									{c.label}
									{#if on}
										{#if results.sortDir === 1}<ArrowUp size={12} strokeWidth={2.5} />{:else}<ArrowDown size={12} strokeWidth={2.5} />{/if}
									{/if}
								</button>
							{:else}
								{c.label}
							{/if}
						</th>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each results.sorted.slice(0, limit) as v (v.vin)}
					<tr class="group" onclick={() => (results.selected = v)}>
						<td class="w-11 pl-1"><StarButton vehicle={v} /></td>
						<td>
							<button type="button" class="block w-full min-w-0 text-left" onclick={(e) => { e.stopPropagation(); results.selected = v; }}>
								<span class="display block truncate text-[0.9688rem] leading-tight font-semibold group-hover:underline group-hover:decoration-line-strong group-hover:underline-offset-4">
									<span class="num text-ink-3">{v.modelYear}</span>{#if multi}&nbsp;<span class="text-ink-2">{v.make}</span>{/if} {plainName(v.model)}
								</span>
								<span class="block truncate text-ink-2">{v.trim ?? 'N/A'}</span>
							</button>
						</td>
						<td>
							<span class="flex items-center gap-1.5"><PaintChip swatch={v.exteriorSwatch} size={14} /><span class="truncate">{v.exteriorColor ?? 'N/A'}</span></span>
							<span class="mt-0.5 flex items-center gap-1.5 text-ink-3">
								<PaintChip swatch={v.interiorSwatch ? { hex: v.interiorSwatch } : null} size={10} />
								<span class="truncate" title={v.interiorColor ?? 'Not listed by manufacturer'}>{v.interiorColor ?? 'Not listed'}</span>
							</span>
						</td>
						<td class="font-mono text-[0.75rem] font-semibold tracking-[0.06em] text-ink-2">{v.drivetrain === 'UNKNOWN' ? '—' : v.drivetrain}</td>
						<td class="text-right">
							<span class="num block text-[0.9375rem] font-bold">{money(effectivePrice(v))}</span>
							<span class="mt-0.5 flex items-center justify-end gap-1.5" onclick={(e) => e.stopPropagation()} role="presentation">
								{#if v.pricing.advertised != null}<span class="num text-[0.75rem] whitespace-nowrap text-ink-3">MSRP {money(v.msrp)}</span>{/if}
								<PriceDelta vehicle={v} />
							</span>
						</td>
						<td class="text-ink-2"><Availability vehicle={v} /></td>
						<td>
							<span class="block truncate font-medium">{v.dealer.name}</span>
							<span class="num block text-ink-3">{miles(v.distanceMiles)}{v.dealer.city ? ` · ${v.dealer.city}` : ''}</span>
						</td>
						<td class="col-vin font-mono text-[0.8125rem] tracking-[0.02em] text-ink-2">{v.vin}</td>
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
		font-family: var(--font-mono);
		font-size: 0.6875rem;
		font-weight: 700;
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--ink-3);
		white-space: nowrap;
		overflow: hidden;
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
	@container (max-width: 1180px) {
		.col-vin {
			display: none;
		}
	}
	@container (max-width: 820px) {
		th {
			padding: 0 5px;
			font-size: 0.625rem;
			letter-spacing: 0.04em;
		}
	}
	td {
		padding: 7px 8px;
		overflow: hidden;
		border-bottom: 1px solid var(--line);
		vertical-align: middle;
		cursor: pointer;
	}
	tbody tr:last-child td {
		border-bottom: 0;
	}
	tbody tr:hover td {
		background: color-mix(in oklab, var(--volt) 6%, var(--surface));
	}
</style>
