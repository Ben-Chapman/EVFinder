<script lang="ts">
	import { quadOut, sineInOut } from 'svelte/easing';
	import { fade, fly } from 'svelte/transition';
	import ArrowUpDown from '@lucide/svelte/icons/arrow-up-down';
	import Building2 from '@lucide/svelte/icons/building-2';
	import Info from '@lucide/svelte/icons/info';
	import LayoutGrid from '@lucide/svelte/icons/layout-grid';
	import MapIcon from '@lucide/svelte/icons/map';
	import Rows3 from '@lucide/svelte/icons/rows-3';
	import SlidersHorizontal from '@lucide/svelte/icons/sliders-horizontal';
	import X from '@lucide/svelte/icons/x';
	import { trackView } from '#lib/analytics/plausible.ts';
	import type { SortDir, SortKey, View } from '#lib/api/types.ts';
	import { count } from '#lib/format/format.ts';
	import {
		groupCapWarnings,
		isCapWarningCode,
		type CapWarningInput
	} from '#lib/format/warnings.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { useResults } from '#lib/state/results.svelte.ts';
	import { writeStoredView } from '#lib/state/ui.svelte.ts';
	import { plainName, sortLabel } from '#lib/url/codec.ts';
	import StatusIcon from '../ui/StatusIcon.svelte';

	// Two-tier control: view switcher + quick rail (sort, 1-tap toggles, Filters · N, live count).
	let {
		onfilters,
		filtersOpen,
		controlsId,
		toggleEl = $bindable()
	}: {
		onfilters: () => void;
		filtersOpen: boolean;
		controlsId?: string;
		toggleEl?: HTMLButtonElement;
	} = $props();
	const results = useResults();

	const VIEWS: { id: View; label: string; icon: typeof Rows3 }[] = [
		{ id: 'table', label: 'Compare', icon: Rows3 },
		{ id: 'builds', label: 'Builds', icon: LayoutGrid },
		{ id: 'map', label: 'Map', icon: MapIcon },
		{ id: 'dealers', label: 'Dealers', icon: Building2 }
	];
	// The menu offers every sort; a reversed sort picked from a table header joins it beside its pair, so the
	// select always names what the list is sorted by.
	const MENU: [SortKey, SortDir][] = [
		['distance', 1],
		['price', 1],
		['price', -1],
		['savings', 1],
		['stock', 1],
		['year', 1],
		['vehicle', 1],
		['color', 1],
		['drive', 1],
		['dealer', 1]
	];
	const sortOptions = $derived.by(() => {
		const { sort, sortDir } = results;
		if (MENU.some(([k, d]) => k === sort && d === sortDir)) return MENU;
		const at = MENU.findIndex(([k]) => k === sort) + 1;
		return [...MENU.slice(0, at), [sort, sortDir] as [SortKey, SortDir], ...MENU.slice(at)];
	});
	const filterBadge = $derived(results.activeFilterCount);
	const shown = $derived(results.filtered.length);
	const showSort = $derived(results.query.view !== 'dealers');

	const CAP_TOAST_ID = 'cap-notice-toast';
	const CAP_AUTO_HIDE_MS = 6500;
	const prefersReducedMotion = () =>
		typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

	const capNotices = $derived.by(() => {
		const raw: CapWarningInput[] = [];
		for (const key of results.query.models) {
			const meta = results.metaFor(key);
			if (!meta?.warnings.length) continue;
			const entry = catalog.get(key);
			const make = entry?.make ?? null;
			const model = entry ? plainName(entry.model) : key;
			for (const w of meta.warnings) {
				if (!isCapWarningCode(w.code)) continue;
				raw.push({ key, make, model, code: w.code, message: w.message });
			}
		}
		return groupCapWarnings(raw);
	});

	const capKey = $derived(
		capNotices.length
			? `${results.query.zip}|${results.query.radius}|${capNotices.map((n) => `${n.code}|${n.label}|${n.message}`).join('\n')}`
			: ''
	);

	let capOpen = $state(false);
	let capManual = $state(false);
	let capPaused = $state(false);
	let lastCapKey = '';
	let capToastEl = $state<HTMLDivElement>();
	let capToggleDesktopEl = $state<HTMLButtonElement>();
	let capToggleMobileEl = $state<HTMLButtonElement>();

	function toggleCapToast() {
		if (capOpen) {
			capOpen = false;
			capManual = false;
		} else {
			capOpen = true;
			capManual = true;
		}
	}

	function dismissCapToast() {
		capOpen = false;
		capManual = false;
	}

	$effect(() => {
		const key = capKey;
		if (!key) {
			lastCapKey = '';
			capOpen = false;
			capManual = false;
			return;
		}
		if (key !== lastCapKey) {
			lastCapKey = key;
			capOpen = true;
			capManual = false;
		}
	});

	$effect(() => {
		if (!capOpen || capManual || capPaused) return;
		const timer = setTimeout(() => {
			capOpen = false;
		}, CAP_AUTO_HIDE_MS);
		return () => clearTimeout(timer);
	});

	$effect(() => {
		if (!capOpen) return;
		const onKey = (e: KeyboardEvent) => {
			if (e.key === 'Escape') dismissCapToast();
		};
		const onPointerDown = (e: PointerEvent) => {
			const target = e.target as Node | null;
			if (!target) return;
			if (
				capToastEl?.contains(target) ||
				capToggleDesktopEl?.contains(target) ||
				capToggleMobileEl?.contains(target)
			) {
				return;
			}
			dismissCapToast();
		};
		window.addEventListener('keydown', onKey);
		window.addEventListener('pointerdown', onPointerDown, true);
		return () => {
			window.removeEventListener('keydown', onKey);
			window.removeEventListener('pointerdown', onPointerDown, true);
		};
	});

	let strip = $state<HTMLDivElement>();
	let fadeRight = $state(false);

	function updateFade() {
		if (!strip) return;
		fadeRight = strip.scrollWidth - strip.clientWidth - strip.scrollLeft > 4;
	}

	$effect(() => {
		void showSort;
		void filterBadge;
		void results.quickCount;
		void results.dealerFocus;
		void results.focusModel;
		void results.sort;
		void results.sortDir;
		updateFade();
		addEventListener('resize', updateFade);
		return () => removeEventListener('resize', updateFade);
	});
