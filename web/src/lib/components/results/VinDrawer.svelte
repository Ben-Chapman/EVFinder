<script lang="ts">
	import ExternalLink from '@lucide/svelte/icons/external-link';
	import FileText from '@lucide/svelte/icons/file-text';
	import Navigation from '@lucide/svelte/icons/navigation';
	import { BY_KEY, plainName } from '#lib/catalog.ts';
	import { date, delta, miles, money, timestamp, updatedAgo } from '#lib/format.ts';
	import { STATUS_LABEL, effectivePrice, priceDelta, useResults, type ResultsState } from '#lib/results.svelte.ts';
	import { makeSlug, vehicleHref } from '#lib/search-url.ts';
	import type { DetailStat, Vehicle, VinDetail } from '#lib/types.ts';
	import { cachedVinDetail, loadVinDetail } from '#lib/vin-detail.ts';
	import Disclaimer from '../ui/Disclaimer.svelte';
	import PaintChip from '../ui/PaintChip.svelte';
	import ShareButton from '../ui/ShareButton.svelte';
	import Sheet from '../ui/Sheet.svelte';
	import VinPlate from '../ui/VinPlate.svelte';
	import Availability from './Availability.svelte';
	import StarButton from './StarButton.svelte';
	import VehicleMedia from './VehicleMedia.svelte';

	// Window Sticker. From a search it opens at once with the listing row (image, paint, VIN, price), then
	// fetches the VIN's manufacturer detail (DET-001). From a vehicle-only link (`standalone`, URL-008) it has
	// only the VIN until that detail, which carries its own listing snapshot, arrives. Sections render only
	// when the make returns them.
	let {
		vin,
		vehicle = null,
		lookup = { make: null, ref: null },
		standalone = false,
		onclose,
		onclosed
	}: {
		/** VIN on the sticker; null closes it. */
		vin: string | null;
		/** The search's listing row, when there is one. */
		vehicle?: Vehicle | null;
		/** Without a row: the make to ask (otherwise the VIN's WMI candidates) and its detail reference. */
		lookup?: { make: string | null; ref: string | null };
		/** Opened from a vehicle-only link: no search behind it, so no distance line and no Comparator bar. */
		standalone?: boolean;
		onclose: () => void;
		/** After the closing animation. */
		onclosed?: () => void;
	} = $props();

	// Absent on a vehicle-only link, which renders over the landing page with no search.
	const results: ResultsState | undefined = useResults();

	let view = $state(0);
	let detail = $state.raw<VinDetail | null>(null);
	let status = $state<'loading' | 'ready' | 'missing' | 'error'>('loading');
	let attempt = $state(0);
	// The last VIN and row stay on screen while the sheet animates closed.
	let shownVin = $state<string | null>(null);
	let searchRow = $state.raw<Vehicle | null>(null);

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
		// Read the cache into a local: reading `detail` here would make this effect re-run on its own write.
		const cached = cachedVinDetail(target);
		detail = cached;
		status = cached ? 'ready' : 'loading';
		if (cached) return;
		let live = true;
		const ask = vehicle ? { make: makeSlug(vehicle), ref: vehicle.detailRef } : lookup;
		loadVinDetail(target, ask).then(
			(d) => {
				if (!live) return;
				detail = d;
				status = d ? 'ready' : 'missing';
			},
			() => {
				if (live) status = 'error';
			}
		);
		return () => {
			live = false;
		};
	});

	const info = $derived(detail && detail.vin === shownVin ? detail : null);
	/** The listing: the search's row, else the detail's own snapshot. */
	const v = $derived(searchRow ?? info?.listing ?? null);

	// Gallery: the listing's own studio render, then every extra angle the VIN detail returns.
	const views = $derived.by(() => {
		const out: { label: string; url: string; interior: boolean }[] = [];
		if (!v || v.media.kind !== 'studio') return out;
		const candidates: [string, string | null | undefined, boolean][] = [
			['3/4 front', v.media.render, false],
			...(info?.media?.exterior ?? []).map((x): [string, string, boolean] => [x.label, x.url, false]),
			['Profile', v.media.profile, false],
			['Interior', v.media.interior, true],
			...(info?.media?.interior ?? []).map((x): [string, string, boolean] => [x.label, x.url, true])
		];
		for (const [label, url, interior] of candidates) {
			if (url && !out.some((o) => o.url === url)) out.push({ label, url, interior });
		}
		return out;
	});
	const current = $derived(views[view] ?? null);
	const heroVehicle = $derived(v && current && !current.interior ? { ...v, media: { ...v.media, render: current.url } } : v);

	const d = $derived(v ? priceDelta(v) : null);
	const p = $derived(info?.pricing);
	const disclaimer = $derived(v?.attribution?.disclaimer ?? (v ? results?.metaFor(v.modelKey)?.disclaimer : undefined));
	// Right column: performance, then drivetrain with range, efficiency, battery and charging.
	const performance = $derived(info?.stats?.filter((s) => s.kind === 'performance') ?? []);
	const driveRange = $derived.by((): DetailStat[] => {
		if (!v || !info) return [];
		const range = info.stats?.filter((s) => s.kind === 'range') ?? [];
		return v.drivetrain === 'UNKNOWN' ? range : [{ kind: 'range', label: 'Drivetrain', value: v.drivetrain, sub: v.drivetrainLabel ?? undefined }, ...range];
	});
	const dealer = $derived.by(() => {
		if (!v) return null;
		const x = info?.dealer;
		const street = x?.address ?? v.dealer.address;
		return {
			street,
			address: [street, x?.city ?? v.dealer.city, x?.state ?? v.dealer.state, x?.zip ?? v.dealer.zip].filter(Boolean).join(', '),
			phone: x?.phone ?? v.dealer.phone,
			website: x?.websiteUrl ?? v.dealer.websiteUrl,
			facts: x?.facts ?? []
		};
	});
	const mapsHref = $derived(
		v && dealer ? `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent([v.dealer.name, dealer.address].filter(Boolean).join(', '))}` : ''
	);
	// Distance is relative to the search's ZIP, so a vehicle-only link shows none.
	const distanceFrom = $derived(!standalone && results ? results.query.zip : null);
	const capturedAt = $derived.by(() => {
		if (!v) return null;
		const l = results?.loads[v.modelKey];
		return l?.state === 'ready' ? l.response.generatedAt : (info?.snapshot.retrievedAt ?? null);
	});
	const title = $derived(v ? `${v.modelYear} ${plainName(v.model)} ${v.trim ?? ''}`.trim() : `VIN ${shownVin ?? ''}`);
	const shareUrl = () => (v ? location.origin + vehicleHref(v) : location.href);
