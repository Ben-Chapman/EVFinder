<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { readStoredView } from '#lib/state/ui.svelte.ts';
	import { DEFAULT_RADIUS, resultsHref, type SearchQuery } from '#lib/url/codec.ts';
	import Logo from '../ui/Logo.svelte';
	import SiteFooter from '../ui/SiteFooter.svelte';
	import ThemeToggle from '../ui/ThemeToggle.svelte';
	import HeroShowcase from './HeroShowcase.svelte';
	import SearchConsole from './SearchConsole.svelte';

	// Minimal showroom landing: logo, theme, editorial stage with the 3-field search docked on it.
	// Also serves as the backdrop of a vehicle-only share link's Window Sticker, and the form of a
	// search link that can't run as given (`prefill`).
	// `deterministic` keeps a stable backdrop (the catalog default) instead of a random model.
	let {
		prefill,
		deterministic = false
	}: { prefill?: Pick<SearchQuery, 'models' | 'zip' | 'radius'>; deterministic?: boolean } =
		$props();
	const initial = untrack(() => prefill);
	// A fresh visit to `/` shows a random selectable EV (the app is client-only, so no hydration mismatch).
	const startModels = untrack(() => {
		if (initial?.models?.length) return initial.models;
		const key = deterministic ? catalog.defaultModelKey : catalog.pickRandomModelKey();
		return key ? [key] : [];
	});
	let models = $state([...startModels]);
	let zip = $state(initial?.zip ?? '');
	let radius = $state(initial?.radius ?? DEFAULT_RADIUS);
</script>

<div class="relative flex min-h-dvh flex-col">
	<header
		class="absolute inset-x-0 top-0 z-20 flex h-14 shrink-0 items-center justify-between px-3 md:h-16 md:px-6 lg:px-3"
	>
		<a href="/" class="flex h-11 items-center rounded-md px-1" aria-label="The EVFinder home">
			<Logo onPhoto />
		</a>
		<ThemeToggle
			class="!border-transparent !bg-transparent !text-white drop-shadow-[0_1px_6px_rgb(0_0_0_/_0.55)] hover:!border-white/20 hover:!bg-black/25 hover:!text-white"
		/>
	</header>

	<main id="main" class="flex flex-1 flex-col">
		<HeroShowcase {models}>
			<div
				class="relative z-[2] mx-auto -mt-6 w-full max-w-[1240px] px-3 pb-2 md:mt-0 md:px-6 md:pb-[54px] lg:px-3"
			>
				<SearchConsole
					bind:models
					bind:zip
					bind:radius
					onsubmit={() => goto(resultsHref({ models, zip, radius, view: readStoredView() }))}
				/>
			</div>
		</HeroShowcase>
	</main>

	<SiteFooter overlay />
</div>
