<script lang="ts">
	import { untrack } from 'svelte';
	import { fly } from 'svelte/transition';
	import Copy from '@lucide/svelte/icons/copy';
	import Star from '@lucide/svelte/icons/star';
	import X from '@lucide/svelte/icons/x';
	import { trackComparatorOpen } from '#lib/analytics/plausible.ts';
	import { cachedVinDetail, loadVinDetail } from '#lib/api/client.ts';
	import { isDirect, isLocalVehicle, locatedCityLabel } from '#lib/api/mappers.ts';
	import type { UiVehicle, UiVinDetail } from '#lib/api/types.ts';
	import { delta, miles, money } from '#lib/format/format.ts';
	import { effectivePrice, priceDelta, useResults } from '#lib/state/results.svelte.ts';
	import { SHORTLIST_MAX, copyText, shortlist } from '#lib/state/ui.svelte.ts';
	import { comparatorHref, plainName } from '#lib/url/codec.ts';
	import Disclaimer from '../ui/Disclaimer.svelte';
	import PaintChip from '../ui/PaintChip.svelte';
	import ShareButton from '../ui/ShareButton.svelte';
	import Sheet from '../ui/Sheet.svelte';
	import Availability from './Availability.svelte';
	import VehicleMedia from './VehicleMedia.svelte';

	// The Comparator: floating ★ Comparator (N) pill and the side-by-side comparison of up to 5 starred VINs.
	const results = useResults();
	const list = $derived(shortlist.vehicles);
	let details = $state.raw<Record<string, UiVinDetail>>({});
	let wasOpen = false;

	$effect(() => {
		const open = shortlist.open;
		const count = list.length;
		if (open && !wasOpen && count > 0) trackComparatorOpen(count);
		wasOpen = open && count > 0;
	});

	// Fetch per-VIN details (via shared session cache) when Comparator opens so
	// EPA range, horsepower and longest-range winner highlights populate without opening each sticker first.
	$effect(() => {
		if (!shortlist.open || list.length === 0) return;
		let live = true;
		const current = untrack(() => details);
		let next: Record<string, UiVinDetail> | null = null;
		for (const v of list) {
			const cached = cachedVinDetail(v.id);
			if (cached) {
				if (current[v.id] !== cached) {
					next = { ...(next ?? current), [v.id]: cached };
				}
				continue;
			}
			void loadVinDetail(v.id, { make: v.makeSlug, ref: v.detailRef }).then(
				(d) => {
					if (live && d) details = { ...untrack(() => details), [v.id]: d };
				},
				() => {}
			);
		}
		if (next) details = next;
		return () => {
			live = false;
		};
	});

	const rangeOf = (v: UiVehicle): number | null =>
		details[v.id]?.extracted.rangeMiles ?? cachedVinDetail(v.id)?.extracted.rangeMiles ?? null;
	const hpOf = (v: UiVehicle): number | null =>
		details[v.id]?.extracted.horsepower ?? cachedVinDetail(v.id)?.extracted.horsepower ?? null;
	const allHaveVin = $derived(list.every((v) => v.vin != null));
	const anyDirect = $derived(list.some(isDirect));

	const best = $derived.by(() => {
		const comparablePrices =
			list.length > 1 &&
			list.every(
				(v) => v.pricing.advertised != null && (results.metaFor(v.modelKey)?.totalsAllowed ?? true)
			);
		const prices = comparablePrices
			? list.map((v) => v.pricing.advertised).filter((p): p is number => p != null)
			: [];
		const dists = list
			.filter((v) => isLocalVehicle(v, results.query.radius))
			.map((v) => v.distanceMiles)
			.filter((d): d is number => d != null);
		const ranges = list.map(rangeOf).filter((r): r is number => r != null);
		const minPrice = prices.length > 1 ? Math.min(...prices) : null;
		const maxPrice = prices.length > 1 ? Math.max(...prices) : null;
		const minDist = dists.length > 1 ? Math.min(...dists) : null;
		const maxDist = dists.length > 1 ? Math.max(...dists) : null;
		const uniqueNearest = minDist != null && dists.filter((d) => d === minDist).length === 1;
		const sortedRanges = [...ranges].sort((a, b) => b - a);
		return {
			price: minPrice != null && maxPrice != null && maxPrice > minPrice ? minPrice : null,
			dist: uniqueNearest && maxDist != null && maxDist > minDist ? minDist : null,
			range:
				sortedRanges.length > 1 && sortedRanges[0] - sortedRanges[1] >= 5 ? sortedRanges[0] : null
		};
	});

	const ROWS: {
		label: string;
		cell: (v: UiVehicle) => string;
		best?: (v: UiVehicle) => boolean;
	}[] = [
		{
			label: 'Price',
			cell: (v) => money(effectivePrice(v)),
			best: (v) => best.price != null && v.pricing.advertised === best.price
		},
		{ label: 'MSRP', cell: (v) => money(v.msrp) },
		{
			label: 'vs MSRP',
			cell: (v) => {
				const d = priceDelta(v);
				return d == null ? 'MSRP only' : d === 0 ? 'At MSRP' : delta(d);
			}
		},
		{ label: 'Trim', cell: (v) => v.trim ?? 'Not listed' },
		{
			label: 'Drivetrain',
			cell: (v) => (v.drivetrain === 'UNKNOWN' ? 'Not listed' : v.drivetrainLabel || v.drivetrain)
		},
		{
			label: 'EPA range',
			cell: (v) => {
				const r = rangeOf(v);
				return r ? `${r} mi` : 'Not listed';
			},
			best: (v) => best.range != null && rangeOf(v) === best.range
		},
		{
			label: 'Horsepower',
			cell: (v) => {
				const hp = hpOf(v);
				return hp ? `${hp} hp` : 'Not listed';
			}
		},
		{ label: 'Interior', cell: (v) => v.interiorColor ?? 'Not listed' },
		{ label: 'Status', cell: () => '' },
		{
			label: 'Dealer',
			cell: (v) => (isLocalVehicle(v, results.query.radius) ? v.dealer.name : `${v.make} Direct`)
		},
		{
			label: 'Distance',
			cell: (v) =>
				isLocalVehicle(v, results.query.radius)
					? miles(v.distanceMiles)
					: (locatedCityLabel(v.dealer) ?? 'Direct delivery'),
			best: (v) =>
				isLocalVehicle(v, results.query.radius) &&
				best.dist != null &&
				v.distanceMiles === best.dist
		},
		{ label: 'VIN', cell: (v) => v.vin ?? `${v.id.slice(0, 8)}…` }
	];

	// A shared link carries the pinned listing IDs plus every model needed to load them (pinned models first).
	function shareUrl() {
		const models = [...new Set([...list.map((v) => v.modelKey), ...results.query.models])];
		return (
			location.origin +
			comparatorHref({
				models,
				zip: results.query.zip,
				radius: results.query.radius,
				view: results.query.view,
				pins: list.map((v) => v.id)
			})
		);
	}
