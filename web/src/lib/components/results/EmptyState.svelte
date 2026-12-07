<script lang="ts">
	import { useResults } from '#lib/state/results.svelte.ts';

	// Inventory exists, but filters (or an "Only" model or a dealer focus) hide all of it.
	const results = useResults();
</script>

<div class="mt-6 grid place-items-center rounded-[12px] border border-dashed border-line-strong px-6 py-12 text-center">
	<p class="display text-[1.375rem] font-semibold">No vehicles matched</p>
	<p class="mt-1 max-w-[42ch] text-ink-3">Update or clear your filters to see all available vehicles.</p>
	{#if results.activeFilterCount || results.quickCount || results.focusModel || results.dealerFocus}
		<button type="button" class="btn-volt mt-4 h-11 px-5" onclick={() => results.clearFilters()}>Clear filters</button>
	{/if}
</div>
