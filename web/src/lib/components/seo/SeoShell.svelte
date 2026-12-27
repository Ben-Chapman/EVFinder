<script lang="ts">
	import type { SeoPageData } from '#lib/seo/types.ts';
	import { plainName } from '#lib/url/codec.ts';
	import Logo from '../ui/Logo.svelte';

	// Crawlable shell baked into prerendered pages (`/`, `/inventory/{make}/{model}`). It renders while the
	// client catalog loads, then the app replaces it. Real headings and real links: this is the content
	// crawlers and AI agents that do not run JavaScript get to read. Head tags are injected by FastAPI.
	let { seo }: { seo: SeoPageData } = $props();
	const catalog = $derived(seo.catalog);
	const focus = $derived(seo.focus);
	const years = (y: number[]) => (y.length > 1 ? `${y[0]}–${y[y.length - 1]}` : String(y[0]));
</script>

<!-- Visually hidden: the markup is for crawlers and screen readers; sighted users keep the blank loading
     surface instead of a flash of text before the app takes over. -->
<div class="min-h-dvh bg-bg" aria-busy="true">
	<div class="sr-only">
		<header class="flex h-14 shrink-0 items-center px-3 md:h-16 md:px-6">
			<a href="/" class="flex h-11 items-center rounded-md px-1" aria-label="The EVFinder home">
				<Logo />
			</a>
		</header>
		<main id="main" class="mx-auto w-full max-w-[1240px] flex-1 px-4 py-6 md:px-6">
			{#if focus}
				<p class="label-micro">{focus.make.name}</p>
				<h1 class="display text-[2.25rem] leading-tight font-bold md:text-[3.5rem]">
					{plainName(focus.model.name)}
				</h1>
				<p class="mt-3 max-w-[60ch] text-ink-2">
					Search new {focus.make.name}
					{plainName(focus.model.name)} inventory at dealers near you. {focus.model.body}, model
					years {years(focus.model.years)}. Enter your ZIP code to see what is in stock, on the way,
					or can be ordered.
				</p>
			{:else}
				<h1 class="display text-[2.25rem] leading-tight font-bold md:text-[3.5rem]">
					Find your new electric vehicle
				</h1>
				<p class="mt-3 max-w-[60ch] text-ink-2">
					The EVFinder searches new electric vehicle inventory at dealers near you across {catalog
						.makes.length} manufacturers for model years {catalog.yearFirst}–{catalog.yearLast}.
					Compare up to five EVs at once.
				</p>
			{/if}
			<nav class="mt-8" aria-label="Electric vehicles by manufacturer">
				<h2 class="display text-[1.25rem] font-semibold">Electric vehicles</h2>
				<ul class="mt-3 grid gap-x-6 gap-y-5 sm:grid-cols-2 lg:grid-cols-3">
					{#each catalog.makes as make (make.slug)}
						<li>
							<p class="label-micro">{make.name}</p>
							<ul class="mt-1">
								{#each make.models as model (model.slug)}
									<li>
										<a
											class="inline-block py-1 underline-offset-2 hover:underline"
											href="/inventory/{make.slug}/{model.slug}"
										>
											{make.name}
											{plainName(model.name)}
										</a>
									</li>
								{/each}
							</ul>
						</li>
					{/each}
				</ul>
			</nav>
		</main>
	</div>
</div>