</script>

{#if list.length && !shortlist.dismissed}
	<div
		class="pointer-events-none fixed inset-x-0 bottom-0 z-40 flex justify-center px-3 pb-[max(12px,env(safe-area-inset-bottom))]"
		transition:fly={{ y: 40, duration: 220 }}
	>
		<div
			class="pointer-events-auto flex max-w-full items-center gap-1 rounded-[12px] bg-[#0c0f14] p-1.5 text-white shadow-lift ring-1 ring-white/10"
		>
			<button
				type="button"
				class="btn-volt h-11 px-4 text-[0.9375rem]"
				onclick={() => (shortlist.open = true)}
			>
				<Star size={16} fill="currentColor" /> Comparator ({list.length})
			</button>
			<button
				type="button"
				class="grid size-11 place-items-center rounded-md text-white/70 hover:bg-white/10 hover:text-white"
				aria-label="Hide Comparator bar (starred vehicles stay starred)"
				onclick={() => shortlist.dismiss()}
			>
				<X size={18} />
			</button>
		</div>
	</div>
{/if}

<!-- Desktop width: at least 60vw, growing with 260px per vehicle (plus the label column), capped at 94vw. -->
<Sheet
	bind:open={shortlist.open}
	title="Compare {list.length} of {SHORTLIST_MAX} {allHaveVin ? 'VINs' : 'vehicles'}"
	kicker="Comparator"
	variant="center"
	width={list.length
		? `min(max(60vw, calc(116px + ${list.length} * 260px)), 94vw)`
		: 'min(560px, 94vw)'}
>
	{#snippet actions()}
		{#if list.length}<ShareButton
				url={shareUrl}
				target="comparator"
				message="Comparator link copied to clipboard"
				ariaLabel="Share Comparator link"
			/>{/if}
	{/snippet}

	{#if list.length}
		<div class="scroller overflow-x-auto" style="--n: {list.length}">
			<table class="border-separate border-spacing-0 text-[0.8125rem]">
				<colgroup>
					<col class="label-col" />
					{#each list as v (v.id)}<col />{/each}
				</colgroup>
				<thead>
					<tr>
						<th class="corner" scope="col"><span class="sr-only">Attribute</span></th>
						{#each list as v (v.id)}
							<th scope="col" class="vcol">
								<div class="relative">
									<button
										type="button"
										class="block w-full min-w-0 text-left"
										onclick={() => {
											shortlist.open = false;
											results.selected = v;
										}}
									>
										<VehicleMedia vehicle={v} size="thumb" class="w-full rounded-[8px]" />
										<span class="label-micro mt-2 block truncate">{v.make} · {v.modelYear}</span>
										<span class="display block text-[1.0625rem] leading-tight font-semibold">
											{plainName(v.model)}
										</span>
										<span
											class="mt-1 flex min-w-0 items-center gap-1.5 text-[0.75rem] font-medium text-ink-2"
										>
											<PaintChip swatch={v.exteriorSwatch} size={12} />
											<span class="min-w-0 truncate" title={v.exteriorColor ?? undefined}>
												{v.exteriorColor ?? 'Not listed'}
											</span>
										</span>
									</button>
									<button
										type="button"
										class="absolute -top-1.5 -right-1.5 grid size-11 place-items-center text-ink-2 hover:text-ink"
										aria-label="Remove {v.vin ?? v.id} from Comparator"
										onclick={() => shortlist.toggle(v)}
									>
										<span
											class="grid size-8 place-items-center rounded-full bg-surface/90 shadow-hair"
										>
											<X size={15} />
										</span>
									</button>
								</div>
							</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each ROWS as r (r.label)}
						<tr>
							<th scope="row" class="rowh label-micro">
								{#if r.label === 'Dealer' && anyDirect}Seller{:else if r.label === 'VIN' && !allHaveVin}VIN
									/ ID{:else}{r.label}{/if}
							</th>
							{#each list as v (v.id)}
								{@const isBest = r.best?.(v) ?? false}
								<td class="num {isBest ? 'best' : ''}">
									{#if r.label === 'Price'}
										<span class="inline-flex flex-wrap items-center gap-1">
											<span>{r.cell(v)}</span>
											{#if v.pricing.advertised == null}
												{@const disclaimer = v.attribution?.disclaimer ?? undefined}
												{@const sourceLabel = v.attribution?.sourceLabel ?? undefined}
												<span class="msrp-tag">MSRP</span>
												{#if disclaimer}
													<Disclaimer
														text={disclaimer}
														source={sourceLabel ? `Source: ${sourceLabel}` : undefined}
													/>
												{/if}
											{/if}
										</span>
									{:else if r.label === 'Status'}
										<span class="block min-w-0 [&>span]:whitespace-normal">
											<Availability vehicle={v} />
										</span>
									{:else if r.label === 'Interior'}
										<span
											class="flex min-w-0 items-center gap-1.5"
											title={v.interiorColor ?? 'Not listed'}
										>
											<PaintChip
												swatch={v.interiorSwatch ? { hex: v.interiorSwatch } : null}
												size={12}
											/>
											<span class="min-w-0 line-clamp-2">{r.cell(v)}</span>
										</span>
									{:else if r.label === 'VIN'}
										<span class="inline-flex items-center gap-1.5">
											<span
												class="whitespace-nowrap text-ink"
												data-comparator-vin
												title={v.vin ?? `Listing ID: ${v.id} (VIN assigned after order)`}
											>
												{r.cell(v)}
											</span>
											<button
												type="button"
												class="inline-flex size-7 shrink-0 items-center justify-center rounded text-ink-3 hover:bg-volt-soft hover:text-volt-ink"
												aria-label={v.vin ? `Copy VIN ${v.vin}` : `Copy listing ID ${v.id}`}
												title={v.vin ? 'Copy VIN' : 'Copy listing ID'}
												onclick={() =>
													copyText(
														v.id,
														v.vin ? `VIN ${v.vin} copied` : `Listing ID ${v.id} copied`
													)}
											>
												<Copy size={13} strokeWidth={2} />
											</button>
										</span>
									{:else}
										{r.cell(v)}
									{/if}
									{#if isBest}<span class="sr-only"> (best)</span>{/if}
								</td>
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{:else}
		<p class="p-8 text-center text-ink-3">Star vehicles in any view to compare them here.</p>
	{/if}
	{#snippet footer()}
		<div class="flex justify-end">
			<button type="button" class="btn-ghost h-11 px-4" onclick={() => shortlist.clear()}>
				Clear all
			</button>
		</div>
	{/snippet}
</Sheet>

<style>
	/* Positioned so absolutely positioned descendants (sr-only "(best)" notes) scroll and clip with the table
	   instead of widening the sheet. */
	.scroller {
		position: relative;
		--label: 76px;
	}
	/* Fixed layout: a 76px (phone) / 116px label column and equal vehicle columns, so every image box is the
	   same size. Phones scroll sideways inside .scroller, never the page; the label column stays pinned. */
	table {
		table-layout: fixed;
		width: 100%;
		/* 196px per vehicle keeps a full 17-char sans VIN plus its copy button on one contiguous line. */
		min-width: calc(var(--label) + var(--n) * 196px);
	}
	.label-col {
		width: var(--label);
	}
	.corner,
	.rowh {
		position: sticky;
		left: 0;
		z-index: 1;
		background: var(--surface);
		text-align: left;
		padding: 8px 6px;
		font-size: 0.625rem;
		letter-spacing: 0.04em;
		border-right: 1px solid var(--line);
		overflow-wrap: anywhere;
	}
	.vcol {
		padding: 8px;
		text-align: left;
		font-weight: 400;
		vertical-align: top;
		border-bottom: 1px solid var(--line-strong);
	}
	td {
		padding: 8px;
		border-bottom: 1px solid var(--line);
		color: var(--ink);
		vertical-align: top;
		overflow-wrap: anywhere;
	}
	@media (min-width: 768px) {
		.scroller {
			--label: 116px;
		}
		.corner,
		.rowh {
			padding: 8px 12px;
			font-size: var(--text-micro);
			letter-spacing: 0.08em;
		}
		.vcol {
			padding: 10px 12px;
		}
		td {
			padding: 7px 12px;
		}
	}
	.msrp-tag {
		display: inline-flex;
		align-items: center;
		height: 18px;
		padding: 0 5px;
		border-radius: var(--radius-plate);
		color: var(--ink-3);
		box-shadow: inset 0 0 0 1px var(--line-strong);
		font-family: var(--font-mono);
		font-size: 0.625rem;
		font-weight: 650;
		letter-spacing: 0.08em;
		white-space: nowrap;
	}
	tbody tr:nth-child(odd) td,
	tbody tr:nth-child(odd) .rowh {
		background: var(--surface-2);
	}
	.best {
		font-weight: 700;
		color: var(--savings);
		box-shadow: inset 3px 0 0 var(--volt-ink);
	}
</style>
