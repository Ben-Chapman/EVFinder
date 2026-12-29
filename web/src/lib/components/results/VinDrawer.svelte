<script lang="ts">
	import ChevronLeft from '@lucide/svelte/icons/chevron-left';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import ExternalLink from '@lucide/svelte/icons/external-link';
	import FileText from '@lucide/svelte/icons/file-text';
	import Navigation from '@lucide/svelte/icons/navigation';
	import {
		ApiError,
		cachedVinDetail,
		isAbortError,
		loadVinDetail,
		reportClientError
	} from '#lib/api/client.ts';
	import {
		dealerKindLabel,
		isDirect,
		isHub,
		isLocalVehicle,
		isPdfUrl,
		isVisitableDealer,
		locatedCityLabel,
		safeHttpUrl,
		vehicleDisclaimer,
		vehicleDisclaimerSource
	} from '#lib/api/mappers.ts';
	import {
		DETAIL_LEFT_SECTIONS,
		DETAIL_RIGHT_SECTIONS,
		type DetailItem,
		type DetailSection,
		type MediaVariant,
		type UiVehicle,
		type UiVinDetail
	} from '#lib/api/types.ts';
	import {
		delta,
		miles,
		money,
		phone as formatPhone,
		timestamp,
		updatedAgo
	} from '#lib/format/format.ts';
	import {
		STATUS_LABEL,
		effectivePrice,
		priceDelta,
		useResults,
		type ResultsState
	} from '#lib/state/results.svelte.ts';
	import { SITE_TITLE, makeSlugOf, plainName, vehicleHref } from '#lib/url/codec.ts';
	import { isVin } from '#lib/vin/wmi.ts';
	import Disclaimer from '../ui/Disclaimer.svelte';
	import PaintChip from '../ui/PaintChip.svelte';
	import ShareButton from '../ui/ShareButton.svelte';
	import Sheet from '../ui/Sheet.svelte';
	import VinPlate from '../ui/VinPlate.svelte';
	import Availability from './Availability.svelte';
	import StarButton from './StarButton.svelte';
	import VehicleMedia from './VehicleMedia.svelte';

	// Window Sticker. Opens immediately with the inventory record when launched from
	// a search, then fills in GET /api/v1/vin/{make}/{vin}. In standalone mode, renders from `listing`.
	let {
		vin,
		vehicle = null,
		lookup = { make: null, ref: null },
		standalone = false,
		onclose,
		onclosed
	}: {
		vin: string | null;
		vehicle?: UiVehicle | null;
		lookup?: { make: string | null; ref: string | null };
		standalone?: boolean;
		onclose: () => void;
		onclosed?: () => void;
	} = $props();

	const results: ResultsState | undefined = useResults();

	let view = $state(0);
	let detail = $state.raw<UiVinDetail | null>(null);
	let status = $state<'loading' | 'ready' | 'missing' | 'error'>('loading');
	let errorMessage = $state<string | null>(null);
	let attempt = $state(0);
	let shownVin = $state<string | null>(null);
	let searchRow = $state.raw<UiVehicle | null>(null);

	$effect(() => {
		if (!vin) return;
		shownVin = vin;
		searchRow = vehicle;
		view = 0;
	});

	$effect(() => {
		void attempt;
		if (!vin) return;
		const target = vin;
		const cached = cachedVinDetail(target);
		detail = cached;
		errorMessage = null;
		status = cached ? 'ready' : 'loading';
		if (cached) return;

		const controller = new AbortController();
		let live = true;
		const ask = vehicle ? { make: makeSlugOf(vehicle), ref: vehicle.detailRef } : lookup;

		loadVinDetail(target, { make: ask.make, ref: ask.ref, signal: controller.signal }).then(
			(d) => {
				if (!live) return;
				detail = d;
				status = d ? 'ready' : 'missing';
			},
			(err) => {
				if (!live || isAbortError(err)) return;
				status = 'error';
				errorMessage =
					err instanceof Error && err.message
						? err.message
						: "Couldn't load manufacturer details for this VIN.";
				if (!(err instanceof ApiError && err.code === 'MAKE_DISABLED')) {
					void reportClientError(`VIN detail error (${ask.make ?? 'wmi'}): ${errorMessage}`);
				}
			}
		);
		return () => {
			live = false;
			controller.abort();
		};
	});

	const info = $derived(detail && detail.id === shownVin ? detail : null);
	/** The listing: the search's row, else the detail's own snapshot. */
	const v = $derived(searchRow ?? info?.listing ?? null);
	const direct = $derived(v ? isDirect(v) : false);

	// Gallery: VIN detail media takes precedence over inventory media.
	const views = $derived.by(() => {
		const out: { label: string; url: string; variants?: readonly MediaVariant[] }[] = [];
		if (!v) return out;
		const detailPrimary = info?.media?.primary ?? null;
		const candidates: [string, string | null | undefined, readonly MediaVariant[] | undefined][] = [
			[
				'3/4 front',
				detailPrimary?.url ?? v.media.render,
				detailPrimary?.url ? (detailPrimary.variants ?? undefined) : v.media.renderVariants
			],
			[
				'Profile',
				detailPrimary?.profileUrl ?? v.media.profile,
				detailPrimary?.profileUrl
					? (detailPrimary.profileVariants ?? undefined)
					: v.media.profileVariants
			],
			...(info?.media?.angles ?? []).map((url, idx): [string, string, undefined] => [
				`Angle ${idx + 2}`,
				url,
				undefined
			])
		];
		for (const [label, url, variants] of candidates) {
			if (url && !out.some((o) => o.url === url)) out.push({ label, url, variants });
		}
		return out;
	});

	// Beyond this many photos the indicator pill becomes a compact "n / N" counter (dots would not fit a 320px hero).
	const MAX_DOTS = 4;
	const active = $derived(Math.min(view, Math.max(views.length - 1, 0)));
	// One slide per view; a listing with no media at all still gets a single slide (catalog photo / fallback tier).
	const slides = $derived.by(() => {
		if (!v) return [];
		const vehicle = v;
		if (!views.length) return [{ url: '', vehicle }];
		return views.map((g) => ({
			url: g.url,
			vehicle: {
				...vehicle,
				media: { ...vehicle.media, render: g.url, renderVariants: g.variants }
			}
		}));
	});

	function go(next: number): void {
		const n = views.length;
		if (n > 1) view = ((next % n) + n) % n;
	}

	let swipe: { x: number; y: number } | null = null;
	function onSwipeStart(e: PointerEvent): void {
		if (views.length < 2 || (e.target as Element).closest('button')) return;
		swipe = { x: e.clientX, y: e.clientY };
		// Keep receiving the drag even if it ends outside the photo.
		(e.currentTarget as Element).setPointerCapture?.(e.pointerId);
	}
	function onSwipeEnd(e: PointerEvent): void {
		if (!swipe) return;
		const dx = e.clientX - swipe.x;
		const dy = e.clientY - swipe.y;
		swipe = null;
		(e.currentTarget as Element).releasePointerCapture?.(e.pointerId);
		if (Math.abs(dx) >= 40 && Math.abs(dx) > Math.abs(dy) * 1.5) go(active + (dx < 0 ? 1 : -1));
	}
	function onSliderKey(e: KeyboardEvent): void {
		if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
		if (views.length < 2) return;
		e.preventDefault();
		go(active + (e.key === 'ArrowRight' ? 1 : -1));
	}

	/** Newline-separated option lists (e.g. Audi categories) render one option per line. */
	/** One multi-line item makes the whole section a subheading + list layout (same shape for 1-option categories). */
	const hasOptionLists = (items: DetailItem[]): boolean =>
		items.some((x) => x.value.includes('\n'));
	const optionLines = (value: string): string[] =>
		value
			.split('\n')
			.map((l) => l.trim())
			.filter(Boolean);

	const d = $derived(v ? priceDelta(v) : null);
	const modelMeta = $derived(v ? (results?.metaFor(v.modelKey) ?? null) : null);
	const disclaimer = $derived(v ? vehicleDisclaimer(v, modelMeta) : undefined);
	const disclaimerSource = $derived(v ? vehicleDisclaimerSource(v, modelMeta) : undefined);
	const scopeLabel = $derived(modelMeta?.scopeLabel?.trim() || undefined);

	const rightSections = $derived.by(() => {
		if (!info) return [] as { name: DetailSection; items: DetailItem[] }[];
		return DETAIL_RIGHT_SECTIONS.map((name) => ({
			name,
			items: info.sections[name] ?? []
		})).filter((s) => s.items.length > 0);
	});

	const leftSections = $derived.by(() => {
		if (!info) return [] as { name: DetailSection; items: DetailItem[] }[];
		return DETAIL_LEFT_SECTIONS.filter((name) => name !== 'Dealer')
			.map((name) => ({
				name,
				items: info.sections[name] ?? []
			}))
			.filter((s) => s.items.length > 0);
	});

	const dealer = $derived.by(() => {
		if (!v) return null;
		const dInfo = info?.listing.dealer ?? v.dealer;
		const street = dInfo.address ?? v.dealer.address;
		const city = dInfo.city ?? v.dealer.city;
		const state = dInfo.state ?? v.dealer.state;
		const zip = dInfo.zip ?? v.dealer.zip;
		const site = {
			kind: dInfo.kind ?? v.dealer.kind,
			isSynthetic: Boolean(dInfo.isSynthetic && v.dealer.isSynthetic),
			address: street,
			city,
			state,
			geo: dInfo.geo ?? v.dealer.geo
		};
		// A HUB is a non-public staging site: no address, no Directions, no distance.
		const hub = isHub(site);
		const place = !hub && (isVisitableDealer(site) || !direct);
		const address = place ? [street, city, state, zip].filter(Boolean).join(', ') : '';
		const extraFacts = (info?.sections.Dealer ?? []).filter(
			(it) => !['name', 'address', 'phone', 'website'].includes(it.label.toLowerCase())
		);
		return {
			name: hub ? `${v.make} Direct` : dInfo.name || v.dealer.name,
			heading: hub ? 'Seller' : dealerKindLabel(site, direct),
			hub,
			place,
			located: locatedCityLabel(site),
			street,
			address,
			phone: dInfo.phone ?? v.dealer.phone,
			website: safeHttpUrl(dInfo.websiteUrl ?? v.dealer.websiteUrl),
			precision: dInfo.geo?.precision ?? v.dealer.geo?.precision ?? 'NONE',
			extraFacts
		};
	});

	const mapsHref = $derived(
		dealer && dealer.place && dealer.address
			? `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent([dealer.name, dealer.address].filter(Boolean).join(', '))}`
			: null
	);

	const dealerListingUrl = $derived(
		safeHttpUrl(info?.links.dealerVehiclePage ?? v?.links.dealerVehiclePage)
	);
	const rawOnlineSalesUrl = $derived(safeHttpUrl(info?.links.onlineSales ?? v?.links.onlineSales));
	const onlineSalesUrl = $derived(
		rawOnlineSalesUrl && rawOnlineSalesUrl !== dealerListingUrl ? rawOnlineSalesUrl : null
	);
	const windowStickerUrl = $derived(
		safeHttpUrl(info?.links.windowSticker ?? v?.links.windowSticker)
	);
	const windowStickerIsPdf = $derived(isPdfUrl(windowStickerUrl));

	// Distance is relative to the search's ZIP, so a vehicle-only link shows none.
	const distanceFrom = $derived(
		!standalone && results && v && isLocalVehicle(v, results.query.radius)
			? results.query.zip
			: null
	);
	const capturedAt = $derived.by(() => {
		if (!v) return null;
		const l = results?.loads[v.modelKey];
		return l?.state === 'ready' ? l.response.fetchedAt : (info?.retrievedAt ?? null);
	});
	const title = $derived(
		v ? `${v.modelYear} ${plainName(v.model)} ${v.trim ?? ''}`.trim() : `Vehicle ${shownVin ?? ''}`
	);
	const shareUrl = () => (v ? location.origin + vehicleHref(v) : location.href);

	const hasRightCol = $derived(rightSections.length > 0);
	const hasLeftCol = $derived(leftSections.length > 0 || dealer != null);

	function isStrongPricingRow(label: string): boolean {
		const lower = label.toLowerCase();
		return (
			lower === 'msrp' ||
			lower === 'total msrp' ||
			lower === 'dealer price' ||
			lower === 'direct price'
		);
	}

	function rowTone(label: string, value: string): 'save' | 'markup' | undefined {
		const lower = label.toLowerCase();
		if (lower.includes('savings') || value.startsWith('−') || value.startsWith('-')) return 'save';
		if (lower.includes('markup') || lower.includes('adjustment')) {
			if (value.startsWith('+')) return 'markup';
		}
		return undefined;
	}
