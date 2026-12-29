<script lang="ts">
	import { Slider } from 'bits-ui';
	import type { Snippet } from 'svelte';
	import Check from '@lucide/svelte/icons/check';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert';
	import { isLocalVehicle } from '#lib/api/mappers.ts';
	import type { AvailabilityStatus, UiVehicle } from '#lib/api/types.ts';
	import { count, formatPriceRange, miles, money } from '#lib/format/format.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import {
		FAMILY_ORDER,
		FAMILY_SWATCH,
		STATUS_LABEL,
		groupKey,
		useResults,
		type FacetKey
	} from '#lib/state/results.svelte.ts';
	import { collapsedFacets, type FacetSectionId } from '#lib/state/ui.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import PaintChip from '../ui/PaintChip.svelte';
	import StatusIcon from '../ui/StatusIcon.svelte';

	// Full facet set: OR within a facet, AND across facets, live per-option counts,
	// and collapsible sections persisted in sessionStorage (`evf.facets.collapsed.v1`).
	const results = useResults();
	const panelId = $props.id();
	const counts = $derived(results.facetCounts);
	const n = (facet: FacetKey, key: string) => counts[facet].get(key) ?? 0;

	const years = $derived(
		[...new Set(results.query.models.flatMap((k) => catalog.get(k)?.years ?? []))].sort()
	);
	const DRIVES = [
		['AWD', 'AWD'],
		['RWD', 'RWD'],
		['FWD', 'FWD'],
		['4WD', '4WD'],
		['UNKNOWN', 'Not listed']
	] as const;
	const STATUSES: AvailabilityStatus[] = ['IN_STOCK', 'IN_TRANSIT', 'IN_PRODUCTION'];

	/** Distinct `${modelKey}|${value}` options per model, in model slot order. */
	function byModel(pick: (v: UiVehicle) => string | null) {
		const out: { key: string; options: { id: string; label: string; swatch: string | null }[] }[] =
			[];
		for (const key of results.query.models) {
			const seen = new Map<string, string | null>();
			for (const v of results.all) {
				if (v.modelKey !== key) continue;
				const label = pick(v);
				if (label != null && !seen.has(label)) seen.set(label, v.interiorSwatch);
			}
			if (seen.size)
				out.push({
					key,
					options: [...seen.entries()]
						.sort((a, b) => a[0].localeCompare(b[0]))
						.map(([label, swatch]) => ({ id: `${key}|${label}`, label, swatch }))
				});
		}
		return out;
	}
	const interiors = $derived(byModel((v) => v.interiorColor));
	const trims = $derived(byModel((v) => v.trim));
	const dealers = $derived.by(() => {
		const map = new Map<string, { lead: UiVehicle; distance: number | null }>();
		for (const v of results.all) {
			const k = groupKey(v, results.query.radius);
			const local = isLocalVehicle(v, results.query.radius);
			const dist = local ? v.distanceMiles : null;
			const cur = map.get(k);
			if (!cur) map.set(k, { lead: v, distance: dist });
			else if (dist != null && (cur.distance == null || dist < cur.distance)) cur.distance = dist;
		}
		return [...map.entries()]
			.sort((a, b) => (a[1].distance ?? Infinity) - (b[1].distance ?? Infinity))
			.map(([k, entry]): [string, UiVehicle] => [k, entry.lead]);
	});
	// A lone delivery bucket has nothing to choose between; a lone dealer or Studio/DC is still worth showing.
	const showDealerFacet = $derived(
		dealers.length > 1 ||
			(dealers.length === 1 && isLocalVehicle(dealers[0][1], results.query.radius))
	);
	const bounds = $derived(results.priceBounds);
	const priceSummary = $derived(
		formatPriceRange(results.filters.minPrice, results.filters.maxPrice)
	);
	let showAllDealers = $state(false);
</script>