</script>

<div
	class="rail-bar sticky top-[52px] z-30 border-b border-line bg-bg/92 backdrop-blur-md"
	data-rail
>
	<div
		class="rail-inner mx-auto flex max-w-[1920px] flex-col gap-2 px-3 py-2 md:px-6 lg:flex-row-reverse lg:items-center lg:gap-4 lg:px-3 lg:py-1.5 xl:px-4"
	>
		<div
			class="seg grid grid-cols-4 lg:w-[400px] lg:shrink-0"
			role="tablist"
			aria-label="Results view"
		>
			{#each VIEWS as v (v.id)}
				<button
					type="button"
					role="tab"
					aria-selected={results.query.view === v.id}
					class="seg-btn"
					onclick={() => {
						if (v.id !== results.query.view) trackView(v.id);
						results.setView(v.id);
						writeStoredView(v.id);
					}}
				>
					<v.icon size={16} strokeWidth={2} />
					<span>{v.label}</span>
				</button>
			{/each}
		</div>

		<div class="flex min-w-0 flex-1 items-center gap-1.5">
			<button
				bind:this={toggleEl}
				type="button"
				class="chip-toggle filters-toggle shrink-0"
				data-filters-toggle
				data-active={filterBadge > 0 || filtersOpen}
				aria-expanded={filtersOpen}
				aria-controls={controlsId}
				onclick={onfilters}
			>
				<SlidersHorizontal size={15} strokeWidth={2} />
				<span class="inline-flex items-center gap-1">
					Filters{#if filterBadge}{' '}<span class="text-ink-3">·</span>{' '}<span
							class="badge num"
						>
							{filterBadge}
						</span>{/if}
				</span>
			</button>
			<div class="relative min-w-0 flex-1">
				<div
					bind:this={strip}
					onscroll={updateFade}
					class="scrollbar-none flex items-center gap-1.5 overflow-x-auto pr-4 lg:pr-0"
				>
					{#if showSort}
						<!-- The chip shows the sort's name; an invisible 16px <select> over it takes the tap, so the chip
						     sizes to the current name in every engine and iOS never zooms on focus. -->
						<label
							class="sort chip-toggle relative shrink-0"
							data-active={results.sort !== 'distance' || results.sortDir !== 1}
						>
							<ArrowUpDown size={15} strokeWidth={2} />
							<span class="sr-only">Sort by</span>
							<span class="font-semibold text-ink" aria-hidden="true">
								{sortLabel(results.sort, results.sortDir)}
							</span>
							<select
								class="absolute inset-0 size-full cursor-pointer appearance-none text-base opacity-0"
								value="{results.sort}:{results.sortDir}"
								onchange={(e) => {
									const [key, dir] = e.currentTarget.value.split(':');
									results.setSort(key as SortKey, Number(dir) as SortDir);
								}}
							>
								{#each sortOptions as [k, d] (`${k}:${d}`)}<option value="{k}:{d}">
										{sortLabel(k, d)}
									</option>{/each}
							</select>
						</label>
					{/if}
					<button
						type="button"
						class="chip-toggle shrink-0"
						aria-pressed={results.onLot}
						onclick={() => results.toggleOnLot()}
					>
						<StatusIcon status="IN_STOCK" size={13} />On lot
					</button>
					<button
						type="button"
						class="chip-toggle shrink-0"
						aria-pressed={results.filters.belowMsrp}
						onclick={() => (results.filters.belowMsrp = !results.filters.belowMsrp)}
					>
						Below MSRP
					</button>
					{#if filterBadge || results.quickCount || results.dealerFocus || results.focusModel}
						<button
							type="button"
							class="chip-toggle shrink-0 text-ink-3"
							onclick={() => {
								results.clearFilters();
							}}
						>
							Clear all
						</button>
					{/if}
				</div>
				{#if fadeRight}
					<span
						class="fade-right pointer-events-none absolute inset-y-0 right-0 w-7 lg:hidden"
						aria-hidden="true"
					></span>
				{/if}
			</div>
			<div class="flex shrink-0 items-center gap-1.5 pl-2 max-lg:hidden">
				<p class="num text-[0.8125rem] text-ink-2" aria-live="polite">
					{#if results.loading && !shown}Loading…{:else}<b class="font-semibold text-ink">
							{count(shown)}
						</b>
						{shown === 1 ? 'vehicle' : 'vehicles'} shown{#if results.loading}{' · more loading…'}{/if}{/if}
				</p>
				{#if capNotices.length > 0}
					<button
						bind:this={capToggleDesktopEl}
						type="button"
						class="cap-info-btn"
						data-cap-info-toggle
						aria-label="About result limits"
						aria-expanded={capOpen}
						aria-controls={CAP_TOAST_ID}
						onclick={toggleCapToast}
					>
						<Info size={13} strokeWidth={2.25} />
					</button>
				{/if}
			</div>
		</div>
		<div
			class="rail-count-mobile -mt-0.5 flex items-center gap-1.5 text-[0.75rem] text-ink-3 lg:hidden"
		>
			<p class="num" aria-live="polite">
				{#if results.loading && !shown}Loading inventory…{:else}<b class="font-semibold text-ink">
						{count(shown)}
					</b>
					{shown === 1 ? 'vehicle' : 'vehicles'} shown{#if results.loading}{' · more loading…'}{/if}{results.focusModel
						? ` · ${plainName(catalog.get(results.focusModel)?.model ?? '')} only`
						: ''}{results.dealerFocus ? ' · dealer focus' : ''}{/if}
			</p>
			{#if capNotices.length > 0}
				<button
					bind:this={capToggleMobileEl}
					type="button"
					class="cap-info-btn"
					data-cap-info-toggle
					aria-label="About result limits"
					aria-expanded={capOpen}
					aria-controls={CAP_TOAST_ID}
					onclick={toggleCapToast}
				>
					<Info size={13} strokeWidth={2.25} />
				</button>
			{/if}
		</div>
	</div>

	{#if capOpen && capNotices.length > 0}
		<div
			class="cap-toast-wrap pointer-events-none"
			in:fly|global={{
				y: prefersReducedMotion() ? 0 : -10,
				delay: prefersReducedMotion() || capManual ? 0 : 120,
				duration: prefersReducedMotion() ? 0 : capManual ? 320 : 420,
				easing: quadOut
			}}
			out:fade|global={{
				duration: prefersReducedMotion() ? 0 : 500,
				easing: sineInOut
			}}
		>
			<div
				bind:this={capToastEl}
				id={CAP_TOAST_ID}
				class="cap-toast pointer-events-auto"
				role="status"
				data-cap-toast
				onmouseenter={() => (capPaused = true)}
				onmouseleave={() => (capPaused = false)}
				onfocusin={() => (capPaused = true)}
				onfocusout={(e) => {
					const next = e.relatedTarget as Node | null;
					if (!next || !e.currentTarget.contains(next)) capPaused = false;
				}}
			>
				<Info size={16} class="cap-toast-icon mt-0.5 shrink-0" />
				<div class="min-w-0 flex-1 space-y-1">
					{#each capNotices as item (item.id)}
						<p data-warning-code={item.code}>
							<b>{item.label}:</b>
							{item.message}
						</p>
					{/each}
				</div>
				<button
					type="button"
					class="cap-toast-close shrink-0"
					aria-label="Dismiss notice"
					onclick={dismissCapToast}
				>
					<X size={15} strokeWidth={2.25} />
				</button>
			</div>
		</div>
	{/if}
</div>

<style>
	.seg {
		gap: 2px;
		padding: 2px;
		border-radius: 8px;
		background: var(--bg-sunken);
		box-shadow: inset 0 0 0 1px var(--line);
	}
	.seg-btn {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 6px;
		height: 44px;
		border-radius: 6px;
		font-size: 0.8125rem;
		font-weight: 650;
		color: var(--ink-3);
		transition:
			background 0.12s,
			color 0.12s;
	}
	@media (min-width: 1024px) and (pointer: fine) {
		.seg-btn {
			height: 40px;
		}
		.rail-inner :global(.chip-toggle) {
			height: 44px;
		}
	}
	.filters-toggle {
		min-height: 44px;
		height: 44px;
	}
	.seg-btn:hover {
		color: var(--ink);
	}
	.seg-btn[aria-selected='true'] {
		background: var(--surface);
		color: var(--ink);
		box-shadow:
			var(--shadow-sm),
			inset 0 -2px 0 var(--volt-ink);
	}
	.badge {
		display: inline-grid;
		place-items: center;
		min-width: 18px;
		height: 18px;
		padding: 0 4px;
		border-radius: 999px;
		background: var(--volt);
		color: var(--volt-on);
		font-size: 0.6875rem;
		font-weight: 800;
	}
	.fade-right {
		background: linear-gradient(to left, var(--bg) 15%, transparent);
	}
	.cap-info-btn {
		position: relative;
		display: inline-grid;
		place-items: center;
		width: 20px;
		height: 20px;
		flex-shrink: 0;
		border-radius: 999px;
		background: var(--info-bg);
		color: var(--info);
		box-shadow: inset 0 0 0 1px color-mix(in oklab, var(--info) 35%, transparent);
		transition:
			background 0.12s,
			box-shadow 0.12s,
			color 0.12s;
	}
	/* Generous mobile hit area without adding vertical height to the rail. */
	.cap-info-btn::after {
		content: '';
		position: absolute;
		inset: -10px;
	}
	.cap-info-btn:hover {
		background: color-mix(in oklab, var(--info) 18%, var(--surface));
		box-shadow: inset 0 0 0 1px color-mix(in oklab, var(--info) 55%, transparent);
	}
	.cap-info-btn[aria-expanded='true'] {
		background: color-mix(in oklab, var(--info) 20%, var(--surface));
		box-shadow: inset 0 0 0 1.5px var(--info);
	}
	.cap-toast-wrap {
		position: absolute;
		top: calc(100% + 8px);
		inset-inline: 0;
		display: flex;
		justify-content: center;
		padding-inline: 12px;
	}
	@media (min-width: 768px) {
		.cap-toast-wrap {
			padding-inline: 24px;
		}
	}
	@media (min-width: 1024px) {
		.cap-toast-wrap {
			max-width: 1920px;
			margin-inline: auto;
			padding-inline: 12px;
		}
	}
	@media (min-width: 1280px) {
		.cap-toast-wrap {
			padding-inline: 16px;
		}
	}
	.cap-toast {
		display: flex;
		align-items: flex-start;
		gap: 9px;
		width: 100%;
		max-width: 560px;
		padding: 10px 10px 10px 12px;
		border-radius: 10px;
		background: var(--surface);
		color: var(--ink);
		font-size: 0.8125rem;
		line-height: 1.4;
		box-shadow:
			inset 3px 0 0 var(--info),
			inset 0 0 0 1px var(--line-strong),
			var(--shadow-lg);
	}
	@media (min-width: 640px) {
		.cap-toast {
			width: auto;
		}
	}
	.cap-toast :global(.cap-toast-icon) {
		color: var(--info);
	}
	.cap-toast-close {
		position: relative;
		display: inline-grid;
		place-items: center;
		width: 24px;
		height: 24px;
		margin: -2px -2px -2px 0;
		border-radius: 6px;
		color: var(--ink-3);
		transition:
			background 0.12s,
			color 0.12s;
	}
	.cap-toast-close::after {
		content: '';
		position: absolute;
		inset: -8px;
	}
	.cap-toast-close:hover {
		background: var(--bg-sunken);
		color: var(--ink);
	}
	/* The focused <select> is invisible, so its chip carries the focus ring. */
	.sort:has(select:focus-visible) {
		outline: 2px solid var(--focus);
		outline-offset: 2px;
	}
	/* Phone landscape (667x375, 844x390, 932x430): compact single-row rail flush under the 42px header. */
	@media (orientation: landscape) and (max-height: 500px) {
		.rail-bar {
			top: 42px;
		}
		.rail-inner {
			flex-direction: row-reverse;
			align-items: center;
			gap: 0.5rem;
			padding: 0.25rem 0.75rem;
		}
		.seg {
			flex-shrink: 0;
			width: auto;
		}
		.seg-btn {
			height: 32px;
			padding: 0 0.5rem;
			gap: 0.25rem;
			font-size: 0.75rem;
		}
		.rail-inner :global(.chip-toggle),
		.filters-toggle {
			min-height: 32px;
			height: 32px;
			padding: 0 0.5rem;
			font-size: 0.75rem;
		}
		.rail-count-mobile {
			display: none;
		}
	}
</style>