</script>

<svelte:head>
	{#if standalone}<title
			>{v
				? `${v.modelYear} ${v.make} ${plainName(v.model)}${v.trim ? ` ${v.trim}` : ''}`
				: `VIN ${shownVin ?? ''}`} · {SITE_TITLE}</title
		>{/if}
</svelte:head>

{#snippet row(
	label: string,
	value: string,
	opts: { strong?: boolean; tone?: 'save' | 'markup' } = {}
)}
	<div class="row {opts.strong ? 'strong' : ''}">
		<span>{label}</span>
		<span
			class="num value {opts.tone === 'save'
				? 'text-savings'
				: opts.tone === 'markup'
					? 'text-markup'
					: ''}"
		>
			{value}
		</span>
	</div>
{/snippet}

{#snippet pending()}
	{#if status === 'error'}
		<div class="loader" role="alert">
			<span>{errorMessage ?? "Couldn't load manufacturer details for this VIN."}</span>
			<button type="button" class="btn-ghost h-11 px-4" onclick={() => attempt++}>Retry</button>
		</div>
	{:else}
		<div class="loader" role="status">
			<span class="spinner" aria-hidden="true"></span>
			Fetching Details for This Vehicle...
		</div>
	{/if}
{/snippet}

<Sheet
	bind:open={() => vin != null, (o) => !o && onclose()}
	{title}
	kicker={v ? `Window sticker · ${v.make}` : 'Window sticker'}
	width="clamp(640px, 60vw, 1200px)"
	{onclosed}
>
	{#snippet actions()}
		{#if v}
			<ShareButton
				url={shareUrl}
				target="vehicle"
				message="Link copied"
				ariaLabel="Share link to this vehicle"
			/>
			<StarButton vehicle={v} />
		{/if}
	{/snippet}

	{#if v}
		<article class="sticker">
			<div class="top">
				<div class="min-w-0">
					<!-- Photo slider: native track + overlaid prev/next and indicator pill. Swipe and Arrow keys work with focus on the photo. -->
					<!-- svelte-ignore a11y_no_noninteractive_element_interactions, a11y_no_noninteractive_tabindex -->
					<div
						class="hero relative"
						role="group"
						aria-roledescription="carousel"
						aria-label="Vehicle photos"
						tabindex={views.length > 1 ? 0 : undefined}
						onkeydown={onSliderKey}
						onpointerdown={onSwipeStart}
						onpointerup={onSwipeEnd}
						onpointercancel={(e) => {
							swipe = null;
							(e.currentTarget as Element).releasePointerCapture?.(e.pointerId);
						}}
					>
						<div class="track" style:transform="translateX(-{active * 100}%)">
							{#each slides as s, i (s.url)}
								<div
									class="slide"
									class:off={i !== active}
									role="group"
									aria-roledescription="slide"
									aria-label="{i + 1} of {slides.length}"
									aria-hidden={i === active ? undefined : 'true'}
									inert={i !== active}
								>
									<VehicleMedia
										vehicle={s.vehicle}
										size="hero"
										eager={views.length <= 6 ||
											i === active ||
											i === (active + 1) % views.length ||
											i === (active - 1 + views.length) % views.length}
									/>
								</div>
							{/each}
						</div>
						<span
							class="absolute top-3 left-3 rounded-full bg-surface/85 px-2.5 py-1 text-[0.6875rem] font-semibold tracking-[0.08em] text-ink uppercase shadow-[inset_0_0_0_1px_var(--line)] backdrop-blur"
						>
							{v.make}
						</span>
						{#if views.length > 1}
							<button
								type="button"
								class="nav nav-prev"
								aria-label="Previous photo"
								onclick={() => go(active - 1)}
							>
								<ChevronLeft size={18} strokeWidth={2.25} aria-hidden="true" />
							</button>
							<button
								type="button"
								class="nav nav-next"
								aria-label="Next photo"
								onclick={() => go(active + 1)}
							>
								<ChevronRight size={18} strokeWidth={2.25} aria-hidden="true" />
							</button>
							<div class="dots" class:compact={views.length > 2}>
								{#if views.length <= MAX_DOTS}
									{#each views as g, i (g.url)}
										<button
											type="button"
											class="dot"
											aria-label="Photo {i + 1} of {views.length}: {g.label}"
											aria-current={active === i ? 'true' : undefined}
											onclick={() => go(i)}
										>
											<span></span>
										</button>
									{/each}
								{/if}
								{#if views.length > 2}
									<span class="count num" class:opt={views.length <= MAX_DOTS} aria-live="polite">
										{active + 1} / {views.length}
									</span>
								{/if}
							</div>
						{/if}
					</div>
				</div>

				<div class="summary">
					<div>
						<div
							class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[0.875rem]"
						>
							<span class="min-w-0 text-ink-2"><Availability vehicle={v} detailed /></span>
							{#if v.upstreamDaysOnLot != null}
								<span class="num text-[0.8125rem] text-ink-3">
									{v.upstreamDaysOnLot} days on lot
								</span>
							{/if}
						</div>
						{#if standalone && info}<p class="num mt-1 text-[0.8125rem] text-ink-3">
								{updatedAgo(info.retrievedAt)}
							</p>{/if}
					</div>

					<div>
						<p class="label-micro">
							{v.pricing.advertised != null ? (direct ? 'Direct price' : 'Dealer price') : 'MSRP'}
						</p>
						<p class="flex items-center gap-1.5">
							<span class="display num text-[2rem] leading-none font-bold">
								{money(effectivePrice(v))}
							</span>
							{#if v.pricing.advertised == null && disclaimer}<Disclaimer
									text={disclaimer}
									source={disclaimerSource}
								/>{/if}
						</p>
						{#if v.pricing.advertised != null}
							<p class="num mt-1.5 text-[0.8125rem] text-ink-2">
								{#if disclaimer}<span class="inline-flex items-center gap-0.5">
										MSRP {money(v.msrp)}<Disclaimer text={disclaimer} source={disclaimerSource} />
									</span>{:else}MSRP {money(v.msrp)}{/if}{#if d}<span
										class={d < 0 ? 'font-semibold text-savings' : 'font-semibold text-markup'}
									>
										{` · ${delta(d)} vs MSRP`}
									</span>{/if}
							</p>
						{/if}
					</div>

					<div class="flex flex-wrap gap-x-6 gap-y-3">
						{#if v.exteriorColor}
							<div class="swatch">
								<PaintChip swatch={v.exteriorSwatch} size={24} />
								<span class="min-w-0">
									<span class="label-micro block">Exterior</span>
									<span class="block text-[0.875rem] leading-snug font-semibold">
										{v.exteriorColor}
									</span>
									{#if v.exteriorSwatch?.finish}<span
											class="block text-[0.6875rem] text-ink-3 capitalize"
										>
											{v.exteriorSwatch.finish}{v.exteriorSwatch.roof ? ' · two-tone' : ''}
										</span>{/if}
								</span>
							</div>
						{/if}
						{#if v.interiorColor}
							<div class="swatch">
								<PaintChip swatch={v.interiorSwatch ? { hex: v.interiorSwatch } : null} size={24} />
								<span class="min-w-0">
									<span class="label-micro block">Interior</span>
									<span class="block text-[0.875rem] leading-snug font-semibold">
										{v.interiorColor}
									</span>
								</span>
							</div>
						{/if}
					</div>

					<VinPlate vin={v.vin} id={v.id} />
				</div>
			</div>

			{#if info}
				<!-- Mobile/tablet (<1024px): single column in fixed section order (Pricing, Performance, Drivetrain & range first).
				     Desktop (>=1024px): two independent columns (left: Options..Dealer; right: Pricing..Drivetrain & range). -->
				<div class="sections" class:single-col={!hasRightCol || !hasLeftCol}>
					{#if hasRightCol}
						<div class="side">
							{#each rightSections as sec (sec.name)}
								<section class="sec" aria-label={sec.name}>
									<h3 class="sec-h">{sec.name}</h3>
									{#each sec.items as it, idx (`${sec.name}-${idx}-${it.label}`)}
										{@render row(it.label, it.value, {
											strong: sec.name === 'Pricing' && isStrongPricingRow(it.label),
											tone: sec.name === 'Pricing' ? rowTone(it.label, it.value) : undefined
										})}
									{/each}
									{#if sec.name === 'Pricing' && disclaimer}
										<p class="note">{disclaimer}</p>
									{/if}
								</section>
							{/each}
						</div>
					{/if}

					{#if hasLeftCol}
						<div class="main">
							{#each leftSections as sec (sec.name)}
								<section class="sec" aria-label={sec.name}>
									<h3 class="sec-h">{sec.name}</h3>
									{#each sec.items as it, idx (`${sec.name}-${idx}-${it.label}`)}
										{#if hasOptionLists(sec.items)}
											{@const lines = optionLines(it.value)}
											<h4 class="sub-h">{it.label}</h4>
											<ul class="opt-list">
												{#each lines as line, li (li)}<li>{line}</li>{/each}
											</ul>
										{:else}
											{@render row(it.label, it.value)}
										{/if}
									{/each}
								</section>
							{/each}

							{#if dealer}
								<section class="sec" aria-labelledby="sec-dealer">
									<h3 id="sec-dealer" class="sec-h">{dealer.heading}</h3>
									<p class="display text-[1.0625rem] leading-snug font-semibold">{dealer.name}</p>
									{#if direct && !dealer.place}
										<p class="text-[0.8125rem] text-ink-2">Direct delivery from manufacturer</p>
										{#if dealer.located}<p class="text-[0.8125rem] text-ink-2">
												{dealer.located}
											</p>{/if}
									{:else if dealer.address}
										<p class="text-[0.8125rem] text-ink-2">
											{dealer.address}{#if !dealer.street && (dealer.precision === 'ZIP' || dealer.precision === 'CITY')}<span
													class="text-warn"
												>
													{dealer.precision === 'ZIP'
														? ' · Approximate location (ZIP area)'
														: ' · Approximate location (city area)'}
												</span>{/if}
										</p>
									{/if}
									{#if (distanceFrom && v.distanceMiles != null) || dealer.phone}
										<p class="num mt-1 text-[0.8125rem] text-ink-3">
											{#if distanceFrom && v.distanceMiles != null}{`${miles(v.distanceMiles)} from ${distanceFrom}`}{#if dealer.phone}{' · '}{/if}{/if}{#if dealer.phone}<a
													class="font-semibold text-ink-2 underline underline-offset-4"
													href="tel:{dealer.phone.replace(/\D/g, '')}"
												>
													{formatPhone(dealer.phone)}
												</a>{/if}
										</p>
									{/if}
									{#if dealer.website}
										<a
											class="mt-1 inline-flex min-h-11 items-center gap-1.5 text-[0.8125rem] font-semibold text-ink-2 underline underline-offset-4 hover:text-ink"
											href={dealer.website}
											target="_blank"
											rel="noopener noreferrer"
										>
											{dealer.website.replace(/^https?:\/\/(www\.)?/, '')}<ExternalLink size={13} />
										</a>
									{/if}
									{#each dealer.extraFacts as f, idx (`dealer-${idx}-${f.label}`)}
										{@render row(f.label, f.value)}
									{/each}
								</section>
							{/if}
						</div>
					{/if}
				</div>
			{:else if status === 'missing'}
				<p class="loader">No additional manufacturer details were returned for this vehicle.</p>
			{:else}
				{@render pending()}
			{/if}

			<p class="source">
				{`From ${v.make}'s public inventory${capturedAt ? ` on ${timestamp(capturedAt)}` : ''}. Status: ${v.availability.label} (${direct && v.availability.status === 'IN_STOCK' ? 'In stock' : STATUS_LABEL[v.availability.status]}).`}
				{#if v.attribution?.sourceLabel}{` Inventory from ${v.attribution.sourceLabel}.`}{/if}
				{#if scopeLabel}{` Scope: ${scopeLabel}.`}{/if}
				{#if !standalone && modelMeta?.warnings.some((w) => w.code === 'UPSTREAM_WINDOW_CAP' || w.code === 'PAGE_CAP')}{direct
						? ' Results limited to the first vehicles returned per search.'
						: ' Results limited to the nearest vehicles per search.'}{/if}
			</p>
		</article>
	{:else if shownVin}
		<!-- Standalone vehicle-only link (or an in-search vehicle that left the results). -->
		<div class="lookup">
			<VinPlate vin={isVin(shownVin) ? shownVin : null} id={shownVin} />
			{#if status === 'missing'}
				<div class="gone" role="alert">
					<p class="display text-[1.375rem] leading-tight font-semibold">
						{standalone
							? 'This vehicle is no longer listed'
							: 'This vehicle is no longer in the results'}
					</p>
					<p class="mt-1 text-ink-3">It may have sold, or the dealer removed the listing.</p>
					{#if standalone}
						<a
							href="/"
							class="btn-volt mt-4 h-11 px-5"
							onclick={(e) => {
								e.preventDefault();
								onclose();
							}}
						>
							Start a search
						</a>
					{/if}
				</div>
			{:else}
				{@render pending()}
			{/if}
		</div>
	{/if}

	{#snippet footer()}
		{#if v && (dealerListingUrl || onlineSalesUrl || windowStickerUrl || mapsHref)}
			<div class="flex flex-wrap gap-2">
				{#if dealerListingUrl}
					<a
						class="btn-volt h-12 flex-1 px-3 text-[0.9375rem] tracking-[0.04em]"
						href={dealerListingUrl}
						target="_blank"
						rel="noopener noreferrer"
					>
						Dealer listing <ExternalLink size={16} />
					</a>
				{/if}
				{#if onlineSalesUrl}
					<a
						class="{dealerListingUrl ? 'btn-ghost' : 'btn-volt'} h-12 flex-1 px-4"
						href={onlineSalesUrl}
						target="_blank"
						rel="noopener noreferrer"
					>
						Online purchase <ExternalLink size={16} />
					</a>
				{/if}
				{#if windowStickerUrl}
					<a
						class="btn-ghost h-12 flex-1 px-4"
						href={windowStickerUrl}
						target="_blank"
						rel="noopener noreferrer"
					>
						<FileText size={16} />
						{windowStickerIsPdf ? 'Window sticker (PDF)' : 'Window sticker'}
					</a>
				{/if}
				{#if mapsHref}
					<a
						class="btn-ghost h-12 flex-1 px-4 {dealerListingUrl ||
						onlineSalesUrl ||
						windowStickerUrl
							? ''
							: 'basis-full'}"
						href={mapsHref}
						target="_blank"
						rel="noopener noreferrer"
					>
						<Navigation size={16} /> Directions
					</a>
				{/if}
			</div>
		{/if}
	{/snippet}
</Sheet>

<style>
	/* Open Monroney layout: no boxes, 1px rules between sections; one column on phones, two from 700px. */
	.sticker {
		container-type: inline-size;
		min-width: 0;
		padding-bottom: 16px;
		overflow-wrap: anywhere;
	}
	.top {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
	}
	.hero {
		overflow: hidden;
		touch-action: pan-y;
		user-select: none;
	}
	.hero :global(img) {
		-webkit-user-drag: none;
	}
	.hero:focus-visible {
		outline-offset: -3px;
	}
	.track {
		display: flex;
		transition: transform 280ms cubic-bezier(0.32, 0.72, 0, 1);
	}
	.slide {
		flex: 0 0 100%;
		min-width: 0;
	}
	/* Off-screen slides leave the render tree once the slide-out finishes (no hidden geometry, no tab stops). */
	.slide.off {
		visibility: hidden;
		transition: visibility 0s 280ms;
	}
	/* Frosted dark controls stay legible over both bright studio plinths and photos. */
	.nav {
		position: absolute;
		top: 50%;
		display: grid;
		place-items: center;
		width: 34px;
		height: 34px;
		translate: 0 -50%;
		border-radius: 999px;
		background: rgb(8 10 14 / 0.54);
		box-shadow:
			inset 0 0 0 1px rgb(255 255 255 / 0.18),
			0 1px 4px rgb(0 0 0 / 0.22);
		color: #fff;
		backdrop-filter: blur(4px);
		transition:
			background-color 150ms,
			transform 150ms;
	}
	.nav:focus-visible {
		background: rgb(8 10 14 / 0.82);
	}
	@media (hover: hover) {
		.hero:hover .nav,
		.nav:hover {
			background: rgb(8 10 14 / 0.82);
		}
	}
	.nav:active {
		background: rgb(8 10 14 / 0.82);
		transform: scale(0.95);
	}
	.nav-prev {
		left: 10px;
	}
	.nav-next {
		right: 10px;
	}
	/* Centered between the "Representative photo" label (left) and the paint chip (right). */
	.dots {
		position: absolute;
		bottom: 10px;
		left: 50%;
		display: flex;
		align-items: center;
		max-width: calc(100% - 200px);
		padding: 3px 8px;
		translate: -50% 0;
		border-radius: 999px;
		background: rgb(8 10 14 / 0.68);
		box-shadow: inset 0 0 0 1px rgb(255 255 255 / 0.14);
		backdrop-filter: blur(4px);
	}
	/* 3-4 photos show dots on wider screens and fall back to the counter on narrow phones. */
	.count.opt {
		display: none;
	}
	@media (max-width: 420px) {
		.dots.compact .dot {
			display: none;
		}
		.count.opt {
			display: inline-block;
		}
	}
	.count {
		padding: 0 8px;
		height: 24px;
		line-height: 24px;
		font-size: 0.75rem;
		font-weight: 600;
		color: #fff;
		white-space: nowrap;
	}
	.dot {
		display: grid;
		place-items: center;
		min-width: 24px;
		height: 26px;
		padding: 0 4px;
	}
	.dot span {
		display: block;
		width: 7px;
		height: 7px;
		border-radius: 999px;
		background: rgb(255 255 255 / 0.68);
		transition:
			width 200ms,
			background-color 200ms;
	}
	.dot:hover span {
		background: rgb(255 255 255 / 0.8);
	}
	.dot[aria-current='true'] span {
		width: 20px;
		background: #fff;
	}
	@media (pointer: coarse) {
		.nav {
			width: 44px;
			height: 44px;
		}
		.dot {
			min-width: 28px;
			height: 30px;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.track,
		.slide.off,
		.dot span,
		.nav {
			transition: none;
		}
	}
	.summary {
		display: grid;
		gap: 16px;
		align-content: start;
		min-width: 0;
		padding: 14px 16px 0;
	}
	.swatch {
		display: flex;
		align-items: center;
		gap: 10px;
		min-width: 0;
	}
	/* Container padding (not a first-child margin) so both columns' first rules line up. */
	.sections {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		padding: 18px 16px 0;
	}
	.sec {
		padding: 14px 0 16px;
		border-top: 1px solid var(--line);
	}
	.sec-h {
		margin-bottom: 8px;
		font-family: var(--font-display);
		font-size: 0.875rem;
		font-weight: 700;
		letter-spacing: 0.1em;
		text-transform: uppercase;
	}
	/* Ledger row: label flush left, value flush right; long values wrap cleanly without overflow. */
	.row {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		justify-content: space-between;
		column-gap: 16px;
		padding: 4px 0;
		font-size: 0.875rem;
		color: var(--ink-2);
	}
	.row .value {
		margin-left: auto;
		text-align: right;
	}
	/* Option categories with several lines (e.g. Audi): subheading, then one option per line, flush left. */
	.sub-h {
		margin: 12px 0 4px;
		font-size: 0.8125rem;
		font-weight: 700;
		color: var(--ink);
	}
	.sec-h + .sub-h {
		margin-top: 0;
	}
	.opt-list {
		display: grid;
		gap: 3px;
		margin: 0 0 6px;
		padding: 0;
		list-style: none;
		font-size: 0.875rem;
		line-height: 1.4;
		color: var(--ink-2);
	}
	.opt-list li {
		position: relative;
		padding-left: 14px;
	}
	.opt-list li::before {
		content: '';
		position: absolute;
		left: 2px;
		top: 0.58em;
		width: 4px;
		height: 4px;
		border-radius: 999px;
		background: var(--ink-3);
	}
	.row.strong {
		margin-top: 4px;
		padding-top: 8px;
		border-top: 1px solid var(--line);
		color: var(--ink);
		font-weight: 700;
	}
	.row.strong + .row.strong {
		margin-top: 0;
		padding-top: 4px;
		border-top: 0;
	}
	.note {
		margin-top: 8px;
		font-size: 0.75rem;
		line-height: 1.4;
		color: var(--ink-3);
	}
	.loader {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 10px;
		margin: 18px 16px 0;
		padding: 14px 0;
		border-top: 1px solid var(--line);
		font-size: 0.875rem;
		color: var(--ink-2);
	}
	.lookup {
		padding: 16px 16px 24px;
	}
	.lookup .loader {
		margin: 12px 0 0;
	}
	.gone {
		margin-top: 12px;
		padding-top: 18px;
		border-top: 1px solid var(--line);
	}
	.spinner {
		width: 16px;
		height: 16px;
		border-radius: 99px;
		border: 2px solid var(--line-strong);
		border-top-color: var(--volt-ink);
		animation: spin 0.8s linear infinite;
	}
	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.spinner {
			animation-duration: 2.4s;
		}
	}
	.source {
		margin: 8px 16px 0;
		padding-top: 12px;
		border-top: 1px solid var(--line);
		font-size: 0.6875rem;
		line-height: 1.5;
		color: var(--ink-3);
	}
	@container (min-width: 700px) {
		.top {
			grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
			gap: 28px;
			padding: 20px 24px 0;
		}
		.hero {
			border-radius: 10px;
		}
		.summary {
			padding: 0;
		}
		/* Same sides as the top row: descriptive left, money and numbers right. */
		.sections:not(.single-col) {
			grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
			grid-template-areas: 'main side';
			align-items: start;
			column-gap: 40px;
			padding: 22px 24px 0;
		}
		.sections.single-col {
			padding: 22px 24px 0;
		}
		.side {
			grid-area: side;
		}
		.main {
			grid-area: main;
		}
		.loader {
			margin: 22px 24px 0;
		}
		.source {
			margin: 8px 24px 0;
		}
	}
	@media (min-width: 768px) {
		.lookup {
			padding: 20px 24px 28px;
		}
	}
</style>