{#snippet option(
	facet: FacetKey,
	id: string | number,
	label: string,
	extra?: Snippet,
	sub?: string
)}
	{@const c = n(facet, String(id))}
	{@const on = (results.filters[facet] as (string | number)[]).includes(id)}
	<button
		type="button"
		class="opt"
		aria-pressed={on}
		disabled={!on && c === 0}
		onclick={() => results.toggle(facet, id as never)}
		title={label}
	>
		<span class="box" aria-hidden="true">
			{#if on}<Check size={12} strokeWidth={3} />{/if}
		</span>
		{@render extra?.()}
		<span class="min-w-0 flex-1 truncate text-left">
			{label}{#if sub}<span class="block truncate text-[0.6875rem] text-ink-3">{sub}</span>{/if}
		</span>
		<span class="num shrink-0 text-[0.75rem] text-ink-3">{count(c)}</span>
	</button>
{/snippet}

{#snippet facetSection(id: FacetSectionId, title: string, badge: string | null, body: Snippet)}
	{@const collapsed = collapsedFacets.isCollapsed(id)}
	{@const bodyId = `facet-${panelId}-${id}`}
	<section>
		<h3 class="m-0">
			<button
				type="button"
				class="group flex min-h-11 w-full items-center gap-1.5 rounded-md py-1 text-left md:min-h-8"
				aria-expanded={!collapsed}
				aria-controls={bodyId}
				onclick={() => collapsedFacets.toggle(id)}
			>
				<ChevronDown
					size={15}
					strokeWidth={2.25}
					class="shrink-0 text-ink-3 transition-transform duration-150 group-hover:text-ink {collapsed
						? '-rotate-90'
						: ''}"
					aria-hidden="true"
				/>
				<span class="display text-[0.9375rem] font-semibold tracking-[0.06em] uppercase">
					{title}
				</span>
				{#if badge}<span class="label-micro num ml-auto shrink-0 text-volt-ink">{badge}</span>{/if}
			</button>
		</h3>
		<div class="rule-ticks {collapsed ? 'mb-0' : 'mb-2.5'}" aria-hidden="true"></div>
		<div id={bodyId} hidden={collapsed}>
			{#if !collapsed}
				{@render body()}
			{/if}
		</div>
	</section>
{/snippet}

<div class="@container grid grid-cols-1 gap-5 text-[0.8125rem]">
	{#if results.interiorGuard}
		<div
			class="flex gap-2.5 rounded-[8px] bg-warn-bg p-3 text-ink shadow-[inset_3px_0_0_var(--warn)]"
			role="status"
		>
			<TriangleAlert size={16} class="mt-0.5 shrink-0 text-warn" />
			<div>
				<p>
					<b>{results.interiorGuard.join(', ')}</b> listings omit interior color, so they're hidden by
					this filter.
				</p>
				<button
					type="button"
					class="mt-1.5 inline-flex h-9 items-center gap-1.5 rounded-md px-2 font-semibold text-volt-ink shadow-[inset_0_0_0_1px_var(--line-strong)] hover:bg-volt-soft"
					aria-pressed={results.filters.includeUnspecifiedInterior}
					onclick={() =>
						(results.filters.includeUnspecifiedInterior =
							!results.filters.includeUnspecifiedInterior)}
				>
					{results.filters.includeUnspecifiedInterior
						? '✓ Including unspecified'
						: 'Include unspecified'}
				</button>
			</div>
		</div>
	{/if}

	{#snippet yearsBody()}
		<div class="grid grid-cols-3 gap-1.5">
			{#each years as y (y)}
				{@const c = n('years', String(y))}
				{@const on = results.filters.years.includes(y)}
				<button
					type="button"
					class="chip-toggle justify-center"
					aria-pressed={on}
					disabled={!on && c === 0}
					onclick={() => results.toggle('years', y)}
				>
					<span class="num">{y}</span><span class="num font-normal text-ink-3">{c}</span>
				</button>
			{/each}
		</div>
	{/snippet}
	{@render facetSection(
		'years',
		'Model year',
		results.filters.years.length ? `${results.filters.years.length} on` : null,
		yearsBody
	)}

	{#if bounds && bounds.max > bounds.min}
		{#snippet priceBody()}
			<div class="flex items-baseline justify-between">
				<p class="text-ink-2">
					{#if priceSummary}<b class="num text-ink">{priceSummary}</b>{:else}Any price{/if}
				</p>
				{#if priceSummary}
					<button
						type="button"
						class="h-9 px-1 font-semibold text-volt-ink"
						onclick={() => {
							results.filters.minPrice = null;
							results.filters.maxPrice = null;
						}}
					>
						Reset
					</button>
				{/if}
			</div>
			<Slider.Root
				type="single"
				min={bounds.min}
				max={bounds.max}
				step={500}
				value={results.filters.maxPrice ?? bounds.max}
				onValueChange={(v) => (results.filters.maxPrice = v >= bounds.max ? null : v)}
				class="relative mt-2 flex h-11 w-full touch-none items-center select-none"
				aria-label="Maximum price"
			>
				<span class="relative h-1.5 w-full grow overflow-hidden rounded-full bg-line">
					<Slider.Range class="absolute h-full bg-volt-ink" />
				</span>
				<Slider.Thumb
					index={0}
					class="block size-6 rounded-full border-2 border-volt-ink bg-surface shadow-hair focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
					aria-label="Maximum price"
				/>
			</Slider.Root>
			<p class="num flex justify-between text-[0.6875rem] text-ink-3">
				<span>{money(bounds.min)}</span><span>{money(bounds.max)}</span>
			</p>
			<p class="mt-1 text-[0.6875rem] text-ink-3">Dealer price where listed, otherwise MSRP.</p>
		{/snippet}
		{@render facetSection('price', 'Price', priceSummary, priceBody)}
	{/if}

	{#snippet colorBody()}
		<div class="grid grid-cols-2 gap-1.5 @[320px]:grid-cols-3">
			{#each FAMILY_ORDER as fam (fam)}
				{@const c = n('families', fam)}
				{@const on = results.filters.families.includes(fam)}
				<button
					type="button"
					class="swatch-pill"
					aria-pressed={on}
					disabled={!on && c === 0}
					onclick={() => results.toggle('families', fam)}
				>
					<PaintChip swatch={FAMILY_SWATCH[fam]} size={18} />
					<span class="flex-1 truncate text-left">{FAMILY_SWATCH[fam].label}</span>
					<span class="num text-[0.6875rem] text-ink-3">{c}</span>
				</button>
			{/each}
		</div>
	{/snippet}
	{@render facetSection(
		'color',
		'Exterior color',
		results.filters.families.length ? `${results.filters.families.length} on` : null,
		colorBody
	)}

	{#if interiors.length}
		{#snippet interiorBody()}
			{#each interiors as g (g.key)}
				{@const m = catalog.get(g.key)}
				<p class="mt-2 mb-1 font-semibold text-ink-2">
					<span class="text-ink-3">{m?.make ?? ''}</span>
					{plainName(m?.model ?? g.key)}
				</p>
				{#each g.options as o (o.id)}
					{#snippet chip()}<PaintChip
							swatch={o.swatch ? { hex: o.swatch } : null}
							size={14}
						/>{/snippet}
					{@render option('interiors', o.id, o.label, chip)}
				{/each}
			{/each}
		{/snippet}
		{@render facetSection(
			'interior',
			'Interior color',
			results.filters.interiors.length ? `${results.filters.interiors.length} on` : null,
			interiorBody
		)}
	{/if}

	{#snippet driveBody()}
		{#each DRIVES as [id, label] (id)}
			{#if n('drivetrains', id) > 0 || results.filters.drivetrains.includes(id)}{@render option(
					'drivetrains',
					id,
					label
				)}{/if}
		{/each}
	{/snippet}
	{@render facetSection(
		'drivetrain',
		'Drivetrain',
		results.filters.drivetrains.length ? `${results.filters.drivetrains.length} on` : null,
		driveBody
	)}

	{#snippet availabilityBody()}
		{#each STATUSES as s (s)}
			{#snippet dot()}<StatusIcon status={s} size={13} />{/snippet}
			{@render option('availability', s, STATUS_LABEL[s], dot)}
		{/each}
	{/snippet}
	{@render facetSection(
		'availability',
		'Availability',
		results.filters.availability.length ? `${results.filters.availability.length} on` : null,
		availabilityBody
	)}

	{#snippet trimBody()}
		{#each trims as g (g.key)}
			{@const m = catalog.get(g.key)}
			<p class="mt-2 mb-1 font-semibold text-ink-2">
				<span class="text-ink-3">{m?.make ?? ''}</span>
				{plainName(m?.model ?? g.key)}
			</p>
			{#each g.options as o (o.id)}{@render option('trims', o.id, o.label)}{/each}
		{/each}
	{/snippet}
	{@render facetSection(
		'trim',
		'Trim',
		results.filters.trims.length ? `${results.filters.trims.length} on` : null,
		trimBody
	)}

	{#if showDealerFacet}
		{#snippet dealerBody()}
			{#each showAllDealers ? dealers : dealers.slice(0, 8) as [key, v] (key)}
				{@const local = isLocalVehicle(v, results.query.radius)}
				{@render option(
					'dealers',
					key,
					local ? v.dealer.name : `${v.make} Direct`,
					undefined,
					local ? `${v.make} · ${miles(v.distanceMiles)}` : 'Direct delivery'
				)}
			{/each}
			{#if dealers.length > 8}
				<button
					type="button"
					class="mt-1 h-10 font-semibold text-volt-ink"
					onclick={() => (showAllDealers = !showAllDealers)}
				>
					{showAllDealers ? 'Show fewer' : `Show all ${dealers.length} dealers`}
				</button>
			{/if}
		{/snippet}
		{@render facetSection(
			'dealer',
			'Dealer',
			results.filters.dealers.length ? `${results.filters.dealers.length} on` : null,
			dealerBody
		)}
	{/if}
</div>

<style>
	.opt {
		display: flex;
		align-items: center;
		gap: 8px;
		width: 100%;
		min-height: 40px;
		padding: 4px 6px;
		border-radius: 6px;
		color: var(--ink-2);
	}
	@media (pointer: coarse) {
		.opt {
			min-height: 44px;
		}
	}
	.opt:hover:not(:disabled) {
		background: var(--surface-2);
		color: var(--ink);
	}
	.opt:disabled {
		opacity: 0.4;
	}
	.opt[aria-pressed='true'] {
		color: var(--ink);
		font-weight: 600;
	}
	.box {
		display: grid;
		place-items: center;
		flex: none;
		width: 18px;
		height: 18px;
		border-radius: 4px;
		box-shadow: inset 0 0 0 1.5px var(--line-strong);
		color: var(--volt-on);
	}
	.opt[aria-pressed='true'] .box {
		background: var(--volt);
		box-shadow: none;
	}
	.swatch-pill {
		display: flex;
		align-items: center;
		gap: 6px;
		height: 44px;
		padding: 0 8px;
		border-radius: 6px;
		font-weight: 600;
		color: var(--ink-2);
		background: var(--surface);
		box-shadow: inset 0 0 0 1px var(--line);
	}
	.swatch-pill:hover:not(:disabled) {
		box-shadow: inset 0 0 0 1px var(--line-strong);
		color: var(--ink);
	}
	.swatch-pill[aria-pressed='true'] {
		color: var(--ink);
		box-shadow: inset 0 0 0 1.5px var(--volt-ink);
		background: var(--volt-soft);
	}
	.swatch-pill:disabled {
		opacity: 0.35;
	}
</style>
