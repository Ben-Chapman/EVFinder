<script lang="ts">
	import { BY_KEY, plainName } from '#lib/catalog.ts';
	import { count, money } from '#lib/format.ts';
	import { skipSimulatedLatency } from '#lib/inventory.ts';
	import { effectivePrice, useResults } from '#lib/results.svelte.ts';
	import Disclaimer from '../ui/Disclaimer.svelte';
	import ModelThumb from '../ui/ModelThumb.svelte';

	// Per-model summary: photo, count (or Ford's capped window), starting price; tap a card to show only that model.
	const results = useResults();

	function stats(key: string) {
		let n = 0;
		let min = Infinity;
		for (const v of results.all) {
			if (v.modelKey !== key) continue;
			n++;
			const p = effectivePrice(v);
			if (p != null && p < min) min = p;
		}
		return { n, from: Number.isFinite(min) ? min : null };
	}
</script>

<section class="border-b border-line" aria-label="Selected models">
	<div class="scrollbar-none mx-auto flex max-w-[1920px] snap-x gap-2 overflow-x-auto px-3 py-2.5 md:px-6 xl:px-8">
		{#each results.query.models as key (key)}
			{@const m = BY_KEY[key]}
			{@const load = results.loads[key]}
			{@const meta = results.metaFor(key)}
			{@const s = stats(key)}
			{@const only = results.focusModel === key}
			{@const dim = results.focusModel != null && !only}
			<div class="card relative flex h-[68px] min-w-[236px] w-max max-w-[320px] shrink-0 snap-start items-center gap-2.5 overflow-hidden rounded-[10px] bg-surface pr-2.5 pl-1.5 transition-opacity {dim ? 'opacity-55' : ''} {only ? 'only' : ''}">
				<ModelThumb model={m} class="h-[54px] w-[64px] rounded-[7px]" eager />
				<div class="min-w-0 flex-1">
					<p class="label-micro flex items-center gap-1.5 leading-none {only ? 'text-volt-ink' : ''}">
						{#if only}<span class="size-1.5 shrink-0 rounded-full bg-volt-ink" aria-hidden="true"></span>{/if}{m.make}
					</p>
					<p class="display mt-1 truncate text-[1.0625rem] leading-tight font-semibold">{plainName(m.model)}</p>
					{#if !load || load.state === 'loading'}
						<p class="mt-1.5 h-[14px] w-[118px] animate-pulse rounded bg-line" aria-hidden="true"></p>
						<span class="sr-only">Loading {m.make} {plainName(m.model)} inventory</span>
						<span class="progress" aria-hidden="true"></span>
					{:else if load.state === 'unavailable'}
						<p class="mt-0.5 text-[0.75rem] font-semibold text-warn">No snapshot in prototype</p>
					{:else if s.n === 0}
						<p class="num mt-0.5 text-[0.75rem] whitespace-nowrap text-ink-3"><b class="font-semibold">0</b> vehicles</p>
					{:else}
						<p class="num mt-0.5 flex items-center gap-1 text-[0.75rem] whitespace-nowrap text-ink-2">
							{#if meta && !meta.totalsAllowed}
								<span>Nearest <b class="font-semibold text-ink">{s.n}</b> shown</span>
								<span class="relative z-[2] -my-1 inline-flex"><Disclaimer
									label="About {plainName(m.model)} results"
									text="Ford returns only the nearest vehicles from participating Ford dealers per search, so totals and averages aren't shown. MSRP excludes destination and dealer fees; the dealer sets the actual price."
									source="Source: {meta.sourceLabel ?? m.make}"
								/></span>
							{:else}
								<span><b class="font-semibold text-ink">{count(s.n)}</b> {s.n === 1 ? 'vehicle' : 'vehicles'}</span>
							{/if}
							{#if s.from != null}<span class="text-ink-3">from {money(s.from)}</span>{/if}
						</p>
					{/if}
				</div>
				{#if load?.state === 'ready' && s.n > 0}
					<button
						type="button"
						class="absolute inset-0 rounded-[10px]"
						aria-pressed={only}
						aria-label="{only ? 'Show all models' : `Show only ${m.make} ${plainName(m.model)}`}"
						onclick={() => (results.focusModel = only ? null : key)}
					></button>
					<span class="label-micro pointer-events-none absolute top-1.5 right-2 tracking-normal normal-case {only ? 'text-volt-ink' : 'opacity-0'}" aria-hidden="true">Only</span>
				{/if}
			</div>
		{/each}
		{#if results.loading}
			<button type="button" class="label-micro shrink-0 self-center px-2 underline decoration-dotted underline-offset-4 hover:text-ink" onclick={skipSimulatedLatency}>
				Skip simulated latency
			</button>
		{/if}
	</div>
</section>

<style>
	.card {
		box-shadow: inset 0 0 0 1px var(--line);
	}
	.card:hover {
		box-shadow: inset 0 0 0 1px var(--line-strong);
	}
	.card.only {
		box-shadow:
			inset 0 0 0 1.5px var(--volt-ink),
			0 0 0 3px color-mix(in oklab, var(--volt) 14%, transparent);
	}
	.progress {
		position: absolute;
		left: 10px;
		right: 10px;
		bottom: 5px;
		height: 2px;
		border-radius: 2px;
		background: linear-gradient(90deg, transparent, var(--volt-ink), transparent) 0 0 / 40% 100% no-repeat;
		animation: sweep 0.9s linear infinite;
	}
	@keyframes sweep {
		from {
			background-position: -40% 0;
		}
		to {
			background-position: 140% 0;
		}
	}
</style>
