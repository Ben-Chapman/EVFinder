<script lang="ts">
	import Info from '@lucide/svelte/icons/info';
	import RotateCw from '@lucide/svelte/icons/rotate-cw';
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { useResults } from '#lib/state/results.svelte.ts';
	import { MODELS_MAX_MESSAGE, plainName } from '#lib/url/codec.ts';

	// API-driven notices: truncated model list, pruned legacy year, upstream warnings (partial/capped),
	// inventory scope labels, mixed-search disabled models, and per-make partial failures
	// (URL-001, URL-003, RES-009, CAT-005, SRCH-006, UPS-010).
	const results = useResults();

	function labelFor(key: string): string {
		const entry = catalog.get(key);
		return entry ? `${entry.make} ${plainName(entry.model)}` : key;
	}

	const warnings = $derived.by(() => {
		const out: {
			id: string;
			code: string;
			tone: 'warn' | 'info';
			modelLabel: string;
			message: string;
		}[] = [];
		for (const key of results.query.models) {
			const meta = results.metaFor(key);
			if (!meta?.warnings.length) continue;
			const modelLabel = labelFor(key);
			for (const w of meta.warnings) {
				out.push({
					id: `${key}:${w.code}`,
					code: w.code,
					tone: w.code === 'PARTIAL_RESULTS' ? 'warn' : 'info',
					modelLabel,
					message: w.message
				});
			}
		}
		return out;
	});

	const scopeNotices = $derived.by(() => {
		const out: { key: string; modelLabel: string; scopeLabel: string }[] = [];
		for (const key of results.query.models) {
			const scope = results.metaFor(key)?.scopeLabel?.trim();
			if (!scope) continue;
			out.push({ key, modelLabel: labelFor(key), scopeLabel: scope });
		}
		return out;
	});

	const partialDisabled = $derived.by(() => {
		if (results.allDisabled) return [];
		return results.query.models
			.map((key) => ({ key, load: results.loads[key], model: catalog.get(key) }))
			.filter((x) => x.load?.state === 'disabled');
	});

	const partialErrors = $derived(
		results.partialFailedModels.map((item) => ({
			key: item.key,
			modelLabel: labelFor(item.key),
			error: item.error
		}))
	);

	const hasAny = $derived(
		Boolean(results.query.truncated) ||
			results.prunedYearNotice != null ||
			warnings.length > 0 ||
			scopeNotices.length > 0 ||
			partialDisabled.length > 0 ||
			partialErrors.length > 0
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
		{#each partialErrors as item (item.key)}
			<div class="notice warn items-center" role="alert" data-notice="partial-error" data-model-key={item.key}>
				<TriangleAlert size={17} class="shrink-0" />
				<p class="flex-1">
					<b>{item.modelLabel}:</b>
					{item.error.message || 'Inventory could not be loaded.'}
				</p>
				<button
					type="button"
					class="btn-ghost min-h-11 shrink-0 px-3 text-[0.8125rem]"
					aria-label="Retry loading {item.modelLabel}"
					onclick={() => void results.retry(item.key)}
				>
					<RotateCw size={14} strokeWidth={2.25} />Retry
				</button>
			</div>
		{/each}
		{#each warnings as w (w.id)}
			<div class="notice {w.tone}" role="status" data-warning-code={w.code}>
				{#if w.tone === 'warn'}
					<TriangleAlert size={17} class="mt-0.5 shrink-0" />
				{:else}
					<Info size={17} class="mt-0.5 shrink-0" />
				{/if}
				<p class="flex-1"><b>{w.modelLabel}:</b> {w.message}</p>
			</div>
		{/each}
		{#each scopeNotices as item (item.key)}
			<div class="notice info" role="status" data-notice="scope-label" data-model-key={item.key}>
				<Info size={17} class="mt-0.5 shrink-0" />
				<p class="flex-1"><b>{item.modelLabel}:</b> {item.scopeLabel}.</p>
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
