<script lang="ts">
	import Landing from '#lib/components/landing/Landing.svelte';
	import { DEFAULT_TITLE } from '#lib/url/codec.ts';
</script>

<svelte:head>
	<title>{DEFAULT_TITLE}</title>
</svelte:head>

<Landing />
