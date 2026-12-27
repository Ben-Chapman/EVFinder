<script lang="ts">
	import { vehicleDisclaimer, vehicleDisclaimerSource } from '#lib/api/mappers.ts';
	import type { UiVehicle } from '#lib/api/types.ts';
	import { delta } from '#lib/format/format.ts';
	import { priceDelta, useResults, type ResultsState } from '#lib/state/results.svelte.ts';
	import Disclaimer from './Disclaimer.svelte';

	// Savings (green, −) / markup (coral, +) vs MSRP; MSRP-only listings get an MSRP tag (+ disclaimer).
	let {
		vehicle,
		class: klass = '',
		showDisclaimer = true
	}: { vehicle: UiVehicle; class?: string; showDisclaimer?: boolean } = $props();
	const results: ResultsState | undefined = useResults();
	const d = $derived(priceDelta(vehicle));
	const meta = $derived(results?.metaFor(vehicle.modelKey) ?? null);
	const disclaimer = $derived(vehicleDisclaimer(vehicle, meta));
	const disclaimerSource = $derived(vehicleDisclaimerSource(vehicle, meta));
	const badge = $derived.by(() => {
		if (d != null && d < 0) return { tone: 'save', sr: 'Below MSRP by ', label: delta(d) };
		if (d != null && d > 0) return { tone: 'markup', sr: 'Above MSRP by ', label: delta(d) };
		if (d === 0) return { tone: 'flat', sr: '', label: 'At MSRP' };
		return { tone: 'flat', sr: '', label: 'MSRP' };
	});
	const withWrapper = $derived(d == null || (showDisclaimer && Boolean(disclaimer)));
</script>

{#snippet pill(extraClass: string)}
	<span class="badge {badge.tone} {extraClass}">
		{#if badge.sr}<span class="sr-only">{badge.sr}</span>{/if}{badge.label}
	</span>
{/snippet}

{#if withWrapper}
	<span class="inline-flex items-center gap-0.5 {klass}">
		{@render pill('')}
		{#if disclaimer}
			<Disclaimer text={disclaimer} source={disclaimerSource} />
		{/if}
	</span>
{:else}
	{@render pill(klass)}
{/if}

<style>
	.badge {
		display: inline-flex;
		align-items: center;
		height: 20px;
		padding: 0 6px;
		border-radius: var(--radius-plate);
		font-size: 0.75rem;
		font-weight: 650;
		font-variant-numeric: tabular-nums;
		white-space: nowrap;
		letter-spacing: 0.01em;
	}
	.save {
		background: var(--savings-bg);
		color: var(--savings);
	}
	.markup {
		background: var(--markup-bg);
		color: var(--markup);
	}
	.flat {
		color: var(--ink-3);
		box-shadow: inset 0 0 0 1px var(--line-strong);
		font-family: var(--font-mono);
		font-size: 0.6875rem;
		letter-spacing: 0.08em;
	}
</style>
