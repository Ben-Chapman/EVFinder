<script lang="ts">
	import { untrack } from 'svelte';
	import { goto, replaceState } from '$app/navigation';
	import { page } from '$app/state';
	import { ResultsState, provideResults } from '#lib/results.svelte.ts';
	import { parseSearch, searchTitle } from '#lib/search-url.ts';
	import type { Vehicle } from '#lib/types.ts';
	import { SHORTLIST_MAX, desktop, shortlist, wide } from '#lib/ui.svelte.ts';
	import { isVin } from '#lib/vin-wmi.ts';
	import BuildsGrid from './BuildsGrid.svelte';
	import CompareList from './CompareList.svelte';
	import CompareTable from './CompareTable.svelte';
	import ControlRail from './ControlRail.svelte';
	import DealersView from './DealersView.svelte';
	import FacetPanel from './FacetPanel.svelte';
	import FilterSheet from './FilterSheet.svelte';
	import MapView from './MapView.svelte';
	import ModelStrip from './ModelStrip.svelte';
	import NoInventory from './NoInventory.svelte';
	import Notices from './Notices.svelte';
	import ShortlistBar from './ShortlistBar.svelte';
	import SummaryBar from './SummaryBar.svelte';
	import VinDrawer from './VinDrawer.svelte';

	const results = provideResults(new ResultsState());
	let filtersOpen = $state(false);
	let railOpen = $state(true);

	// Deep links: `vin` opens that vehicle's sticker (C8), `pins` restores a shared Comparator and
	// `compare=1` opens it (D10). Read from arriving URLs and applied once the search's inventory loads.
	let pendingVin = $state<string | null>(null);
	let pendingPins = $state<string[] | null>(null);
	let pendingCompare = $state(false);
	// A linked VIN that isn't in these results (sold, or outside the radius): its sticker looks it up by VIN.
	let lookupVin = $state<string | null>(null);

	// URL → state: every navigation re-hydrates the search (URL-004); filters restore only on a new search.
	// `page.url` changes only on real navigations: the shallow rewrites below leave it alone.
	$effect(() => {
		const url = new URL(page.url.href);
		const q = parseSearch(url, page.params);
		untrack(() => {
			if (!q.models.length) {
				goto('/', { replaceState: true });
				return;
			}
			const isNew =
				q.models.join() !== results.query.models.join() || q.zip !== results.query.zip || q.radius !== results.query.radius;
			results.load(q);
			if (isNew) results.readFilters(url.searchParams);
			const sp = url.searchParams;
			pendingVin = sp.get('vin')?.trim().toUpperCase() || null;
			pendingPins = sp.get('pins')?.split(',').filter(Boolean).slice(0, SHORTLIST_MAX) ?? null;
			pendingCompare = sp.get('compare') === '1';
		});
	});

	$effect(() => {
		if (!(pendingVin || pendingPins || pendingCompare) || results.loading || !Object.keys(results.loads).length) return;
		untrack(() => {
			if (pendingPins) {
				const byVin = new Map(results.all.map((v) => [v.vin, v]));
				const list = pendingPins.map((vin) => byVin.get(vin)).filter((v): v is Vehicle => !!v);
				if (list.length) shortlist.set(list);
				pendingPins = null;
			}
			if (pendingCompare) {
				shortlist.open = shortlist.vehicles.length > 0;
				pendingCompare = false;
			}
			if (pendingVin) {
				const hit = results.all.find((v) => v.vin === pendingVin);
				if (hit) results.selected = hit;
				else if (isVin(pendingVin)) lookupVin = pendingVin;
				pendingVin = null;
			}
		});
	});

	// State → URL: filters, sort, view, the open vehicle and the open Comparator are shareable without
	// adding history entries (URL-005). Compared with the address bar, not `page.url`, which shallow
	// rewrites never update.
	$effect(() => {
		const url = new URL(location.href);
		const sp = url.searchParams;
		results.writeFilters(sp);
		if (results.query.view === 'table') sp.delete('view');
		else sp.set('view', results.query.view);
		const vin = results.selected?.vin ?? lookupVin ?? pendingVin;
		if (vin) sp.set('vin', vin);
		else sp.delete('vin');
		if (pendingPins) sp.set('pins', pendingPins.join(','));
		else sp.delete('pins');
		if (shortlist.open || pendingCompare) sp.set('compare', '1');
		else sp.delete('compare');
		const next = url.pathname + '?' + sp.toString().replace(/%2F/g, '/').replace(/%2C/g, ',');
		if (next !== location.pathname + location.search) replaceState(next, {});
	});

	const view = $derived(results.query.view);
	// Nothing to browse: a search with no stock in range (RES-007 state 1), or a ZIP the prototype has no
	// snapshot for (Notices says so). The views, the control rail and the filters step aside.
	const bare = $derived(results.noInventory || results.coverage === 'none');
	const showRail = $derived(wide.current && railOpen && view !== 'map');
</script>

<svelte:head>
	<title>{searchTitle(results.query.models)}</title>
</svelte:head>

<!-- Desktop Map is an app shell: the page stops scrolling and the map fills everything below the rail. -->
<div class="flex min-h-dvh flex-col bg-bg {view === 'map' && desktop.current && !bare ? 'h-dvh' : ''}">
	<SummaryBar />
	{#if bare || !(view === 'map' && !desktop.current)}<ModelStrip />{/if}
	<Notices />
	{#if bare}
		<main id="main" class="mx-auto w-full max-w-[1920px] px-3 pb-28 md:px-6 xl:px-8">
			{#if results.noInventory}<NoInventory />{/if}
		</main>
	{:else}
		<ControlRail
			onfilters={() => {
				if (wide.current && view !== 'map') railOpen = !railOpen;
				else filtersOpen = true;
			}}
			railOpen={showRail}
		/>

		{#if view === 'map'}
			<main id="main" class="flex min-h-0 flex-1 flex-col" aria-busy={results.loading}>
				<MapView />
			</main>
		{:else}
			<div class="mx-auto flex w-full max-w-[1920px] items-start gap-6 px-3 pb-28 md:px-6 xl:px-8">
				{#if showRail}
					<aside class="sticky top-[108px] hidden max-h-[calc(100dvh-120px)] w-[264px] shrink-0 overflow-y-auto overscroll-contain pt-1 pb-8 lg:block" aria-label="Filters">
						<FacetPanel />
					</aside>
				{/if}
				<main id="main" class="min-w-0 flex-1" aria-busy={results.loading}>
					{#if view === 'table'}
						{#if wide.current}<CompareTable />{:else}<CompareList />{/if}
					{:else if view === 'builds'}
						<BuildsGrid />
					{:else}
						<DealersView />
					{/if}
				</main>
			</div>
		{/if}
	{/if}

	<FilterSheet bind:open={filtersOpen} />
	<VinDrawer
		vin={results.selected?.vin ?? lookupVin}
		vehicle={results.selected}
		onclose={() => {
			results.selected = null;
			lookupVin = null;
		}}
	/>
	<ShortlistBar />
</div>
