<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { DEFAULT_MODELS, DEFAULT_RADIUS, DEFAULT_ZIP } from '#lib/catalog.ts';
	import { resultsHref, type SearchQuery } from '#lib/search-url.ts';
	import Logo from '../ui/Logo.svelte';
	import PrototypeBar from '../ui/PrototypeBar.svelte';
	import SiteFooter from '../ui/SiteFooter.svelte';
	import ThemeToggle from '../ui/ThemeToggle.svelte';
	import HeroShowcase from './HeroShowcase.svelte';
	import SearchConsole from './SearchConsole.svelte';

	// Minimal showroom landing: logo, theme, editorial stage with the 3-field search docked on it. Also the
	// backdrop of a vehicle-only share link's Window Sticker, and the form of a search link that can't run as
	// given (`prefill`: the link's values, which the form shows with their validation state).
	// Prototype default is pre-populated (IONIQ 5 · 90210 · 25 mi) so Search is one click.
	let { prefill }: { prefill?: Pick<SearchQuery, 'models' | 'zip' | 'radius'> } = $props();
	const initial = untrack(() => prefill);
	let models = $state([...(initial?.models ?? DEFAULT_MODELS)]);
	let zip = $state(initial?.zip ?? DEFAULT_ZIP);
	let radius = $state(initial?.radius ?? DEFAULT_RADIUS);
</script>

<div class="flex min-h-dvh flex-col">
	<PrototypeBar />
	<header class="relative z-10 flex h-14 shrink-0 items-center justify-between px-3 md:h-16 md:px-6">
		<a href="/" class="flex h-11 items-center rounded-md px-1" aria-label="The EVFinder home">
			<Logo />
		</a>
		<ThemeToggle />
	</header>

	<main id="main" class="flex flex-1 flex-col">
		<HeroShowcase {models}>
			<div class="relative mx-auto -mt-10 w-full max-w-[1240px] px-3 pb-4 md:mt-0 md:px-6 md:pb-7">
				<SearchConsole bind:models bind:zip bind:radius onsubmit={() => goto(resultsHref({ models, zip, radius }))} />
			</div>
		</HeroShowcase>
	</main>

	<SiteFooter />
</div>
