<script lang="ts">
	import { page } from '$app/state';
	import SearchPage from '#lib/components/results/SearchPage.svelte';
	import StandaloneSticker from '#lib/components/results/StandaloneSticker.svelte';
	import { parseSearch } from '#lib/search-url.ts';

	// A VIN with no vehicles to search is a vehicle-only share link (URL-008): its Window Sticker over the landing page.
	const standalone = $derived(page.url.searchParams.has('vin') && !parseSearch(new URL(page.url.href), page.params).models.length);
</script>

{#if standalone}<StandaloneSticker />{:else}<SearchPage />{/if}
