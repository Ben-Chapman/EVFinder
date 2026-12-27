<script lang="ts">
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { useResults } from '#lib/state/results.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';

	// Inventory exists, but filters (or an "ONLY" model — including a 0-inventory model — or a dealer focus) hide all of it.
	const results = useResults();
	const emptyFocusModel = $derived.by(() => {
		if (!results.focusModel) return null;
		if (results.countFor(results.focusModel) > 0) return null;
		const m = catalog.get(results.focusModel);
		return m ? `${m.make} ${plainName(m.model)}` : results.focusModel;
	});
</script>

<div
	class="mt-6 grid place-items-center rounded-[12px] border border-dashed border-line-strong px-6 py-12 text-center"
	role="status"
>
	{#if emptyFocusModel}
		<p class="display text-[1.375rem] font-semibold">
			No {emptyFocusModel} vehicles within {results.query.radius} miles
		</p>
		<p class="mt-1 max-w-[44ch] text-ink-3">
			Clear filters to see all models in this search, or expand your search radius.
		</p>
	{:else}
		<p class="display text-[1.375rem] font-semibold">No vehicles matched</p>
		<p class="mt-1 max-w-[42ch] text-ink-3">
			Update or clear your filters to see all available vehicles.
		</p>
	{/if}
	{#if results.activeFilterCount || results.quickCount || results.focusModel || results.dealerFocus}
		<button type="button" class="btn-volt mt-4 h-11 px-5" onclick={() => results.clearFilters()}>
			Clear filters
		</button>
	{/if}
</div>
