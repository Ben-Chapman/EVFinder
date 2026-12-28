<script lang="ts">
	import { tick, untrack } from 'svelte';
	import { goto, pushState, replaceState } from '$app/navigation';
	import { page } from '$app/state';
	import ExternalLink from '@lucide/svelte/icons/external-link';
	import Info from '@lucide/svelte/icons/info';
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert';
	import { createFilterTracker, trackSearch, trackView } from '#lib/analytics/plausible.ts';
	import type { UiVehicle } from '#lib/api/types.ts';
	import { setMetaDescription } from '#lib/seo/head.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { ResultsState, provideResults } from '#lib/state/results.svelte.ts';
	import {
		SHORTLIST_MAX,
		compactTable,
		desktop,
		filtersPanel,
		readStoredGroup,
		readStoredView,
		shortlist,
		toasts,
		wide
	} from '#lib/state/ui.svelte.ts';
	import { parseSearch, searchDescription, searchTitle } from '#lib/url/codec.ts';
	import { isValidListingId, normalizeListingId } from '#lib/vin/wmi.ts';
	import BuildsGrid from './BuildsGrid.svelte';
	import CompareList from './CompareList.svelte';
	import CompareTable from './CompareTable.svelte';
	import ControlRail from './ControlRail.svelte';
	import DealersView from './DealersView.svelte';
	import FacetPanel from './FacetPanel.svelte';
	import FilterSheet from './FilterSheet.svelte';
	import ModelStrip from './ModelStrip.svelte';
	import NoInventory from './NoInventory.svelte';
	import Notices from './Notices.svelte';
	import ShortlistBar from './ShortlistBar.svelte';
	import SummaryBar from './SummaryBar.svelte';
	import VinDrawer from './VinDrawer.svelte';

	const results = provideResults(new ResultsState());
	const FILTERS_SIDEBAR_ID = 'filters-sidebar';
	const FILTERS_SHEET_ID = 'filters-sheet';
	// Local non-persisted sheet state for phones (< 768px) and Map view overlay.
	let localFiltersOpen = $state(false);
	let sidebarEl = $state<HTMLElement>();
	let filtersToggleEl = $state<HTMLButtonElement>();
	let showErrorDetail = $state(false);

	// Deep links: `vin` opens that vehicle's sticker, `pins` restores a shared Comparator
	// and `compare=1` opens it. Applied once the search's inventory loads.
	let pendingVin = $state<string | null>(null);
	let pendingPins = $state<string[] | null>(null);
	let pendingCompare = $state(false);
	let lookupVin = $state<string | null>(null);

	function applyOverlayFromUrl(url: URL, isNew: boolean, readyNow: boolean) {
		const sp = url.searchParams;
		const rawUrlVin = sp.get('vin')?.trim() || '';
		const urlVin = rawUrlVin ? normalizeListingId(rawUrlVin) : null;
		const urlPins =
			sp.get('pins')?.split(',').map(normalizeListingId).filter(Boolean).slice(0, SHORTLIST_MAX) ??
			null;
		const urlCompare = sp.get('compare') === '1';
		const singleMake = results.query.models.length === 1;

		if (urlPins && !shortlist.open) {
			if (readyNow) {
				const curIds = shortlist.vehicles.map((v) => v.id).join(',');
				if (curIds !== urlPins.join(',')) {
					const byId = new Map(results.all.map((v) => [v.id, v]));
					const list = urlPins.map((id) => byId.get(id)).filter((v): v is UiVehicle => !!v);
					if (list.length) shortlist.set(list);
				}
				pendingPins = null;
			} else {
				pendingPins = urlPins;
			}
		} else if (!urlPins) {
			pendingPins = null;
		}

		if (!urlCompare) {
			pendingCompare = false;
			shortlist.open = false;
		} else if (shortlist.open) {
			pendingCompare = false;
		} else if (readyNow) {
			shortlist.open = shortlist.vehicles.length > 0;
			pendingCompare = false;
		} else {
			pendingCompare = true;
		}

		if (!urlVin) {
			pendingVin = null;
			results.selected = null;
			lookupVin = null;
		} else if (results.selected?.id === urlVin || lookupVin === urlVin) {
			pendingVin = null;
		} else {
			const hit = !isNew ? results.all.find((v) => v.id === urlVin) : undefined;
			if (hit) {
				results.selected = hit;
				lookupVin = null;
				pendingVin = null;
			} else if (readyNow && isValidListingId(urlVin, { hasMake: singleMake })) {
				results.selected = null;
				lookupVin = urlVin;
				pendingVin = null;
			} else {
				pendingVin = urlVin;
			}
		}
	}

	// Filter goal: only categories the user turns on; URL-restored filters are the baseline.
	const filterTracker = createFilterTracker();
	// Tracked read: nested writes (e.g. `filters.belowMsrp = …`) must re-run this too.
	$effect(() => filterTracker.update(results.filters));

	// URL → state: every navigation re-hydrates the search; filters restore only on a new search.
	$effect(() => {
		const url = new URL(page.url.href);
		const q = parseSearch(url, page.params, catalog, { preferredView: readStoredView() });
		untrack(() => {
			if (!q.models.length) {
				goto('/', { replaceState: true });
				return;
			}
			const isNew =
				q.models.join() !== results.query.models.join() ||
				q.zip !== results.query.zip ||
				q.radius !== results.query.radius;
			const readyNow = !isNew && !results.loading && Object.keys(results.loads).length > 0;
			void results.load(q);
			if (isNew) {
				const pruned = shortlist.pruneToModels(q.models);
				if (pruned > 0) {
					toasts.show(
						`Removed ${pruned} ${pruned === 1 ? 'vehicle' : 'vehicles'} from Comparator (no longer in search)`
					);
				}
				trackSearch({ models: q.models, zip: q.zip, radius: q.radius, view: q.view });
				trackView(q.view);
				results.readFilters(url.search);
				filterTracker.reset(results.filters);
				if (!url.searchParams.has('group') && !url.searchParams.has('grp')) {
					results.groupBuilds = readStoredGroup();
				}
			}
			applyOverlayFromUrl(url, isNew, readyNow);
		});
	});

	// Hydrate persisted Comparator pins and pending deep-link params once inventory settles.
	$effect(() => {
		if (results.loading || !Object.keys(results.loads).length) return;
		const allVehicles = results.all;
		untrack(() => {
			if (allVehicles.length) shortlist.hydrateFromResults(allVehicles);
			if (pendingPins) {
				const byId = new Map(allVehicles.map((v) => [v.id, v]));
				const list = pendingPins.map((id) => byId.get(id)).filter((v): v is UiVehicle => !!v);
				if (list.length) shortlist.set(list);
				pendingPins = null;
			}
			if (pendingCompare) {
				shortlist.open = shortlist.vehicles.length > 0;
				pendingCompare = false;
			}
			if (pendingVin) {
				const hit = allVehicles.find((v) => v.id === pendingVin);
				if (hit) results.selected = hit;
				else if (isValidListingId(pendingVin, { hasMake: results.query.models.length === 1 })) {
					lookupVin = pendingVin;
				}
				pendingVin = null;
			}
		});
	});

	// State → URL: normalize path/zip/view and sync filters, sort, group,
	// open vin, and compare. Opening the Window Sticker or Comparator pushes one entry so Back closes it;
	// view, filter, sort, grouping, and close updates use history replace.
	$effect(() => {
		if (!results.query.models.length) return;
		const vin = results.selected?.id ?? lookupVin ?? pendingVin;
		const compare = shortlist.open || pendingCompare;
		const pins =
			pendingPins ?? (shortlist.vehicles.length ? shortlist.vehicles.map((v) => v.id) : null);
		const next = results.buildUrl({ vin, pins, compare });
		const current = location.pathname + location.search;
		if (next === current) return;
		const curParams = new URLSearchParams(location.search);
		const curHasVin = Boolean(curParams.get('vin'));
		const curHasCompare = curParams.get('compare') === '1';
		const shouldPush = (!curHasVin && Boolean(vin)) || (!curHasCompare && compare);
		if (shouldPush) pushState(next, {});
		else replaceState(next, {});
	});

	const view = $derived(results.query.view);
	// Mutually exclusive overall empty/error/disabled states.
	const bare = $derived(
		results.noInventory || results.allFailed || results.allNonReadyFailed || results.allDisabled
	);
	const useInlineSidebar = $derived(wide.current && view !== 'map');
	const useSessionSheet = $derived(desktop.current && !wide.current && view !== 'map');
	const showRail = $derived(useInlineSidebar && filtersPanel.open);
	const sheetOpen = $derived(useSessionSheet ? filtersPanel.open : localFiltersOpen);
	const filtersExpanded = $derived(useInlineSidebar ? showRail : sheetOpen);
	const filtersControlsId = $derived(
		useInlineSidebar ? FILTERS_SIDEBAR_ID : sheetOpen ? FILTERS_SHEET_ID : undefined
	);

	async function toggleFilters() {
		if (useInlineSidebar) {
			const next = !filtersPanel.open;
			filtersPanel.set(next);
			if (next) {
				await tick();
				sidebarEl?.focus({ preventScroll: true });
			}
			return;
		}
		if (useSessionSheet) {
			filtersPanel.toggle();
			return;
		}
		localFiltersOpen = !localFiltersOpen;
	}

	function onSidebarKeydown(e: KeyboardEvent) {
		if (e.key === 'Escape') {
			e.stopPropagation();
			filtersPanel.set(false);
			filtersToggleEl?.focus({ preventScroll: true });
		}
	}

	const primaryError = $derived.by(() => {
		for (const k of results.query.models) {
			const l = results.loads[k];
			if (l?.state === 'error') return l.error;
		}
		return null;
	});

	const primaryNotice = $derived.by(() => {
		for (const k of results.query.models) {
			const l = results.loads[k];
			if (l?.state === 'disabled') return { model: catalog.get(k), notice: l.notice };
		}
		return null;
	});

	const safeNoticeUrl = $derived.by(() => {
		const raw = primaryNotice?.notice?.url;
		if (!raw) return null;
		try {
			const parsed = new URL(raw);
			return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : null;
		} catch {
			return null;
		}
	});
	$effect(() => {
		setMetaDescription(searchDescription(results.query.models, catalog));
	});
