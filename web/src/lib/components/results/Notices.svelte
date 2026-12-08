<script lang="ts">
	import Info from '@lucide/svelte/icons/info';
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { useResults } from '#lib/state/results.svelte.ts';
	import { MODELS_MAX_MESSAGE, plainName } from '#lib/url/codec.ts';

	// API-driven notices: truncated model list, pruned legacy year, upstream warnings (partial/capped),
	// and mixed-search disabled models (URL-001, URL-003, RES-009, CAT-005).
	const results = useResults();

	const warnings = $derived.by(() => {
		const out: { id: string; tone: 'warn' | 'info'; modelLabel: string; message: string }[] = [];
		for (const key of results.query.models) {
			const meta = results.metaFor(key);
			if (!meta?.warnings.length) continue;
			const entry = catalog.get(key);
			const modelLabel = entry ? `${entry.make} ${plainName(entry.model)}` : key;
			for (const w of meta.warnings) {
				out.push({
					id: `${key}:${w.code}`,
					tone: w.code === 'PARTIAL_RESULTS' ? 'warn' : 'info',
					modelLabel,
					message: w.message
				});
			}
		}
		return out;
	});

	const partialDisabled = $derived.by(() => {
		if (results.allDisabled) return [];
		return results.query.models
			.map((key) => ({ key, load: results.loads[key], model: catalog.get(key) }))
			.filter((x) => x.load?.state === 'disabled');
	});

	const hasAny = $derived(
		Boolean(results.query.truncated) ||
			results.prunedYearNotice != null ||
			warnings.length > 0 ||
			partialDisabled.length > 0
	);
</script>

{#if hasAny}
	<div class="mx-auto grid max-w-[1920px] grid-cols-1 gap-2 px-3 pt-3 md:px-6 lg:px-3 xl:px-4">
		{#if results.query.truncated}
			<div class="notice info" role="status">
				<Info size={17} class="mt-0.5 shrink-0" />
				<p class="flex-1">{MODELS_MAX_MESSAGE} Showing the first 5.</p>
			</div>
		{/if}
		{#if results.prunedYearNotice != null}
			<div class="notice info" role="status">
				<Info size={17} class="mt-0.5 shrink-0" />
				<p class="flex-1">No {results.prunedYearNotice} listings were found; showing all model years.</p>
			</div>
		{/if}
		{#each warnings as w (w.id)}
			<div class="notice {w.tone}" role="status">
				{#if w.tone === 'warn'}
					<TriangleAlert size={17} class="mt-0.5 shrink-0" />
				{:else}
					<Info size={17} class="mt-0.5 shrink-0" />
				{/if}
				<p class="flex-1"><b>{w.modelLabel}:</b> {w.message}</p>
			</div>
		{/each}
		{#each partialDisabled as item (item.key)}
			{@const notice = item.load?.state === 'disabled' ? item.load.notice : null}
			<div class="notice info" role="status">
				<Info size={17} class="mt-0.5 shrink-0" />
				<p class="flex-1">
					<b>{item.model ? `${item.model.make} ${plainName(item.model.model)}` : item.key}:</b>
					{notice?.body ?? 'Inventory is temporarily unavailable.'}
				</p>
			</div>
		{/each}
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
