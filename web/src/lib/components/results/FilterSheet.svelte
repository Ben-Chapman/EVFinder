<script lang="ts">
	import { count } from '#lib/format/format.ts';
	import { useResults } from '#lib/state/results.svelte.ts';
	import Sheet from '../ui/Sheet.svelte';
	import FacetPanel from './FacetPanel.svelte';

	let {
		open = $bindable(false),
		contentId = 'filters-sheet'
	}: { open?: boolean; contentId?: string } = $props();
	const results = useResults();
	const n = $derived(results.filtered.length);
</script>

<Sheet
	bind:open
	{contentId}
	title="Filters"
	kicker="{results.activeFilterCount} active"
	width="min(420px, 100vw)"
	scrollbarGutter
>
	<div class="px-4 py-4 md:px-5"><FacetPanel /></div>
	{#snippet footer()}
		<div class="flex gap-2">
			<button type="button" class="btn-ghost h-12 px-4" onclick={() => results.clearFilters()}>
				Clear all
			</button>
			<button
				type="button"
				class="btn-volt h-12 flex-1"
				onclick={() => (open = false)}
				aria-live="polite"
			>
				Show {count(n)}
				{n === 1 ? 'vehicle' : 'vehicles'}
			</button>
		</div>
	{/snippet}
</Sheet>
