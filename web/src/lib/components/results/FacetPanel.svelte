<script lang="ts">
	import { Slider } from 'bits-ui';
	import type { Snippet } from 'svelte';
	import Check from '@lucide/svelte/icons/check';
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert';
	import type { AvailabilityStatus, UiVehicle } from '#lib/api/types.ts';
	import { count, miles, money } from '#lib/format/format.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { FAMILY_ORDER, FAMILY_SWATCH, STATUS_LABEL, dealerKey, useResults, type FacetKey } from '#lib/state/results.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import PaintChip from '../ui/PaintChip.svelte';
	import StatusIcon from '../ui/StatusIcon.svelte';

	// Full facet set (FLT-001..005): OR within a facet, AND across facets, live per-option counts.
	const results = useResults();
	const counts = $derived(results.facetCounts);
	const n = (facet: FacetKey, key: string) => counts[facet].get(key) ?? 0;

	const years = $derived([...new Set(results.query.models.flatMap((k) => catalog.get(k)?.years ?? []))].sort());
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
		const out: { key: string; options: { id: string; label: string; swatch: string | null }[] }[] = [];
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
					options: [...seen.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([label, swatch]) => ({ id: `${key}|${label}`, label, swatch }))
				});
		}
		return out;
	}
	const interiors = $derived(byModel((v) => v.interiorColor));
	const trims = $derived(byModel((v) => v.trim));
	const dealers = $derived.by(() => {
		const map = new Map<string, UiVehicle>();
		for (const v of results.all) if (!map.has(dealerKey(v))) map.set(dealerKey(v), v);
		return [...map.entries()].sort((a, b) => (a[1].distanceMiles ?? 0) - (b[1].distanceMiles ?? 0));
	});
	const bounds = $derived(results.priceBounds);
	let showAllDealers = $state(false);
</script>