</script>

<svelte:head>
	{#if standalone}<title>{v ? `${v.modelYear} ${v.make} ${plainName(v.model)}${v.trim ? ` ${v.trim}` : ''}` : `VIN ${shownVin ?? ''}`} · The EVFinder</title>{/if}
</svelte:head>

{#snippet row(label: string, value: string, opts: { strong?: boolean; sub?: boolean; code?: string | null; tone?: 'save' | 'markup' } = {})}
	<div class="row {opts.sub ? 'sub' : ''} {opts.strong ? 'strong' : ''}">
		<span>{label}{#if opts.code}<span class="code">{opts.code}</span>{/if}</span>
		<span class="num value {opts.tone === 'save' ? 'text-savings' : opts.tone === 'markup' ? 'text-markup' : ''}">{value}</span>
	</div>
{/snippet}

{#snippet statGrid(list: DetailStat[])}
	<dl class="stats">
		{#each list as s (s.label)}
			<div>
				<dt class="label-micro">{s.label}</dt>
				<dd><b class="display num">{s.value}</b>{#if s.unit}<small>{` ${s.unit}`}</small>{/if}</dd>
				{#if s.sub}<dd class="stat-sub num">{s.sub}</dd>{/if}
			</div>
		{/each}
	</dl>
{/snippet}

{#snippet pending()}
	{#if status === 'error'}
		<div class="loader" role="alert">
			<span>Couldn't load manufacturer details for this VIN.</span>
			<button type="button" class="btn-ghost h-11 px-4" onclick={() => attempt++}>Try again</button>
		</div>
	{:else}
		<div class="loader" role="status">
			<span class="spinner" aria-hidden="true"></span>
			Fetching manufacturer VIN details…
		</div>
	{/if}
{/snippet}

<Sheet
	bind:open={() => vin != null, (o) => !o && onclose()}
	{title}
	kicker={v ? `Window sticker · ${v.make}` : 'Window sticker'}
	width="clamp(600px, 60vw, 1280px)"
	{onclosed}
>
	{#snippet actions()}
		{#if v}
			<ShareButton url={shareUrl} message="Vehicle link copied to clipboard" ariaLabel="Share link to this vehicle" />
			<StarButton vehicle={v} />
		{/if}
	{/snippet}

	{#if v}
		<article class="sticker">
			<div class="top">
				<div class="min-w-0">
					<div class="hero relative">
						{#if current?.interior}
							<img src={current.url} alt="Interior of {v.modelYear} {v.make} {v.model}" class="aspect-[16/10] w-full object-cover" />
						{:else if heroVehicle}
							<VehicleMedia vehicle={heroVehicle} size="hero" eager />
						{/if}
						<span class="absolute top-3 left-3 rounded-full bg-surface/85 px-2.5 py-1 text-[0.6875rem] font-semibold tracking-[0.08em] text-ink uppercase shadow-[inset_0_0_0_1px_var(--line)] backdrop-blur">
							{v.make}
						</span>
					</div>
					{#if views.length > 1}
						<div class="gallery flex flex-wrap gap-1.5" role="group" aria-label="Image angle">
							{#each views as g, i (g.url)}
								<button type="button" class="chip-toggle" aria-pressed={view === i} onclick={() => (view = i)}>{g.label}</button>
							{/each}
						</div>
					{/if}
				</div>

				<div class="summary">
					<div>
						<div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[0.875rem]">
							<span class="min-w-0 text-ink-2"><Availability vehicle={v} detailed /></span>
							{#if v.upstreamDaysOnLot != null || v.listedAt}
								<span class="num text-[0.8125rem] text-ink-3">{v.upstreamDaysOnLot != null ? `${v.upstreamDaysOnLot} days on lot` : `Listed ${date(v.listedAt)}`}</span>
							{/if}
						</div>
						{#if standalone && info}<p class="num mt-1 text-[0.8125rem] text-ink-3">{updatedAgo(info.snapshot.retrievedAt)}</p>{/if}
					</div>

					<div>
						<p class="label-micro">{v.pricing.advertised != null ? 'Dealer price' : 'MSRP'}</p>
						<p class="flex items-center gap-1.5">
							<span class="display num text-[2rem] leading-none font-bold">{money(effectivePrice(v))}</span>
							{#if v.pricing.advertised == null && disclaimer}<Disclaimer text={disclaimer} />{/if}
						</p>
						{#if v.pricing.advertised != null}
							<p class="num mt-1.5 text-[0.8125rem] text-ink-2">
								MSRP {money(v.msrp)}{#if d}<span class={d < 0 ? 'font-semibold text-savings' : 'font-semibold text-markup'}>{` · ${delta(d)} vs MSRP`}</span>{/if}
							</p>
						{/if}
					</div>

					<div class="flex flex-wrap gap-x-6 gap-y-3">
						<div class="swatch">
							<PaintChip swatch={v.exteriorSwatch} size={24} />
							<span class="min-w-0">
								<span class="label-micro block">Exterior</span>
								<span class="block text-[0.875rem] leading-snug font-semibold">{v.exteriorColor ?? 'Not listed'}</span>
								{#if v.exteriorSwatch}<span class="block text-[0.6875rem] text-ink-3 capitalize">{v.exteriorSwatch.finish}{v.exteriorSwatch.roof ? ' · two-tone' : ''}</span>{/if}
							</span>
						</div>
						{#if v.interiorColor}
							<div class="swatch">
								<PaintChip swatch={v.interiorSwatch ? { hex: v.interiorSwatch } : null} size={24} />
								<span class="min-w-0">
									<span class="label-micro block">Interior</span>
									<span class="block text-[0.875rem] leading-snug font-semibold">{v.interiorColor}</span>
								</span>
							</div>
						{/if}
					</div>

					<VinPlate vin={v.vin} />
				</div>
			</div>

			{#if info}
				<!-- Phones read top to bottom: money and performance first. Wide stickers put them in the right
				     column and the descriptive sections (packages, codes, logistics, specs, dealer) on the left. -->
				<div class="sections">
					<div class="side">
						{#if p && (p.msrp != null || p.advertised != null)}
							<section class="sec" aria-labelledby="sec-pricing">
								<h3 id="sec-pricing" class="sec-h">Pricing</h3>
								{#if p.base != null}{@render row('Base vehicle & standard equipment', money(p.base))}{/if}
								{#if p.options?.length}
									{#if p.optionsTitle}<p class="sub-h">{p.optionsTitle}</p>{/if}
									{#each p.options as o (o.code ?? o.name)}{@render row(o.name, o.price != null ? money(o.price) : 'Included', { sub: true, code: o.code })}{/each}
								{/if}
								{#if p.destination != null}{@render row('Destination', money(p.destination))}{/if}
								{#if p.msrp != null}{@render row(p.base != null ? 'Total MSRP' : 'MSRP', money(p.msrp), { strong: true })}{/if}
								{#if p.advertised != null}
									{@render row(p.advertisedLabel ?? 'Dealer price', money(p.advertised), { strong: true })}
									{#if d}{@render row(d < 0 ? 'Savings vs MSRP' : 'Markup vs MSRP', delta(d), { tone: d < 0 ? 'save' : 'markup' })}{/if}
								{:else if disclaimer}
									<p class="note">{disclaimer}</p>
								{/if}
							</section>
						{/if}

						{#if performance.length}
							<section class="sec" aria-labelledby="sec-perf">
								<h3 id="sec-perf" class="sec-h">Performance</h3>
								{@render statGrid(performance)}
							</section>
						{/if}

						{#if driveRange.length}
							<section class="sec" aria-labelledby="sec-range">
								<h3 id="sec-range" class="sec-h">Drivetrain &amp; range</h3>
								{@render statGrid(driveRange)}
								{#if v.specs.source === 'MODEL'}<p class="note">Range and horsepower are model-level estimates for this trim. Confirm on the window sticker.</p>{/if}
							</section>
						{/if}
					</div>

					<div class="main">
						{#if info.equipment?.length}
							<section class="sec" aria-labelledby="sec-equip">
								<h3 id="sec-equip" class="sec-h">{info.equipment.length === 1 ? info.equipment[0].title : 'Packages & equipment'}</h3>
								{#each info.equipment as g (g.title)}
									{#if info.equipment.length > 1}<p class="sub-h">{g.title}</p>{/if}
									<ul class="items">
										{#each g.items as it (it.name)}
											<li><span class="min-w-0">{it.name}{#if it.code}<span class="code">{it.code}</span>{/if}</span>{#if it.price != null}<span class="num shrink-0">{money(it.price)}</span>{/if}</li>
										{/each}
									</ul>
								{/each}
							</section>
						{/if}

						{#if info.features?.length}
							<section class="sec" aria-labelledby="sec-features">
								<h3 id="sec-features" class="sec-h">{info.features.length === 1 ? info.features[0].title : 'Key features'}</h3>
								{#each info.features as g (g.title)}
									{#if info.features.length > 1}<p class="sub-h">{g.title}</p>{/if}
									<ul class="bullets">
										{#each g.items as f (f)}<li>{f}</li>{/each}
									</ul>
								{/each}
							</section>
						{/if}

						{#each info.facts ?? [] as g (g.title)}
							<section class="sec" aria-label={g.title}>
								<h3 class="sec-h">{g.title}</h3>
								{#each g.facts as f (f.label)}{@render row(f.label, f.value)}{/each}
							</section>
						{/each}

						{#if dealer}
							<section class="sec" aria-labelledby="sec-dealer">
								<h3 id="sec-dealer" class="sec-h">Dealer</h3>
								<p class="display text-[1.0625rem] leading-snug font-semibold">{v.dealer.name}</p>
								<p class="text-[0.8125rem] text-ink-2">
									{dealer.address}{#if !dealer.street && v.dealer.geo?.precision === 'ZIP_CENTROID'}<span class="text-warn">{' · location approximate (city only)'}</span>{/if}
								</p>
								{#if distanceFrom || dealer.phone}
									<p class="num mt-1 text-[0.8125rem] text-ink-3">
										{#if distanceFrom}{`${miles(v.distanceMiles)} from ${distanceFrom}`}{#if dealer.phone}{' · '}{/if}{/if}{#if dealer.phone}<a class="font-semibold text-ink-2 underline underline-offset-4" href="tel:{dealer.phone.replace(/\D/g, '')}">{dealer.phone}</a>{/if}
									</p>
								{/if}
								{#if dealer.website}
									<a class="mt-1 inline-flex min-h-11 items-center gap-1.5 text-[0.8125rem] font-semibold text-ink-2 underline underline-offset-4 hover:text-ink" href={dealer.website} target="_blank" rel="noopener noreferrer">
										{dealer.website.replace(/^https?:\/\/(www\.)?/, '')}<ExternalLink size={13} />
									</a>
								{/if}
								{#each dealer.facts as f (f.label)}{@render row(f.label, f.value)}{/each}
							</section>
						{/if}
					</div>
				</div>
			{:else if status === 'missing'}
				<p class="loader">No manufacturer details for this VIN.</p>
			{:else}
				{@render pending()}
			{/if}

			<p class="source">
				{#if info}
					{`Source: ${info.source.name} (${info.source.endpoint}), fetched ${timestamp(info.fetchedAt)}. `}
					{#if info.notReported?.length}{`Not reported by ${v.make}: ${info.notReported.join(', ')}. `}{/if}
				{/if}
				{#if v.synthetic || info?.source.synthetic}
					{`Prototype record synthesized for design review (${BY_KEY[v.modelKey]?.make ?? v.make} at a real LA-area dealer); not a live listing.`}
				{:else}
					{`Captured from ${v.make}'s public inventory${capturedAt ? ` on ${timestamp(capturedAt)}` : ''}. Status: ${v.availability.label} (${STATUS_LABEL[v.availability.status]}).`}
				{/if}
				{#if v.attribution?.sourceLabel}{` Inventory from ${v.attribution.sourceLabel}.`}{/if}
				{#if !standalone && results?.metaFor(v.modelKey)?.warnings.includes('UPSTREAM_WINDOW_CAP')}{' Results limited to the nearest vehicles per search.'}{/if}
			</p>
		</article>
	{:else if shownVin}
		<!-- Only the VIN so far: a vehicle-only link (or a search link whose VIN left the results). -->
		<div class="lookup">
			<VinPlate vin={shownVin} />
			{#if status === 'missing'}
				<div class="gone" role="alert">
					<p class="display text-[1.375rem] leading-tight font-semibold">This vehicle is no longer listed</p>
					<p class="mt-1 text-ink-3">It may have sold, or the dealer removed the listing.</p>
					{#if standalone}
						<a
							href="/"
							class="btn-volt mt-4 h-11 px-5"
							onclick={(e) => {
								e.preventDefault();
								onclose();
							}}>Start a search</a
						>
					{/if}
				</div>
			{:else}
				{@render pending()}
			{/if}
		</div>
	{/if}

	{#snippet footer()}
		{#if v}
			<div class="flex flex-wrap gap-2">
				{#if v.links.dealerVehiclePage}
					<a class="btn-volt h-12 min-w-0 flex-1 px-3 text-[0.9375rem] tracking-[0.04em]" href={v.links.dealerVehiclePage} target="_blank" rel="noopener noreferrer">
						Dealer listing <ExternalLink size={16} />
					</a>
				{/if}
				{#if v.links.windowSticker}
					<a class="btn-ghost h-12 flex-1 px-4" href={v.links.windowSticker} target="_blank" rel="noopener noreferrer">
						<FileText size={16} /> Window sticker<span class="sr-only"> (PDF)</span>
					</a>
				{/if}
				<a class="btn-ghost h-12 flex-1 px-4 {v.links.dealerVehiclePage || v.links.windowSticker ? '' : 'basis-full'}" href={mapsHref} target="_blank" rel="noopener noreferrer">
					<Navigation size={16} /> Directions
				</a>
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
		overflow-wrap: break-word;
	}
	.top {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
	}
	.gallery {
		padding: 10px 16px 0;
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
	.sub-h {
		margin: 8px 0 2px;
		font-size: 0.75rem;
		font-weight: 650;
		color: var(--ink-3);
	}
	/* Ledger row: label flush left, value flush right; a value too long to share the line drops below, still
	   right-aligned, instead of squeezing the label. */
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
	.row.sub {
		padding: 2px 0 2px 12px;
		font-size: 0.8125rem;
		color: var(--ink-3);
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
	.code {
		margin-left: 6px;
		font-family: var(--font-mono);
		font-size: 0.6875rem;
		letter-spacing: 0.06em;
		color: var(--ink-3);
	}
	.stats {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(118px, 1fr));
		gap: 14px 16px;
	}
	.stats b {
		font-size: 1.5rem;
		line-height: 1.1;
		font-weight: 700;
	}
	.stats small {
		font-size: 0.75rem;
		font-weight: 600;
		color: var(--ink-3);
	}
	.stat-sub {
		font-size: 0.6875rem;
		color: var(--ink-3);
	}
	.items li {
		display: flex;
		justify-content: space-between;
		gap: 16px;
		padding: 3px 0;
		font-size: 0.8125rem;
		color: var(--ink-2);
	}
	.bullets {
		display: grid;
		gap: 3px;
		font-size: 0.8125rem;
		color: var(--ink-2);
	}
	.bullets li {
		position: relative;
		padding-left: 14px;
	}
	.bullets li::before {
		content: '';
		position: absolute;
		left: 2px;
		top: 0.55em;
		width: 5px;
		height: 5px;
		border-radius: 99px;
		background: var(--volt-ink);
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
			overflow: hidden;
			border-radius: 10px;
		}
		.gallery {
			padding: 10px 0 0;
		}
		.summary {
			padding: 0;
		}
		/* Same sides as the top row: descriptive left, money and numbers right. */
		.sections {
			grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
			grid-template-areas: 'main side';
			align-items: start;
			column-gap: 40px;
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
