<script lang="ts">
	import { onMount } from 'svelte';
	import { afterNavigate } from '$app/navigation';
	import ArrowLeft from '@lucide/svelte/icons/arrow-left';
	import Logo from '#lib/components/ui/Logo.svelte';
	import SiteFooter from '#lib/components/ui/SiteFooter.svelte';
	import ThemeToggle from '#lib/components/ui/ThemeToggle.svelte';
	import { setMetaDescription, setPageTitle } from '#lib/seo/head.ts';
	import { BRAND_NAME, SITE_TITLE, plainName } from '#lib/url/codec.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
	const catalog = $derived(data.modelsCatalog);

	let body = $state('All');
	let interactive = $state(false);
	onMount(() => (interactive = true));

	const makeCount = $derived(catalog.makes.length);
	const modelCount = $derived(catalog.makes.reduce((n, m) => n + m.models.length, 0));
	const shortYearLast = $derived(String(catalog.yearLast).slice(-2));
	const bodies = $derived.by(() => {
		const counts = new Map<string, number>();
		for (const make of catalog.makes) {
			for (const model of make.models) counts.set(model.body, (counts.get(model.body) ?? 0) + 1);
		}
		return [...counts]
			.map(([label, count]) => ({ body: label, count }))
			.sort((a, b) => b.count - a.count || a.body.localeCompare(b.body));
	});
	const rows = $derived(
		catalog.makes.map((make) => ({
			...make,
			shown: make.models.filter((m) => body === 'All' || m.body === body)
		}))
	);

	// FastAPI injects initial <title> and <meta name="description"> server-side; sync on client navigation.
	afterNavigate(({ from }) => {
		if (!from) return;
		setPageTitle(`Supported Electric Vehicles | ${SITE_TITLE}`);
		setMetaDescription(
			`Browse all ${modelCount} new electric vehicles across ${makeCount} manufacturers searchable on ${BRAND_NAME} for model years ${catalog.yearFirst}–${catalog.yearLast}.`
		);
	});
</script>