{#snippet option(facet: FacetKey, id: string | number, label: string, extra?: Snippet, sub?: string)}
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
		<span class="box" aria-hidden="true">{#if on}<Check size={12} strokeWidth={3} />{/if}</span>
		{@render extra?.()}
		<span class="min-w-0 flex-1 truncate text-left">{label}{#if sub}<span class="block truncate text-[0.6875rem] text-ink-3">{sub}</span>{/if}</span>
		<span class="num shrink-0 text-[0.75rem] text-ink-3">{count(c)}</span>
	</button>
{/snippet}

{#snippet group(title: string, active: number)}
	<div class="mb-2 flex items-baseline justify-between">
		<h3 class="display text-[0.9375rem] font-semibold tracking-[0.06em] uppercase">{title}</h3>
		{#if active}<span class="label-micro text-volt-ink">{active} on</span>{/if}
	</div>
	<div class="rule-ticks mb-2.5" aria-hidden="true"></div>
{/snippet}

<div class="@container grid grid-cols-1 gap-6 text-[0.8125rem]">
	{#if results.interiorGuard}
		<div class="flex gap-2.5 rounded-[8px] bg-warn-bg p-3 text-ink shadow-[inset_3px_0_0_var(--warn)]" role="status">
			<TriangleAlert size={16} class="mt-0.5 shrink-0 text-warn" />
			<div>
				<p><b>{results.interiorGuard.join(', ')}</b> listings omit interior color, so they're hidden by this filter.</p>
				<button
					type="button"
					class="mt-1.5 inline-flex h-9 items-center gap-1.5 rounded-md px-2 font-semibold text-volt-ink shadow-[inset_0_0_0_1px_var(--line-strong)] hover:bg-volt-soft"
					aria-pressed={results.filters.includeUnspecifiedInterior}
					onclick={() => (results.filters.includeUnspecifiedInterior = !results.filters.includeUnspecifiedInterior)}
				>
					{results.filters.includeUnspecifiedInterior ? '✓ Including unspecified' : 'Include unspecified'}
				</button>
			</div>
		</div>
	{/if}

	<section>
		{@render group('Model year', results.filters.years.length)}
		<div class="grid grid-cols-3 gap-1.5">
			{#each years as y (y)}
				{@const c = n('years', String(y))}
				{@const on = results.filters.years.includes(y)}
				<button type="button" class="chip-toggle justify-center" aria-pressed={on} disabled={!on && c === 0} onclick={() => results.toggle('years', y)}>
					<span class="num">{y}</span><span class="num font-normal text-ink-3">{c}</span>
				</button>
			{/each}
		</div>
	</section>

	{#if bounds && bounds.max > bounds.min}
		<section>
			{@render group('Price', results.filters.maxPrice != null ? 1 : 0)}
			<div class="flex items-baseline justify-between">
				<p class="text-ink-2">
					{#if results.filters.maxPrice != null}Up to <b class="num text-ink">{money(results.filters.maxPrice)}</b>{:else}Any price{/if}
				</p>
				{#if results.filters.maxPrice != null}
					<button type="button" class="h-9 px-1 font-semibold text-volt-ink" onclick={() => (results.filters.maxPrice = null)}>Reset</button>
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
			<p class="num flex justify-between text-[0.6875rem] text-ink-3"><span>{money(bounds.min)}</span><span>{money(bounds.max)}</span></p>
			<p class="mt-1 text-[0.6875rem] text-ink-3">Dealer price where listed, otherwise MSRP.</p>
		</section>
	{/if}

	<section>
		{@render group('Exterior color', results.filters.families.length)}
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
	</section>

	{#if interiors.length}
		<section>
			{@render group('Interior color', results.filters.interiors.length)}
			{#each interiors as g (g.key)}
				{@const m = catalog.get(g.key)}
				<p class="mt-2 mb-1 font-semibold text-ink-2"><span class="text-ink-3">{m?.make ?? ''}</span> {plainName(m?.model ?? g.key)}</p>
				{#each g.options as o (o.id)}
					{#snippet chip()}<PaintChip swatch={o.swatch ? { hex: o.swatch } : null} size={14} />{/snippet}
					{@render option('interiors', o.id, o.label, chip)}
				{/each}
			{/each}
		</section>
	{/if}

	<section>
		{@render group('Drivetrain', results.filters.drivetrains.length)}
		{#each DRIVES as [id, label] (id)}
			{#if n('drivetrains', id) > 0 || results.filters.drivetrains.includes(id)}{@render option('drivetrains', id, label)}{/if}
		{/each}
	</section>

	<section>
		{@render group('Availability', results.filters.availability.length)}
		{#each STATUSES as s (s)}
			{#snippet dot()}<StatusIcon status={s} size={13} />{/snippet}
			{@render option('availability', s, STATUS_LABEL[s], dot)}
		{/each}
	</section>

	<section>
		{@render group('Trim', results.filters.trims.length)}
		{#each trims as g (g.key)}
			{@const m = catalog.get(g.key)}
			<p class="mt-2 mb-1 font-semibold text-ink-2"><span class="text-ink-3">{m?.make ?? ''}</span> {plainName(m?.model ?? g.key)}</p>
			{#each g.options as o (o.id)}{@render option('trims', o.id, o.label)}{/each}
		{/each}
	</section>

	<section>
		{@render group('Dealer', results.filters.dealers.length)}
		{#each showAllDealers ? dealers : dealers.slice(0, 8) as [key, v] (key)}
			{@render option('dealers', key, v.dealer.name, undefined, `${v.make} · ${miles(v.distanceMiles)}`)}
		{/each}
		{#if dealers.length > 8}
			<button type="button" class="mt-1 h-10 font-semibold text-volt-ink" onclick={() => (showAllDealers = !showAllDealers)}>
				{showAllDealers ? 'Show fewer' : `Show all ${dealers.length} dealers`}
			</button>
		{/if}
	</section>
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
