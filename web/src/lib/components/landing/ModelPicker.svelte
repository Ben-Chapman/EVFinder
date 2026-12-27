<script lang="ts">
	import Check from '@lucide/svelte/icons/check';
	import Search from '@lucide/svelte/icons/search';
	import X from '@lucide/svelte/icons/x';
	import type { CatalogModel } from '#lib/api/types.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { MAX_MODELS, MODELS_MAX_MESSAGE, plainName } from '#lib/url/codec.ts';
	import ModelThumb from '../ui/ModelThumb.svelte';

	// 1–5 model picker over the enabled catalog: makes A–Z, fuzzy search, Volt check per pick.
	let {
		selected = $bindable([]),
		layout = 'sheet',
		autofocus = false,
		fill = false
	}: {
		selected?: string[];
		layout?: 'sheet' | 'two-pane';
		autofocus?: boolean;
		fill?: boolean;
	} = $props();

	let query = $state('');
	const selectable = $derived(catalog.selectableModels);
	const makes = $derived([...new Set(selectable.map((m) => m.make))]);
	let activeMake = $state<string | null>(null);
	const selectedMake = $derived(
		selected.map((key) => catalog.get(key)?.make).find((make) => make && makes.includes(make)) ??
			null
	);
	const currentMake = $derived(
		activeMake && makes.includes(activeMake) ? activeMake : (selectedMake ?? makes[0] ?? null)
	);

	const results = $derived(catalog.search(query));
	const grouped = $derived.by(() => {
		const groups: { make: string; models: CatalogModel[] }[] = [];
		const list = query ? results : selectable;
		for (const make of makes) {
			const models = list.filter((m) => m.make === make);
			if (models.length) groups.push({ make, models });
		}
		return groups;
	});
	const paneModels = $derived(query ? results : selectable.filter((m) => m.make === currentMake));
	const full = $derived(selected.length >= MAX_MODELS);

	function toggle(key: string) {
		if (selected.includes(key)) {
			// Keep the make pane stable when the last pick is removed (currentMake would otherwise fall back to makes[0]).
			activeMake ??= currentMake;
			selected = selected.filter((k) => k !== key);
		} else if (!full) {
			selected = [...selected, key];
		}
	}
	const yearSpan = (m: CatalogModel) =>
		m.years.length > 1
			? `${m.years[0]}–${String(m.years.at(-1)).slice(2)}`
			: String(m.years[0] ?? '');
</script>

{#snippet row(m: CatalogModel)}
	{@const on = selected.includes(m.key)}
	<li>
		<button
			type="button"
			class="group flex min-h-[60px] w-full items-center gap-3 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-surface-2 disabled:opacity-45 disabled:hover:bg-transparent {on
				? 'bg-volt-soft/60'
				: ''}"
			aria-pressed={on}
			disabled={!on && full}
			onclick={() => toggle(m.key)}
		>
			<ModelThumb model={m} class="h-10 w-16" />
			<span class="min-w-0 flex-1">
				<!-- Desktop list reads as a quiet catalog (regular weight); the phone sheet keeps the display face. -->
				<span
					class="block truncate leading-tight text-ink {layout === 'two-pane'
						? 'text-[0.9375rem] font-normal'
						: 'display text-[1.0625rem] font-semibold'}"
				>
					<span class="text-ink-3">{m.make}</span>
					{plainName(m.model)}
				</span>
				<span class="mt-0.5 block truncate text-[0.75rem] text-ink-3">
					{m.body}{m.commercial ? ' · Commercial' : ''} · <span class="num">{yearSpan(m)}</span>
				</span>
			</span>
			<span
				class="grid size-6 shrink-0 place-items-center rounded-[6px] transition-colors {on
					? 'bg-volt text-volt-on'
					: 'text-transparent shadow-[inset_0_0_0_1.5px_var(--line-strong)] group-hover:text-ink-3'}"
				aria-hidden="true"
			>
				<Check size={14} strokeWidth={2.75} />
			</span>
		</button>
	</li>
{/snippet}

<div
	class="flex min-h-0 flex-col {layout === 'two-pane'
		? fill
			? 'flex-1'
			: 'h-[min(520px,70dvh)] shrink'
		: ''}"