</script>

<svelte:head>
	<title>{searchTitle(results.query.models, catalog)}</title>
</svelte:head>

<!-- Desktop Map is an app shell: the page stops scrolling and the map fills everything below the rail. -->
<div
	class="flex min-h-dvh flex-col bg-bg {view === 'map' && desktop.current && !bare ? 'h-dvh' : ''}"
>
	<SummaryBar />
	{#if bare || !(view === 'map' && !desktop.current)}<ModelStrip />{/if}
	<Notices />
	{#if bare}
		<main id="main" class="mx-auto w-full max-w-[1920px] px-3 pb-28 md:px-6 lg:px-3 xl:px-4">
			{#if results.allDisabled && primaryNotice}
				<!-- Disabled-model informational card: plain text + sanitized link, zero raw HTML. -->
				<section
					class="mx-auto mt-4 flex max-w-[600px] flex-col items-center rounded-[12px] bg-surface px-5 pt-8 pb-6 text-center shadow-[inset_0_0_0_1px_var(--line)] md:mt-8 md:px-10 md:pt-10 md:pb-8"
					role="status"
				>
					<span class="grid size-11 place-items-center rounded-full bg-info-bg text-info">
						<Info size={22} />
					</span>
					<h2 class="display mt-3 text-[1.5rem] leading-tight font-semibold md:text-[1.75rem]">
						{primaryNotice.notice?.title ?? 'Inventory Not Available'}
					</h2>
					<p class="mt-2.5 max-w-[50ch] text-[0.9375rem] leading-relaxed text-pretty text-ink-2">
						{primaryNotice.notice?.body ??
							`Inventory information for the ${primaryNotice.model ? `${primaryNotice.model.make} ${primaryNotice.model.model}` : 'selected vehicle'} is not available at this time.`}
					</p>
					{#if safeNoticeUrl}
						<a
							href={safeNoticeUrl}
							target="_blank"
							rel="noopener noreferrer"
							class="btn-volt mt-5 h-11 px-5"
						>
							Visit manufacturer site <ExternalLink size={15} />
						</a>
					{/if}
				</section>
			{:else if results.allFailed || results.allNonReadyFailed}
				<!-- All-failed error card -->
				<section
					class="mx-auto mt-4 flex max-w-[600px] flex-col items-center rounded-[12px] bg-surface px-5 pt-8 pb-6 text-center shadow-[inset_0_0_0_1px_var(--line)] md:mt-8 md:px-10 md:pt-10 md:pb-8"
					role="alert"
				>
					<span class="grid size-11 place-items-center rounded-full bg-markup-bg text-markup">
						<TriangleAlert size={22} />
					</span>
					<h2 class="display mt-3 text-[1.5rem] leading-tight font-semibold md:text-[1.75rem]">
						Hmm, There's Been an Error
					</h2>
					<p class="mt-2.5 max-w-[50ch] text-[0.9375rem] leading-relaxed text-pretty text-ink-2">
						{primaryError?.message ?? 'The inventory service could not complete your request.'}
					</p>
					<p class="mt-1 text-[0.875rem] text-ink-3">Please adjust your search and retry.</p>
					<div class="mt-5 flex flex-wrap items-center justify-center gap-2">
						<button
							type="button"
							class="btn-volt h-11 px-6"
							onclick={() => void results.retryAll()}
						>
							Retry
						</button>
						{#if primaryError?.code || primaryError?.requestId}
							<button
								type="button"
								class="btn-ghost h-11 px-4"
								aria-expanded={showErrorDetail}
								onclick={() => (showErrorDetail = !showErrorDetail)}
							>
								{showErrorDetail ? 'Hide details' : 'Details'}
							</button>
						{/if}
					</div>
					{#if showErrorDetail && primaryError}
						<p
							class="num mt-4 rounded-md bg-surface-2 px-3 py-2 font-mono text-[0.75rem] text-ink-3"
						>
							{primaryError.code}{primaryError.requestId ? ` · ${primaryError.requestId}` : ''}
						</p>
					{/if}
				</section>
			{:else if results.noInventory}
				<NoInventory />
			{/if}
		</main>
	{:else}
		<ControlRail
			onfilters={toggleFilters}
			filtersOpen={filtersExpanded}
			controlsId={filtersControlsId}
			bind:toggleEl={filtersToggleEl}
		/>

		{#if view === 'map'}
			<main id="main" class="flex min-h-0 flex-1 flex-col" aria-busy={results.loading}>
				<!-- Lazy-loaded only when the Map view is opened so maplibre-gl never enters the initial bundle. -->
				{#await import('./MapView.svelte')}
					<div class="grid flex-1 place-items-center bg-sunken text-ink-3">
						<p class="label-micro">Loading map…</p>
					</div>
				{:then mod}
					<mod.default />
				{/await}
			</main>
		{:else}
			<div
				class="results-shell mx-auto flex w-full max-w-[1920px] items-start gap-6 px-3 pb-28 md:px-6 lg:px-3 xl:px-4"
			>
				<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
				<aside
					id={FILTERS_SIDEBAR_ID}
					bind:this={sidebarEl}
					tabindex="-1"
					hidden={!showRail}
					onkeydown={onSidebarKeydown}
					class={showRail
						? 'sticky top-[108px] max-h-[calc(100dvh-120px)] w-[280px] shrink-0 overflow-y-auto overscroll-contain pt-1 pr-3 pb-8 outline-none [scrollbar-gutter:stable] xl:pr-4'
						: 'hidden'}
					aria-label="Filters"
				>
					{#if showRail}<FacetPanel />{/if}
				</aside>
				<main id="main" class="min-w-0 flex-1" aria-busy={results.loading}>
					{#if view === 'table'}
						{#if wide.current || compactTable.current}<CompareTable />{:else}<CompareList />{/if}
					{:else if view === 'builds'}
						<BuildsGrid />
					{:else}
						<DealersView />
					{/if}
				</main>
			</div>
		{/if}
	{/if}

	<FilterSheet
		contentId={FILTERS_SHEET_ID}
		bind:open={
			() => sheetOpen,
			(v) => {
				if (useSessionSheet) filtersPanel.set(v);
				else localFiltersOpen = v;
			}
		}
	/>
	<VinDrawer
		vin={results.selected?.id ?? lookupVin}
		vehicle={results.selected}
		lookup={{
			make: results.query.models.length === 1 ? results.query.models[0].split('/')[0] : null,
			ref: null
		}}
		onclose={() => {
			results.selected = null;
			lookupVin = null;
		}}
	/>
	<ShortlistBar />
</div>

<style>
	@media (orientation: landscape) and (max-height: 500px) {
		.results-shell {
			padding-left: 0.75rem;
			padding-right: 0.75rem;
			padding-bottom: 4.5rem;
		}
	}
</style>
