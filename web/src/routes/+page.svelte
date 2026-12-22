<script lang="ts">
	import { afterNavigate } from '$app/navigation';
	import Landing from '#lib/components/landing/Landing.svelte';
	import { setMetaDescription } from '#lib/seo/head.ts';
	import { DEFAULT_DESCRIPTION, DEFAULT_TITLE } from '#lib/url/codec.ts';

	// Keep FastAPI's catalog-driven home description on initial load; reset on client navigation back to `/`.
	afterNavigate(({ from }) => {
		if (from) setMetaDescription(DEFAULT_DESCRIPTION);
	});
</script>

<svelte:head>
	<title>{DEFAULT_TITLE}</title>
</svelte:head>

<Landing />