>
	<div
		class="shrink-0 border-b border-line bg-surface px-4 pt-3 pb-3 md:px-5 {layout === 'sheet'
			? 'sticky top-0 z-[2]'
			: ''}"
	>
		<div
			class="mb-2.5 flex min-h-9 flex-wrap items-center gap-1.5"
			role="group"
			aria-label="Selected vehicles"
		>
			{#each selected as key (key)}
				{@const m = catalog.get(key)}
				{#if m}
					<span
						class="inline-flex h-9 items-center gap-1 rounded-[6px] border border-volt-ink/45 bg-volt-soft pr-1 pl-2.5 text-[0.875rem] font-medium whitespace-nowrap text-ink"
					>
						<span><span class="text-ink-2">{m.make}</span> {plainName(m.model)}</span>
						<button
							type="button"
							class="hit relative grid size-6 place-items-center rounded text-ink-2 hover:text-ink"
							aria-label="Remove {m.make} {plainName(m.model)}"
							onclick={() => toggle(key)}
						>
							<X size={14} strokeWidth={2.25} />
						</button>
					</span>
				{/if}
			{/each}
			{#if selected.length === 0}<span class="text-[0.8125rem] text-ink-3">
					Select at least 1 vehicle
				</span>{/if}
			<span class="label-micro ml-auto num">{selected.length}/{MAX_MODELS}</span>
		</div>
		<label class="relative block">
			<span class="sr-only">Search the EV catalog</span>
			<Search
				size={17}
				class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-ink-3"
			/>
			<!-- 16px on phones: iOS Safari zooms the whole page when a smaller input takes focus. -->
			<!-- svelte-ignore a11y_autofocus -->
			<input
				type="search"
				bind:value={query}
				{autofocus}
				placeholder="Search {selectable.length} EVs by make or model…"
				class="picker-search h-11 w-full rounded-md border border-line-strong bg-surface pr-3 pl-10 text-base placeholder:text-ink-3 focus:border-volt-ink focus:outline-none md:text-[0.9375rem]"
				autocomplete="off"
				enterkeyhint="search"
			/>
		</label>
		{#if full}<p class="mt-2 text-[0.75rem] text-ink-3">{MODELS_MAX_MESSAGE}</p>{/if}
	</div>

	{#if layout === 'two-pane'}
		<div class="grid min-h-0 flex-1 grid-cols-[180px_1fr]">
			<ul
				class="min-h-0 overflow-y-auto border-r border-line py-2 [scrollbar-gutter:stable]"
				aria-label="Makes"
			>
				{#each makes as make (make)}
					{@const n = selectable.filter((m) => m.make === make).length}
					{@const picked = selected.filter((k) => catalog.get(k)?.make === make).length}
					<li>
						<button
							type="button"
							class="flex h-10 w-full items-center justify-between px-4 text-left text-[0.875rem] hover:bg-surface-2 {currentMake ===
								make && !query
								? 'bg-surface-2 font-medium text-ink shadow-[inset_2px_0_0_var(--volt-ink)]'
								: 'text-ink-2'}"
							onclick={() => {
								activeMake = make;
								query = '';
							}}
						>
							<span>{make}</span>
							<span
								class="num text-[0.75rem] {picked ? 'font-semibold text-volt-ink' : 'text-ink-3'}"
							>
								{picked ? `${picked}✓` : n}
							</span>
						</button>
					</li>
				{/each}
			</ul>
			<div class="min-h-0 overflow-y-auto px-3 py-2 [scrollbar-gutter:stable]">
				{#if query}<p class="label-micro px-2 pt-1 pb-2">{results.length} matches</p>{/if}
				<ul class="grid grid-cols-1 gap-0.5">
					{#each paneModels as m (m.key)}{@render row(m)}{/each}
				</ul>
				{#if !paneModels.length}<p class="px-2 py-6 text-ink-3">No EVs match “{query}”.</p>{/if}
			</div>
		</div>
	{:else}
		<div class="px-2 pb-4">
			{#each grouped as g (g.make)}
				<section>
					<h3 class="label-micro px-2 pt-4 pb-1.5">{g.make}</h3>
					<ul class="grid grid-cols-1 gap-0.5">
						{#each g.models as m (m.key)}{@render row(m)}{/each}
					</ul>
				</section>
			{/each}
			{#if !grouped.length}<p class="px-3 py-8 text-ink-3">No EVs match “{query}”.</p>{/if}
		</div>
	{/if}
</div>

<style>
	/* Keep 16px in phone landscape (844x390 / 932x430 match md:) so iOS never focus-zooms. */
	@media (orientation: landscape) and (max-height: 500px) {
		.picker-search {
			font-size: 1rem;
		}
	}
</style>
