<script lang="ts">
	import { page } from '$app/state';
	import { isRadius, isZip, parseSearch, searchTitle } from '#lib/search-url.ts';
	import Landing from '../landing/Landing.svelte';
	import ResultsPage from './ResultsPage.svelte';

	// A search URL (URL-001/002) searches only when its ZIP (SRCH-002) and radius (SRCH-003) are valid. Otherwise
	// the landing form, filled from the link, shows each invalid value's message (an empty ZIP stays neutral) and
	// nothing runs until the form is fixed and submitted (SRCH-004). Any other link goes to the results, which also
	// send a link with no valid model home (URL-003).
	const q = $derived(parseSearch(new URL(page.url.href), page.params));
	const unsearchable = $derived(q.models.length > 0 && !(isZip(q.zip) && isRadius(q.radius)));
</script>

<svelte:head>
	{#if unsearchable}<title>{searchTitle(q.models)}</title>{/if}
</svelte:head>

{#if unsearchable}
	<!-- Keyed, so Back/Forward between two such links refills the form. -->
	{#key page.url.href}<Landing prefill={q} />{/key}
{:else}
	<ResultsPage />
{/if}
