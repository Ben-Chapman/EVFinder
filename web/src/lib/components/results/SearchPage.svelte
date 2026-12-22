<script lang="ts">
	import { replaceState } from '$app/navigation';
	import { page } from '$app/state';
	import { setMetaDescription } from '#lib/seo/head.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { readStoredView } from '#lib/state/ui.svelte.ts';
	import { isRadius, isZip, parseSearch, searchDescription, searchTitle } from '#lib/url/codec.ts';
	import Landing from '../landing/Landing.svelte';
	import ResultsPage from './ResultsPage.svelte';

	// A search URL runs only when its ZIP and radius are valid.
	// Otherwise the landing form, filled from the link, shows each invalid value's message (an empty ZIP
	// stays neutral) and nothing runs until fixed and submitted.
	const q = $derived(
		parseSearch(new URL(page.url.href), page.params, catalog, { preferredView: readStoredView() })
	);
	const unsearchable = $derived(q.models.length > 0 && !(isZip(q.zip) && isRadius(q.radius)));

	// Normalize legacy /inventory/{year}/{make}/{model} without query params to the yearless path.
	$effect(() => {
		if (!unsearchable || !q.legacyYearPath || q.models.length !== 1) return;
		const canonical = `/inventory/${q.models[0]}${page.url.search}`;
		if (canonical !== location.pathname + location.search) {
			replaceState(canonical, {});
		}
	});
	$effect(() => {
		if (unsearchable) setMetaDescription(searchDescription(q.models, catalog));
	});
</script>

<svelte:head>
	{#if unsearchable}
		<title>{searchTitle(q.models, catalog)}</title>
	{/if}
</svelte:head>

{#if unsearchable}
	<!-- Keyed, so Back/Forward between two such links refills the form. -->
	{#key page.url.href}<Landing prefill={q} />{/key}
{:else}
	<ResultsPage />
{/if}
