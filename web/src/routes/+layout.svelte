<script lang="ts">
	import './layout.css';
	import Toaster from '#lib/components/ui/Toaster.svelte';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
</script>

<svelte:head>
	<meta name="description" content="Search new electric vehicle inventory from every major manufacturer near you. Compare up to five EVs at once." />
</svelte:head>

<a href="#main" class="sr-only-focusable fixed top-2 left-2 z-[200] rounded-md bg-volt px-3 py-2 font-semibold text-volt-on">Skip to content</a>
{@render children()}
<Toaster />
