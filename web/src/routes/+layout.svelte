<script lang="ts">
	import './layout.css';
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import SeoShell from '#lib/components/seo/SeoShell.svelte';
	import { initAnalytics } from '#lib/analytics/plausible.ts';
	import { reportClientError } from '#lib/api/client.ts';
	import Toaster from '#lib/components/ui/Toaster.svelte';
	import Logo from '#lib/components/ui/Logo.svelte';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { DEFAULT_DESCRIPTION } from '#lib/url/codec.ts';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	let mounted = $state(false);

	onMount(() => {
		mounted = true;
		initAnalytics();
		void catalog.load();
		const onError = (event: ErrorEvent) => {
			if (event.message) void reportClientError(`Unhandled error: ${event.message}`);
		};
		const onRejection = (event: PromiseRejectionEvent) => {
			const msg =
				event.reason instanceof Error
					? `${event.reason.name}: ${event.reason.message}`
					: String(event.reason ?? 'Promise rejected');
			void reportClientError(`Unhandled rejection: ${msg}`);
		};
		window.addEventListener('error', onError);
		window.addEventListener('unhandledrejection', onRejection);
		return () => {
			window.removeEventListener('error', onError);
			window.removeEventListener('unhandledrejection', onRejection);
		};
	});
</script>

<!-- Prerendered pages get their head from FastAPI; emitting it here too would duplicate it. -->
<svelte:head>
	{#if mounted}<meta name="description" content={DEFAULT_DESCRIPTION} />{/if}
</svelte:head>

<a href="#main" class="sr-only-focusable fixed top-2 left-2 z-[200] rounded-md bg-volt px-3 py-2 font-semibold text-volt-on">Skip to content</a>

{#if catalog.ready}
	{@render children()}
{:else if catalog.status === 'error'}
	<div class="flex min-h-dvh flex-col items-center justify-center bg-bg px-4 text-center">
		<Logo />
		<h1 class="display mt-6 text-[1.5rem] font-semibold text-ink">Hmm, There's Been an Error</h1>
		<p class="mt-2 max-w-[44ch] text-[0.9375rem] text-ink-2">
			{catalog.error?.message ?? 'Could not load the vehicle catalog.'}
		</p>
		<button type="button" class="btn-volt mt-5 h-11 px-6" onclick={() => void catalog.load({ force: true })}>
			Retry
		</button>
	</div>
{:else if page.data.seo}
	<SeoShell seo={page.data.seo} />
{:else}
	<div id="main" class="flex min-h-dvh flex-col bg-bg" aria-busy="true" aria-label="Loading The EVFinder"></div>
{/if}

<Toaster />