<div class="flex min-h-dvh flex-col bg-bg">
	<header
		class="relative z-10 flex h-14 shrink-0 items-center justify-between border-b border-line px-3 md:h-16 md:px-6 lg:px-3"
	>
		<div class="mx-auto flex w-full max-w-[1240px] items-center justify-between">
			<a href="/" class="flex h-11 items-center rounded-md px-1" aria-label="The EVFinder home">
				<Logo />
			</a>
			<ThemeToggle />
		</div>
	</header>

	<main id="main" class="mx-auto w-full max-w-[1240px] flex-1 px-4 md:px-6 lg:px-3">
		<section
			class="pt-8 pb-10 md:pt-12 md:pb-12 lg:grid lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] lg:items-end lg:gap-12"
			aria-labelledby="models-title"
		>
			<div>
				<p class="label-micro text-volt-ink">
					Supported catalog · {catalog.yearFirst}–{catalog.yearLast}
				</p>
				<h1
					id="models-title"
					class="display mt-2 text-[clamp(1.75rem,3.4vw,2.5rem)] leading-[1.06] font-bold text-ink"
				>
					Supported electric vehicles
				</h1>
				<p class="mt-3 max-w-[58ch] text-[1rem] leading-relaxed text-ink-2">
					{BRAND_NAME} searches live dealer inventory across {makeCount} manufacturers and {modelCount}
					electric vehicles for model years {catalog.yearFirst}–{catalog.yearLast}. Choose any EV
					below to check local availability or compare up to five models in a single search.
				</p>
				<p class="mt-4">
					<a
						href="/"
						class="inline-flex min-h-11 items-center gap-1.5 text-[0.9375rem] font-semibold text-ink underline decoration-line-strong underline-offset-4 hover:decoration-volt-ink"
					>
						<ArrowLeft size={16} class="shrink-0" aria-hidden="true" />
						<span>Back to search</span>
					</a>
				</p>
			</div>

			<div class="mt-8 lg:mt-0">
				<dl class="grid grid-cols-3 gap-2 sm:gap-3">
					{#each [{ value: String(makeCount), label: 'Makes' }, { value: String(modelCount), label: 'EV Models' }, { value: `${catalog.yearFirst}–${shortYearLast}`, label: 'Model Years' }] as plate (plate.label)}
						<div
							class="flex flex-col gap-1.5 rounded-[10px] border border-line bg-surface px-2.5 py-3.5 sm:px-3.5 md:px-4 md:py-4"
						>
							<dt class="label-micro order-2">{plate.label}</dt>
							<dd
								class="display num order-1 text-[clamp(1.125rem,4.5vw,1.375rem)] leading-none font-bold whitespace-nowrap text-ink sm:text-[1.75rem] md:text-[2rem]"
							>
								{plate.value}
							</dd>
						</div>
					{/each}
				</dl>
				<p class="mt-3 text-[0.8125rem] leading-snug text-ink-3">
					Live inventory &amp; window stickers · Filter by trim, color &amp; price · No account
					required
				</p>
			</div>
		</section>

		<section class="pb-14 md:pb-20" aria-labelledby="browse-title">
			<div class="rule-ticks mb-8 md:mb-10" aria-hidden="true"></div>

			<div class="flex flex-col gap-4 xl:flex-row xl:items-end xl:justify-between xl:gap-8">
				<div class="min-w-0">
					<p class="label-micro">Direct model links</p>
					<h2
						id="browse-title"
						class="display mt-1 text-[1.5rem] leading-tight font-semibold text-ink md:text-[1.75rem]"
					>
						Browse electric vehicles by manufacturer
					</h2>
				</div>
				<div class="min-h-11 min-w-0">
					{#if interactive}
						<div
							class="flex flex-wrap gap-1.5 sm:gap-2"
							role="group"
							aria-label="Filter by body style"
						>
							{#each [{ value: 'All', count: modelCount }, ...bodies.map( (b) => ({ value: b.body, count: b.count }) )] as chip (chip.value)}
								<button
									type="button"
									class="chip-toggle shrink-0"
									aria-pressed={body === chip.value}
									onclick={() => (body = chip.value)}
								>
									{chip.value}
									<span class="num text-ink-3">{chip.count}</span>
								</button>
							{/each}
						</div>
					{/if}
				</div>
			</div>

			<nav
				aria-label="Electric vehicles by manufacturer"
				class="mt-5 overflow-hidden rounded-[12px] border border-line bg-surface"
			>
				<ul class="divide-y divide-line">
					{#each rows as make (make.slug)}
						{#if make.shown.length > 0}
							<li
								id="make-{make.slug}"
								class="scroll-mt-4 px-4 py-4 md:grid md:grid-cols-[176px_minmax(0,1fr)] md:items-baseline md:gap-x-6 md:px-6 lg:grid-cols-[210px_minmax(0,1fr)]"
							>
								<div class="flex items-baseline justify-between gap-3 md:block">
									<h3 class="display text-[1.25rem] leading-tight font-semibold text-ink">
										{make.name}
									</h3>
									<p class="label-micro num md:mt-0.5">
										{make.shown.length}
										{make.shown.length === 1 ? 'model' : 'models'}
									</p>
								</div>
								<ul class="mt-3 flex flex-wrap gap-2 md:mt-0">
									{#each make.shown as model (model.slug)}
										<li>
											<a
												href="/inventory/{make.slug}/{model.slug}"
												aria-label="{make.name} {plainName(model.name)} inventory"
												class="flex min-h-11 min-w-11 items-center justify-center rounded-[7px] border border-line bg-surface-2 px-3 py-2 text-[0.875rem] font-medium text-ink transition-colors hover:border-volt-ink hover:bg-volt-soft md:px-3.5 md:text-[0.9375rem]"
											>
												{plainName(model.name)}
											</a>
										</li>
									{/each}
								</ul>
							</li>
						{/if}
					{/each}
				</ul>
			</nav>
		</section>
	</main>

	<SiteFooter />
</div>
