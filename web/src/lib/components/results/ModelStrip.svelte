<script lang="ts">
	import RotateCw from '@lucide/svelte/icons/rotate-cw';
	import { count, money } from '#lib/format/format.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { effectivePrice, useResults } from '#lib/state/results.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import Disclaimer from '../ui/Disclaimer.svelte';
	import ModelThumb from '../ui/ModelThumb.svelte';

	// Per-model summary: fixed height (0 CLS), photo, count (or window/page cap), starting price,
	// disabled/error chip states with per-model Retry; tap a card to isolate that model.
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

	function capLabel(
		key: string,
		n: number
	): { prefix: string; note: string; scope?: string } | null {
		const meta = results.metaFor(key);
		if (!meta) return null;
		const scope = meta.scopeLabel?.trim() || undefined;
		const pageCap = meta.warnings.find((w) => w.code === 'PAGE_CAP');
		if (pageCap) {
			const ordered =
				(pageCap.params as { distanceOrdered?: boolean } | null)?.distanceOrdered !== false;
			return {
				prefix: ordered ? 'Nearest' : 'First',
				note: pageCap.message,
				scope
			};
		}
		const windowCap = meta.warnings.find((w) => w.code === 'UPSTREAM_WINDOW_CAP');
		if (windowCap || !meta.totalsAllowed) {
			const ordered =
				(windowCap?.params as { distanceOrdered?: boolean } | null)?.distanceOrdered !== false;
			return {
				prefix: ordered ? 'Nearest' : 'First',
				note:
					windowCap?.message ??
					(ordered
						? `Showing the nearest ${n} vehicles returned by the manufacturer.`
						: `Showing the first ${n} vehicles returned by the manufacturer.`),
				scope
			};
		}
		return null;
	}
</script>

<section class="border-b border-line" aria-label="Selected models">
	{#if results.loading}
		<p class="sr-only" role="status" aria-live="polite">Fetching Vehicle Inventory...</p>
	{/if}
	<div
		class="strip-scroll scrollbar-none mx-auto flex max-w-[1920px] snap-x gap-2 overflow-x-auto px-3 py-2.5 md:px-6 lg:px-3 xl:px-4"
	>
		{#each results.query.models as key (key)}
			{@const m = catalog.get(key)}
			{@const load = results.loads[key]}
			{@const s = stats(key)}
			{@const cap = capLabel(key, s.n)}
			{@const only = results.focusModel === key}
			{@const dim = results.focusModel != null && !only}
			{#if m}
				<div
					class="card relative flex h-[68px] min-w-[236px] w-max max-w-[320px] shrink-0 snap-start items-center gap-2.5 overflow-hidden rounded-[10px] bg-surface pr-2.5 pl-1.5 transition-opacity {dim
						? 'opacity-55'
						: ''} {only ? 'only' : ''}"
				>
					<div class="strip-thumb shrink-0">
						<ModelThumb model={m} class="h-[54px] w-[64px] rounded-[7px]" eager />
					</div>
					<div class="strip-body min-w-0 flex-1">
						<p
							class="strip-make label-micro flex items-center gap-1.5 leading-none {only
								? 'text-volt-ink'
								: ''}"
						>
							{#if only}<span class="size-1.5 shrink-0 rounded-full bg-volt-ink" aria-hidden="true"
								></span>{/if}{m.make}
						</p>
						<p
							class="strip-model display mt-1 truncate text-[1.0625rem] leading-tight font-semibold"
						>
							{plainName(m.model)}
						</p>
						{#if !load || load.state === 'loading'}
							<p
								class="strip-status mt-1.5 h-[14px] w-[118px] animate-pulse rounded bg-line"
								aria-hidden="true"
							></p>
							<span class="sr-only">Loading {m.make} {plainName(m.model)} inventory</span>
							<span class="progress" aria-hidden="true"></span>
						{:else if load.state === 'disabled'}
							<p
								class="strip-status mt-0.5 truncate text-[0.75rem] font-semibold text-info"
								title={load.notice?.body}
							>
								{load.notice?.title ?? 'Temporarily unavailable'}
							</p>
						{:else if load.state === 'error'}
							<div class="strip-status mt-0.5 flex items-center gap-2 text-[0.75rem]">
								<span class="truncate font-semibold text-markup">Couldn't load</span>
								<button
									type="button"
									class="relative z-[2] inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-semibold text-volt-ink shadow-[inset_0_0_0_1px_var(--line-strong)] hover:bg-volt-soft"
									aria-label="Retry {m.make} {plainName(m.model)}"
									onclick={() => void results.retry(key)}
								>
									<RotateCw size={11} strokeWidth={2.5} />Retry
								</button>
							</div>
						{:else if s.n === 0}
							<p class="strip-status num mt-0.5 text-[0.75rem] whitespace-nowrap text-ink-3">
								<b class="font-semibold">0</b> vehicles
							</p>
						{:else}
							<p
								class="strip-status num mt-0.5 flex items-center gap-1 text-[0.75rem] whitespace-nowrap text-ink-2"
							>
								{#if cap}
									<span>{cap.prefix} <b class="font-semibold text-ink">{count(s.n)}</b> shown</span>
									<span class="relative z-[2] -my-1 inline-flex">
										<Disclaimer
											label="About {plainName(m.model)} results"
											text={cap.note}
											source={cap.scope ? `Source: ${m.make} · ${cap.scope}` : `Source: ${m.make}`}
										/>
									</span>
								{:else}
									<span>
										<b class="font-semibold text-ink">{count(s.n)}</b>
										{s.n === 1 ? 'vehicle' : 'vehicles'}
									</span>
								{/if}
								{#if s.from != null}<span class="text-ink-3">from {money(s.from)}</span>{/if}
							</p>
						{/if}
					</div>
					{#if load?.state === 'ready'}
						<button
							type="button"
							class="absolute inset-0 rounded-[10px]"
							aria-pressed={only}
							aria-label={only ? 'Show all models' : `Show only ${m.make} ${plainName(m.model)}`}
							onclick={() => (results.focusModel = only ? null : key)}
						></button>
						<span
							class="strip-only label-micro pointer-events-none absolute top-1.5 right-2 tracking-normal {only
								? 'text-volt-ink'
								: 'opacity-0'}"
							aria-hidden="true"
						>
							ONLY
						</span>
					{/if}
				</div>
			{/if}
		{/each}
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
		background: linear-gradient(90deg, transparent, var(--volt-ink), transparent) 0 0 / 40% 100%
			no-repeat;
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
	/* Phone landscape: compact single-line summary strip with no thumbnails. */
	@media (orientation: landscape) and (max-height: 500px) {
		.strip-scroll {
			padding: 0.25rem 0.75rem;
			gap: 0.375rem;
		}
		.strip-thumb {
			display: none;
		}
		.card {
			height: 30px;
			min-width: auto;
			max-width: none;
			border-radius: 7px;
			padding: 0 0.625rem;
			gap: 0.5rem;
		}
		.strip-body {
			display: flex;
			align-items: center;
			gap: 0.45rem;
		}
		.strip-make {
			flex-shrink: 0;
			font-size: 0.625rem;
		}
		.strip-model {
			margin-top: 0;
			flex-shrink: 0;
			font-size: 0.875rem;
		}
		.strip-status {
			margin-top: 0;
			font-size: 0.75rem;
		}
		.strip-only {
			position: static;
			flex-shrink: 0;
		}
		.card:not(.only) .strip-only {
			display: none;
		}
	}
</style>
