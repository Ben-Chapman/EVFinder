<script lang="ts">
	import { goto } from '$app/navigation';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { useResults } from '#lib/state/results.svelte.ts';
	import { MAX_RADIUS, plainName, resultsHref } from '#lib/url/codec.ts';
	import RadiusSelector from '../ui/RadiusSelector.svelte';

	// Empty inventory state: the search ran and no selected model has a new vehicle in range. Worded from the search
	// that ran: `results.query` changes only when a new search runs, never while Edit search is being filled in.
	// Each larger radius is that search again, wider (a new history entry: Back returns here). At the widest
	// radius, Edit search is the way forward.
	const results = useResults();
	const q = $derived(results.query);
	/** "A", "A or B", "A, B or C" */
	const modelList = $derived.by(() => {
		const names = q.models.map((k) => {
			const m = catalog.get(k);
			return m ? `${m.make} ${plainName(m.model)}` : k;
		});
		return names.length > 1
			? `${names.slice(0, -1).join(', ')} or ${names.at(-1)}`
			: (names[0] ?? 'EV');
	});
	const widest = $derived(q.radius >= MAX_RADIUS);
	const allDirect = $derived(
		q.models.length > 0 && q.models.every((k) => catalog.get(k)?.capabilities.directSales === true)
	);
</script>

<section
	class="card mx-auto mt-4 flex max-w-[600px] flex-col items-center rounded-[12px] bg-surface px-5 pt-8 pb-6 text-center md:mt-8 md:px-10 md:pt-10 md:pb-8"
	aria-labelledby="no-inventory-title"
>
	<h2
		id="no-inventory-title"
		class="display text-[1.5rem] leading-tight font-semibold md:text-[1.75rem]"
	>
		No Inventory Available <span aria-hidden="true">😢</span>
	</h2>
	<p class="mt-2.5 max-w-[50ch] text-[0.9375rem] leading-relaxed text-pretty text-ink-2">
		{#if allDirect}
			No new {modelList} vehicles are currently available for delivery to {q.zip}.
		{:else}
			No new {modelList} vehicles were found within {q.radius} miles of {q.zip}.{#if !widest}{' '}Try
				again with a larger search radius?{/if}
		{/if}
	</p>
	{#if allDirect || widest}
		<button
			type="button"
			class="btn-volt mt-6 h-12 w-full px-8 sm:w-auto"
			onclick={() => (results.editSearch = 'radius')}
		>
			Edit search
		</button>
	{:else}
		<RadiusSelector
			mode="action"
			value={q.radius}
			label="Search radius in miles"
			onpick={(radius) => goto(resultsHref({ models: q.models, zip: q.zip, radius, view: q.view }))}
			class="mt-5 w-full max-w-[400px]"
		/>
	{/if}
</section>

<style>
	.card {
		box-shadow: inset 0 0 0 1px var(--line);
	}
</style>
