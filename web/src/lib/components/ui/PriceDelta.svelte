<script lang="ts">
	import type { UiVehicle } from '#lib/api/types.ts';
	import { delta } from '#lib/format/format.ts';
	import { priceDelta } from '#lib/state/results.svelte.ts';
	import Disclaimer from './Disclaimer.svelte';

	// Savings (green, −) / markup (coral, +) vs MSRP; MSRP-only listings get an MSRP tag (+ disclaimer).
	let { vehicle, class: klass = '' }: { vehicle: UiVehicle; class?: string } = $props();
	const d = $derived(priceDelta(vehicle));
</script>

{#if d != null && d < 0}
	<span class="badge save {klass}"><span class="sr-only">Below MSRP by </span>{delta(d)}</span>
{:else if d != null && d > 0}
	<span class="badge markup {klass}"><span class="sr-only">Above MSRP by </span>{delta(d)}</span>
{:else if d === 0}
	<span class="badge flat {klass}">At MSRP</span>
{:else}
	<span class="inline-flex items-center gap-0.5 {klass}">
		<span class="badge flat">MSRP</span>
		{#if vehicle.attribution?.disclaimer}
			<Disclaimer text={vehicle.attribution.disclaimer} source={vehicle.attribution.sourceLabel ? `Source: ${vehicle.attribution.sourceLabel}` : undefined} />
		{/if}
	</span>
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
