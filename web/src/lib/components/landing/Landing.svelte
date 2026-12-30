<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { phoneLandscape, readStoredView, wide } from '#lib/state/ui.svelte.ts';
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
	let consoleHeight = $state(0);
</script>

<div
	class="landing-shell relative flex min-h-dvh flex-col"
	data-phone-landscape={phoneLandscape.current ? '' : undefined}
>
	<header
		class="landing-header absolute inset-x-0 top-0 z-20 flex h-14 shrink-0 items-center justify-between px-3 md:h-16 md:px-6 lg:px-3"
	>
		<a href="/" class="flex h-11 items-center rounded-md px-1" aria-label="The EVFinder home">
			<Logo onPhoto />
		</a>
		<ThemeToggle onPhoto />
	</header>

	<main id="main" class="flex flex-1 flex-col">
		<HeroShowcase {models} consoleClear={wide.current ? consoleHeight : 0}>
			<div
				bind:clientHeight={consoleHeight}
				class="landing-console relative z-[2] mx-auto -mt-6 w-full max-w-[1240px] px-3 pb-2 md:mt-0 md:px-6 md:pb-[54px] lg:px-3"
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

	<SiteFooter overlay={models.length <= 1 || wide.current} />
</div>

<style>
	/* Phone landscape (667x375, 844x390, 932x430) and multi-vehicle tablet portrait (< 1024px):
	   overlap the hero stage bottom cleanly above the grounded footer instead of reserving space
	   for a desktop overlay footer. Mirror via data-phone-landscape so static Percy Cloud captures
	   preserve the landscape branch. */
	.landing-shell[data-phone-landscape] .landing-header {
		height: 3.5rem;
	}
	.landing-shell[data-phone-landscape] .landing-console {
		margin-top: -1.5rem;
		padding-bottom: 0.5rem;
	}
	@media (max-width: 1023px) {
		.landing-shell:has(:global(.stage[data-multi])) .landing-console {
			margin-top: -1.5rem;
			padding-bottom: 0.5rem;
		}
	}
	@media (min-width: 768px) and (max-width: 1023px) {
		.landing-shell:not([data-phone-landscape]):has(:global(.stage[data-multi])) .landing-console {
			padding-bottom: 0.75rem;
		}
	}
	@media (orientation: landscape) and (max-height: 500px) {
		.landing-header {
			height: 3.5rem;
		}
		.landing-console {
			margin-top: -1.5rem;
			padding-bottom: 0.5rem;
		}
	}
</style>
