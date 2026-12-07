<script lang="ts">
	import { goto } from '$app/navigation';
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert';
	import Info from '@lucide/svelte/icons/info';
	import { BY_KEY, FIXTURE_KEYS, MAX_MODELS, plainName } from '#lib/catalog.ts';
	import { SNAPSHOTS, SNAPSHOT_RADIUS, SNAPSHOT_ZIP } from '#lib/inventory.ts';
	import { useResults } from '#lib/results.svelte.ts';
	import { resultsHref } from '#lib/search-url.ts';

	// Prototype coverage notices with one-tap fixes (unbundled models, other ZIPs, radius scope).
	const results = useResults();
	const q = $derived(results.query);
	const missing = $derived(q.models.filter((k) => !BY_KEY[k]?.fixture));

	function swapInBundled() {
		const keep = q.models.filter((k) => BY_KEY[k]?.fixture);
		const fill = FIXTURE_KEYS.filter((k) => !keep.includes(k)).slice(0, Math.max(1, missing.length));
		const models = [...keep, ...fill].slice(0, MAX_MODELS);
		goto(resultsHref({ models, zip: SNAPSHOT_ZIP, radius: SNAPSHOT_RADIUS, view: q.view }));
	}
</script>

{#if results.coverage === 'none' || missing.length || results.coverage === 'superset'}
	<div class="mx-auto grid max-w-[1920px] grid-cols-1 gap-2 px-3 pt-3 md:px-6 xl:px-8">
		{#if results.coverage === 'none'}
			<div class="notice warn" role="status">
				<TriangleAlert size={17} class="mt-0.5 shrink-0" />
				<p class="flex-1">
					<b>No snapshot for ZIP {q.zip}.</b> This prototype ships a static inventory snapshot for ZIP 90210 within 25 miles.
				</p>
				<button type="button" class="btn-ghost h-11 shrink-0 px-3 text-[0.8125rem]" onclick={() => goto(resultsHref({ ...q, zip: SNAPSHOT_ZIP, radius: SNAPSHOT_RADIUS }))}>
					Use 90210 · 25 mi
				</button>
			</div>
		{/if}
		{#if missing.length}
			<div class="notice info" role="status">
				<Info size={17} class="mt-0.5 shrink-0" />
				<p class="flex-1">
					<b>{missing.map((k) => plainName(BY_KEY[k].model)).join(', ')}</b>
					{missing.length === 1 ? 'is' : 'are'} in the catalog but not in this prototype's snapshot. Bundled: {FIXTURE_KEYS.map((k) => plainName(BY_KEY[k].model)).join(', ')}.
				</p>
				<button type="button" class="btn-ghost h-11 shrink-0 px-3 text-[0.8125rem]" onclick={swapInBundled}>Swap in bundled EVs</button>
			</div>
		{/if}
		{#if results.coverage === 'superset'}
			<div class="notice info" role="status">
				<Info size={17} class="mt-0.5 shrink-0" />
				<p class="flex-1">The snapshot covers {SNAPSHOTS.get(q.zip)} miles of {q.zip}. Widening to {q.radius} miles adds no vehicles in this prototype.</p>
			</div>
		{/if}
	</div>
{/if}

<style>
	.notice {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-start;
		gap: 8px 10px;
		padding: 10px 12px;
		border-radius: 8px;
		font-size: 0.8125rem;
		line-height: 1.4;
	}
	.notice p {
		min-width: 200px;
	}
	.warn {
		background: var(--warn-bg);
		color: var(--ink);
		box-shadow: inset 3px 0 0 var(--warn);
	}
	.warn :global(svg) {
		color: var(--warn);
	}
	.info {
		background: var(--info-bg);
		color: var(--ink);
		box-shadow: inset 3px 0 0 var(--info);
	}
	.info :global(svg) {
		color: var(--info);
	}
</style>
