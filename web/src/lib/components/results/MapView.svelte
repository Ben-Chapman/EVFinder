<script lang="ts">
	import { onMount, tick, untrack } from 'svelte';
	import type { GeoJSONSource, Map as MlMap, Marker } from 'maplibre-gl';
	import Crosshair from '@lucide/svelte/icons/crosshair';
	import List from '@lucide/svelte/icons/list';
	import type { UiVehicle } from '#lib/api/types.ts';
	import { compactCityLabel, computeMapFitTarget, isLocalVehicle } from '#lib/api/mappers.ts';
	import { count, miles, money, plural } from '#lib/format/format.ts';
	import { isCapWarningCode } from '#lib/format/warnings.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { effectivePrice, useResults } from '#lib/state/results.svelte.ts';
	import { desktop, mapDealersPanel, theme } from '#lib/state/ui.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import PaintChip from '../ui/PaintChip.svelte';
	import PriceDelta from '../ui/PriceDelta.svelte';
	import Availability from './Availability.svelte';
	import EmptyState from './EmptyState.svelte';
	import StarButton from './StarButton.svelte';

	// Dealer map: MapLibre is loaded only here. Pins are clustered in screen space so auto-mall
	// neighbours merge into one multi-brand pin; clicking a pin focuses those dealers' vehicles.
	// Basemap style URLs come from server config via /api/v1/catalog.
	const results = useResults();

	function styleUrlFor(mode: 'light' | 'dark'): string | null {
		const { light, dark } = catalog.mapStyles;
		return mode === 'dark' ? (dark ?? light) : (light ?? dark);
	}

	type DealerEntry = (typeof results.mapDealers)[number];
	interface Cluster {
		id: string;
		lngLat: [number, number];
		members: DealerEntry[];
	}

	const DEALERS_PANEL_ID = 'map-dealers-panel';

	let container = $state<HTMLDivElement>();
	let dealersToggleEl = $state<HTMLButtonElement>();
	let map: MlMap | undefined;
	let MarkerCtor: typeof Marker | undefined;
	let markers = new Map<string, { marker: Marker; el: HTMLButtonElement }>();
	let centerMarker: Marker | undefined;
	let centerMarkerEl: HTMLDivElement | undefined;
	let loaded = $state(false);
	let failed = $state(false);
	let hovered = $state<string | null>(null);
	let clusters = $state<Cluster[]>([]);
	let mapCenter = $state<{ lat: number; lng: number } | null>(null);
	let mapZoom = $state<number | null>(null);

	const dealersOpen = $derived(mapDealersPanel.open);

	/** Server-resolved ZIP centroid from inventory meta.origin. Never geocoded in browser. */
	const origin = $derived.by(() => {
		for (const key of results.query.models) {
			const l = results.loads[key];
			if (l?.state === 'ready' && l.response.origin) return l.response.origin;
		}
		return null;
	});

	/** Fallback center when origin is absent (e.g. non-ZCTA ZIP or before first response settles). */
	const initialCenter = $derived.by(() => {
		if (origin) return { lat: origin.lat, lon: origin.lng };
		for (const key of results.query.models) {
			const l = results.loads[key];
			if (l?.state === 'ready' && l.response.center) return l.response.center;
		}
		return { lat: 39.8283, lon: -98.5795 };
	});

	const focusedVehicles = $derived(results.dealerFocus ? results.sorted : []);
	const listDealers = $derived(
		[...results.mapDealers].sort((a, b) => (a.distance ?? Infinity) - (b.distance ?? Infinity))
	);
	/** Only in-radius, public, geolocated sites get a pin; beyond-radius Studios and HUBs never do. */
	const pinDealers = $derived(results.mapDealers.filter((d) => d.pinnable));
	/** Per-make delivery buckets (no pin): HUB, beyond-radius Studio/DC, or no site at all. */
	const unpinnedDirectDealers = $derived(
		results.mapDealers.filter((d) => d.isDirect && !d.pinnable)
	);
	const unpinnedDirectVehicleCount = $derived(
		unpinnedDirectDealers.reduce((sum, d) => sum + d.vehicles.length, 0)
	);
	const directOnly = $derived(pinDealers.length === 0 && unpinnedDirectVehicleCount > 0);
	const pinNoun = $derived(
		pinDealers.length > 0 && pinDealers.every((d) => d.isDirect)
			? 'delivery center'
			: pinDealers.some((d) => d.isDirect)
				? 'location'
				: 'dealer'
	);
	const pinsAllDirect = $derived(pinDealers.length > 0 && pinDealers.every((d) => d.isDirect));
	/** The ring explains why only nearby sites are pinned; skipped for delivery-only searches. */
	const showRing = $derived(
		origin != null && !directOnly && (results.anyRadiusApplied || pinDealers.length > 0)
	);
	const focusedDealers = $derived(
		results.dealerFocus
			? results.mapDealers.filter((d) => results.dealerFocus!.includes(d.key))
			: []
	);

	/** Stable key of search origin + radius + geolocated dealer pins + directOnly mode so framing and ring stay in sync. */
	const searchFitKey = $derived.by(() => {
		const coords: string[] = [];
		const seen = new Set<string>();
		for (const d of pinDealers) {
			const g = d.dealer.geo!;
			const k = `${d.key}:${g.lat.toFixed(5)},${g.lon.toFixed(5)}`;
			if (!seen.has(k)) {
				seen.add(k);
				coords.push(k);
			}
		}
		coords.sort();
		return `${origin ? `${origin.zip}:${origin.lat.toFixed(5)},${origin.lng.toFixed(5)}` : 'none'}|${results.query.radius}|${directOnly ? 'direct' : 'pins'}|${showRing ? 'ring' : 'noring'}|${coords.join(';')}`;
	});

	// Phone legend: what each searched model puts on the map (capped makes show their nearest/first window).
	const modelCounts = $derived(
		results.query.models.map((key) => {
			const entry = catalog.get(key);
			const meta = results.metaFor(key);
			const capWarn = meta?.warnings.find((w) => isCapWarningCode(w.code));
			const capped = !(meta?.totalsAllowed ?? true) || Boolean(capWarn);
			const distanceOrdered =
				(capWarn?.params as { distanceOrdered?: boolean } | null)?.distanceOrdered !== false;
			return {
				key,
				name: entry ? plainName(entry.model) : key,
				n: results.mapDealers.reduce(
					(sum, d) => sum + d.vehicles.filter((v) => v.modelKey === key).length,
					0
				),
				capped,
				capPrefix: distanceOrdered ? 'nearest' : 'first'
			};
		})
	);

	function circle(lng: number, lat: number, radiusMi: number, steps = 96) {
		const coords: [number, number][] = [];
		const dLat = radiusMi / 69.05;
		const dLng = radiusMi / (69.17 * Math.cos((lat * Math.PI) / 180));
		for (let i = 0; i <= steps; i++) {
			const t = (i / steps) * 2 * Math.PI;
			coords.push([lng + dLng * Math.cos(t), lat + dLat * Math.sin(t)]);
		}
		return {
			type: 'Feature' as const,
			properties: {},
			geometry: { type: 'Polygon' as const, coordinates: [coords] }
		};
	}

	const EMPTY_FC = { type: 'FeatureCollection' as const, features: [] };

	function syncViewportTelemetry() {
		if (!map) return;
		const c = map.getCenter();
		mapCenter = { lat: c.lat, lng: c.lng };
		mapZoom = map.getZoom();
	}

	function syncOriginMarker() {
		if (!map || !MarkerCtor) return;
		if (!origin) {
			centerMarker?.remove();
			centerMarker = undefined;
			centerMarkerEl = undefined;
			return;
		}
		const labelZip = origin.zip || results.query.zip;
		if (!centerMarker || !centerMarkerEl) {
			const el = document.createElement('div');
			el.className = 'evf-center';
			el.setAttribute('role', 'img');
			centerMarkerEl = el;
			centerMarker = new MarkerCtor({ element: el }).setLngLat([origin.lng, origin.lat]).addTo(map);
		} else {
			centerMarker.setLngLat([origin.lng, origin.lat]);
		}
		centerMarkerEl.dataset.originZip = labelZip;
		centerMarkerEl.setAttribute('aria-label', `Search origin ZIP ${labelZip}`);
		centerMarkerEl.innerHTML = `<span></span><b>${esc(labelZip)}</b>`;
	}

	function addRing(force = false) {
		if (!map) return;
		if (!force && !map.isStyleLoaded()) return;
		const data =
			origin && showRing ? circle(origin.lng, origin.lat, results.query.radius) : EMPTY_FC;
		const src = map.getSource('radius') as GeoJSONSource | undefined;
		if (src) {
			src.setData(data);
			return;
		}
		map.addSource('radius', { type: 'geojson', data });
		map.addLayer({
			id: 'radius-fill',
			type: 'fill',
			source: 'radius',
			paint: { 'fill-color': '#70e000', 'fill-opacity': 0.06 }
		});
		map.addLayer({
			id: 'radius-line',
			type: 'line',
			source: 'radius',
			paint: {
				'line-color': theme.current === 'dark' ? '#70e000' : '#1f7a00',
				'line-width': 1.5,
				'line-dasharray': [3, 2]
			}
		});
	}

	/**
	 * Fit all geolocated dealer pins PLUS the search origin; when no geolocated
	 * dealers are present, center on the origin at a zoom that frames the search-radius ring.
	 */
	function fit() {
		if (!map) return;
		const padding = desktop.current
			? { top: 72, right: 48, bottom: 52, left: 48 }
			: { top: 104, left: 24, right: 24, bottom: 80 };
		const pins = pinDealers.map((d) => ({ lat: d.dealer.geo!.lat, lon: d.dealer.geo!.lon }));
		const target = computeMapFitTarget(origin, pins, results.query.radius);

		if (target.kind === 'bounds') {
			map.fitBounds([target.sw, target.ne], {
				padding,
				...(target.maxZoom != null ? { maxZoom: target.maxZoom } : {}),
				duration: 0
			});
		} else {
			map.jumpTo({ center: target.center, zoom: target.zoom });
		}
		syncViewportTelemetry();
	}

	function recluster() {
		if (!map) return;
		const pts = pinDealers
			.map((d) => ({ d, p: map!.project([d.dealer.geo!.lon, d.dealer.geo!.lat]) }))
			.sort((a, b) => b.d.vehicles.length - a.d.vehicles.length);
		const out: (Cluster & { p: { x: number; y: number } })[] = [];
		for (const pt of pts) {
			const c = out.find((c) => Math.hypot(c.p.x - pt.p.x, c.p.y - pt.p.y) < 44);
			if (c) c.members.push(pt.d);
			else
				out.push({
					id: '',
					p: pt.p,
					lngLat: [pt.d.dealer.geo!.lon, pt.d.dealer.geo!.lat],
					members: [pt.d]
				});
		}
		for (const c of out)
			c.id = c.members
				.map((m) => m.key)
				.sort()
				.join('+');
		clusters = out.map(({ id, lngLat, members }) => ({ id, lngLat, members }));
	}

	const esc = (s: string) =>
		s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]!);

	function pinState(c: Cluster) {
		let onLot = 0;
		let other = 0;
		let countable = false;
		let approx = false;
		for (const m of c.members) {
			const meta = results.metaFor(m.vehicles[0].modelKey);
			if (m.dealer.geo?.precision === 'ZIP' || m.dealer.geo?.precision === 'CITY') approx = true;
			if (meta && !meta.totalsAllowed) continue;
			countable = true;
			for (const v of m.vehicles) v.availability.status === 'IN_STOCK' ? onLot++ : other++;
		}
		return { onLot, other, countable, approx };
	}

	// One Volt language for every make: solid = something on the lot, hollow = arriving only.
	function renderPin(el: HTMLButtonElement, c: Cluster) {
		const s = pinState(c);
		const focused =
			!!results.dealerFocus && c.members.every((m) => results.dealerFocus!.includes(m.key));
		el.classList.add('evf-pin');
		el.classList.toggle('solid', s.onLot > 0);
		el.classList.toggle('hollow', s.onLot === 0);
		el.classList.toggle('approx', s.approx);
		el.classList.toggle('focused', focused);
		el.toggleAttribute(
			'data-direct-pin',
			c.members.every((m) => m.isDirect)
		);
		el.classList.toggle('hot', Boolean(hovered && c.members.some((m) => m.key === hovered)));
		const names = c.members.map((m) => `${m.dealer.name} (${m.make})`).join(', ');
		const precisions = c.members.map((m) => m.dealer.geo?.precision).filter(Boolean);
		const approxDetail = precisions.includes('CITY')
			? '. Approximate location (city area)'
			: s.approx
				? '. Approximate location (ZIP area)'
				: '';
		el.dataset.dealerPin = c.id;
		el.dataset.precision = s.approx
			? precisions.includes('CITY')
				? 'CITY'
				: 'ZIP'
			: precisions.includes('ADDRESS')
				? 'ADDRESS'
				: (precisions[0] ?? 'EXACT');
		el.setAttribute(
			'aria-label',
			`${names}. ${s.countable ? `${s.onLot} on lot, ${s.other} arriving` : 'Listings available'}${approxDetail}`
		);
		el.setAttribute('aria-pressed', String(focused));
		el.innerHTML =
			(s.countable
				? `<b>${s.onLot}</b>${s.other ? `<em>+${s.other}</em>` : ''}`
				: `<b class="nc">${esc(c.members[0].make)}</b>`) +
			(c.members.length > 1 ? `<sup>${c.members.length}</sup>` : '');
	}

	function syncMarkers() {
		if (!map || !MarkerCtor) return;
		const keep = new Set(clusters.map((c) => c.id));
		for (const [id, m] of markers) {
			if (!keep.has(id)) {
				m.marker.remove();
				markers.delete(id);
			}
		}
		for (const c of clusters) {
			let entry = markers.get(c.id);
			if (!entry) {
				const el = document.createElement('button');
				el.type = 'button';
				const keys = c.members.map((m) => m.key);
				el.addEventListener('click', (e) => {
					e.stopPropagation();
					const same =
						results.dealerFocus?.length === keys.length &&
						keys.every((k) => results.dealerFocus!.includes(k));
					results.dealerFocus = same ? null : keys;
					if (!same && !mapDealersPanel.open) mapDealersPanel.set(true);
				});
				el.addEventListener('mouseenter', () => (hovered = keys[0]));
				el.addEventListener('mouseleave', () => (hovered = null));
				const marker = new MarkerCtor({ element: el, anchor: 'bottom' })
					.setLngLat(c.lngLat)
					.addTo(map);
				entry = { marker, el };
				markers.set(c.id, entry);
			}
			renderPin(entry.el, c);
		}
	}

	onMount(() => {
		let disposed = false;
		(async () => {
			try {
				const initialStyle = styleUrlFor(theme.current);
				if (!initialStyle) {
					failed = true;
					return;
				}
				// The worker ships as its own module; point MapLibre at Vite's served/emitted copy.
				const [mod, worker] = await Promise.all([
					import('maplibre-gl'),
					import('maplibre-gl/dist/maplibre-gl-worker.mjs?url'),
					import('maplibre-gl/dist/maplibre-gl.css')
				]);
				if (disposed || !container) return;
				const ml = (mod as unknown as { default?: typeof mod }).default ?? mod;
				ml.setWorkerUrl(worker.default);
				MarkerCtor = ml.Marker;
				map = new ml.Map({
					container,
					style: initialStyle,
					center: [initialCenter.lon, initialCenter.lat],
					zoom: 9.4,
					attributionControl: {
						compact: true,
						customAttribution:
							'Dealer locations © <a href="https://overturemaps.org" target="_blank" rel="noopener noreferrer">Overture Maps Foundation</a> (<a href="https://cdla.dev/permissive-2-0/" target="_blank" rel="noopener noreferrer">CDLA-Permissive-2.0</a>)'
					},
					dragRotate: false,
					pitchWithRotate: false
				});
				map.touchZoomRotate.disableRotation();
				map.addControl(new ml.NavigationControl({ showCompass: false }), 'top-right');
				syncOriginMarker();
				map.on('style.load', () => addRing(true));
				map.on('moveend', () => {
					syncViewportTelemetry();
					recluster();
				});
				map.on('click', () => (results.dealerFocus = null));
				map.on('load', () => {
					map?.resize();
					syncOriginMarker();
					addRing(true);
					fit();
					recluster();
					loaded = true;
				});
				map.on('error', (e) => {
					if (!loaded) console.warn('Map style error', e.error?.message);
				});
			} catch (err) {
				failed = true;
				console.warn('Map failed to load', err);
			}
		})();
		return () => {
			disposed = true;
			for (const m of markers.values()) m.marker.remove();
			markers.clear();
			centerMarker?.remove();
			map?.remove();
		};
	});

	// Theme → configured basemap style; the radius ring is re-added on style.load.
	let lastTheme = theme.current;
	$effect(() => {
		const t = theme.current;
		if (!map || t === lastTheme) return;
		lastTheme = t;
		const nextStyle = styleUrlFor(t);
		if (nextStyle) map.setStyle(nextStyle);
	});

	// Search origin / radius / dealer coords → refit camera BEFORE projecting & syncing pins.
	$effect(() => {
		void searchFitKey;
		if (!loaded) return;
		untrack(() => {
			syncOriginMarker();
			addRing();
			fit();
			recluster();
		});
	});

	// Data / focus / hover → pins.
	$effect(() => {
		void results.mapDealers;
		void results.dealerFocus;
		void hovered;
		if (!loaded) return;
		untrack(() => {
			recluster();
		});
	});
	$effect(() => {
		void clusters;
		void results.dealerFocus;
		void hovered;
		if (loaded) untrack(syncMarkers);
	});

	// Layout toggle or breakpoint change → resize MapLibre canvas after DOM update, then refit pins + origin.
	let lastLayoutKey: string | null = null;
	$effect(() => {
		const layoutKey = `${dealersOpen ? 1 : 0}:${desktop.current ? 1 : 0}`;
		if (!loaded || !map) {
			lastLayoutKey = layoutKey;
			return;
		}
		if (layoutKey === lastLayoutKey) return;
		lastLayoutKey = layoutKey;
		let cancelled = false;
		void tick().then(() => {
			if (cancelled || !map) return;
			map.resize();
			fit();
			recluster();
		});
		return () => {
			cancelled = true;
		};
	});

	function toggleDealers() {
		mapDealersPanel.toggle();
	}

	function onPanelKeydown(e: KeyboardEvent) {
		if (e.key === 'Escape') {
			e.stopPropagation();
			mapDealersPanel.set(false);
			dealersToggleEl?.focus({ preventScroll: true });
		}
	}

	function openDirectSellers() {
		results.dealerFocus = unpinnedDirectDealers.length
			? unpinnedDirectDealers.map((d) => d.key)
			: null;
		mapDealersPanel.set(true);
	}

	function focusDealer(d: DealerEntry) {
		results.dealerFocus = [d.key];
		if (map && d.dealer.geo)
			map.easeTo({
				center: [d.dealer.geo.lon, d.dealer.geo.lat],
				zoom: Math.max(map.getZoom(), 11),
				duration: 450
			});
	}

	const dealerCounts = (d: DealerEntry) => {
		const meta = results.metaFor(d.vehicles[0].modelKey);
		if (meta && !meta.totalsAllowed) return 'Listings available';
		const lot = d.vehicles.filter((v) => v.availability.status === 'IN_STOCK').length;
		if (d.isDirect) {
			return `${lot} in stock${d.vehicles.length - lot > 0 ? ` · ${d.vehicles.length - lot} arriving` : ''}`;
		}
		return `${lot} on lot · ${d.vehicles.length - lot} arriving`;
	};
</script>

{#snippet modelCountChips()}
	{#if !desktop.current && modelCounts.length > 1}
		<div class="legend-models label-micro">
			{#each modelCounts as m (m.key)}
				<span class="legend-model">
					{m.name} <b class="num">{m.capped ? `${m.capPrefix} ${m.n}` : m.n}</b>
				</span>
			{/each}
		</div>
	{/if}
{/snippet}

{#snippet vehicleRow(v: UiVehicle)}
	{@const local = isLocalVehicle(v, results.query.radius)}
	{@const place = local ? v.dealer.name : (compactCityLabel(v.dealer) ?? 'Direct delivery')}
	<li class="flex items-center rounded-md bg-surface-2">
		<button
			type="button"
			class="flex min-h-12 min-w-0 flex-1 items-start gap-2 px-2.5 py-2 text-left"
			onclick={() => (results.selected = v)}
		>
			<span class="mt-0.5 shrink-0"><PaintChip swatch={v.exteriorSwatch} size={14} /></span>
			<span class="grid min-w-0 flex-1 grid-cols-1 gap-0.5">
				<span class="flex items-center gap-1.5 text-[0.875rem] leading-tight font-semibold">
					<span class="min-w-0 truncate">
						<span class="num text-ink-3">{v.modelYear}</span>
						{plainName(v.model)}
						{v.trim ?? ''}
					</span>
					{#if v.drivetrain !== 'UNKNOWN'}<span class="drive-tag shrink-0">
							{v.drivetrain}
						</span>{/if}
					<span class="num ml-auto shrink-0 font-bold">{money(effectivePrice(v))}</span>
				</span>
				<span class="flex items-center justify-between gap-2 text-[0.75rem] text-ink-3">
					<Availability vehicle={v} />
					<PriceDelta vehicle={v} />
				</span>
				<span class="truncate text-[0.75rem] text-ink-3">{place}</span>
			</span>
		</button>
		<StarButton vehicle={v} />
	</li>
{/snippet}

{#snippet list()}
	{#if results.dealerFocus}
		{@const focusedDirectDelivery =
			focusedDealers.length > 0 && focusedDealers.every((d) => d.isDirect && !d.pinnable)}
		<div class="flex items-center justify-between gap-2 px-1 pb-2">
			<div class="min-w-0">
				<p class="label-micro truncate">
					{[...new Set(focusedDealers.map((d) => d.make))].join(' · ')}
				</p>
				<p class="truncate text-[0.8125rem] text-ink-2">
					<b class="text-ink">{plural(focusedVehicles.length, 'vehicle')}</b>
					{focusedDirectDelivery ? ' via ' : ' at '}
					{focusedDealers.map((d) => d.dealer.name).join(', ') || 'selected dealer'}
				</p>
			</div>
			<button
				type="button"
				class="chip-toggle shrink-0"
				onclick={() => (results.dealerFocus = null)}
			>
				All dealers
			</button>
		</div>
		<ul class="grid grid-cols-1 gap-1">
			{#each focusedVehicles as v (v.id)}{@render vehicleRow(v)}{/each}
		</ul>
	{:else if listDealers.length === 0}
		<EmptyState />
	{:else}
		<ul class="grid grid-cols-1 gap-1.5">
			{#each listDealers as d (d.key)}
				<li>
					<button
						type="button"
						class="dealer-row flex min-h-[60px] w-full items-center gap-3 rounded-[8px] px-3 py-2 text-left {hovered ===
						d.key
							? 'hot'
							: ''}"
						onmouseenter={() => (hovered = d.key)}
						onmouseleave={() => (hovered = null)}
						onclick={() => focusDealer(d)}
					>
						<span class="min-w-0 flex-1">
							<span class="label-micro block truncate">{d.make}</span>
							<span class="display block truncate text-[1.0625rem] leading-tight font-semibold">
								{d.dealer.name}
							</span>
							<span class="block truncate text-[0.75rem] text-ink-3">
								{#if d.isDirect && !d.pinnable}
									{dealerCounts(d)} · Direct delivery to {results.query.zip}
								{:else}
									{dealerCounts(d)}{d.dealer.geo?.precision === 'ZIP'
										? ' · Approximate location (ZIP area)'
										: d.dealer.geo?.precision === 'CITY'
											? ' · Approximate location (city area)'
											: ''}
								{/if}
							</span>
						</span>
						<span class="num shrink-0 font-mono text-[0.8125rem] font-semibold">
							{d.pinnable || !d.isDirect ? miles(d.distance) : 'Direct'}
						</span>
					</button>
				</li>
			{/each}
		</ul>
	{/if}
{/snippet}

<div class="mapview" data-map-view>
	<div class="map-toolbar shrink-0 border-b border-line bg-bg" data-map-toolbar>
		<div
			class="mx-auto flex w-full max-w-[1920px] items-center justify-between gap-2 px-3 py-1.5 md:px-6 lg:px-3 xl:px-4"
		>
			<p class="num min-w-0 truncate text-[0.8125rem] text-ink-3">
				{#if directOnly}
					<b class="font-semibold text-ink-2">Direct delivery to {results.query.zip}</b> · {plural(
						unpinnedDirectVehicleCount,
						'vehicle'
					)}
				{:else}
					<b class="font-semibold text-ink-2">
						{plural(pinDealers.length, pinNoun)}
					</b>{#if pinsAllDirect}{#if unpinnedDirectVehicleCount > 0}{' '}· +{count(
								unpinnedDirectVehicleCount
							)} direct{:else}<span class="max-[380px]:hidden">
								{' '}· Direct delivery to {results.query.zip}
							</span><span class="min-[381px]:hidden">
								{' '}· {results.query.radius} mi
							</span>{/if}{:else}<span class="max-[380px]:hidden">
							{' '}within {results.query.radius} mi of {results.query.zip}
						</span><span class="min-[381px]:hidden">
							{' '}· {results.query.radius} mi
						</span>{#if unpinnedDirectVehicleCount > 0}{' '}· +{count(unpinnedDirectVehicleCount)} direct{/if}{/if}
				{/if}
			</p>
			<button
				bind:this={dealersToggleEl}
				type="button"
				class="chip-toggle dealers-toggle shrink-0"
				data-map-dealers-toggle
				data-active={dealersOpen}
				aria-expanded={dealersOpen}
				aria-controls={DEALERS_PANEL_ID}
				onclick={toggleDealers}
			>
				<List size={15} strokeWidth={2} />
				<span class="inline-flex items-center gap-1">
					{directOnly ? 'Sellers' : 'Dealers'} <span class="text-ink-3" aria-hidden="true">·</span>
					<span class="num font-bold">{results.mapDealers.length}</span>
				</span>
			</button>
		</div>
	</div>

	<div
		class="map-body {desktop.current ? 'desktop' : 'phone'}"
		class:has-list={dealersOpen}
		data-map-body
	>
		<div class="map-stage" data-map-stage>
			<!-- MapLibre sets position: relative on its container, so size it with width/height, not insets. -->
			<div
				bind:this={container}
				class="map-canvas-host"
				role="region"
				aria-label="Dealer map"
				data-map-center={mapCenter
					? `${mapCenter.lat.toFixed(5)},${mapCenter.lng.toFixed(5)}`
					: undefined}
				data-map-zoom={mapZoom != null ? mapZoom.toFixed(2) : undefined}
			></div>
			{#if !loaded && !failed}
				<div class="absolute inset-0 grid animate-pulse place-items-center bg-sunken text-ink-3">
					<p class="label-micro">Loading map…</p>
				</div>
			{/if}
			{#if failed}
				<div class="absolute inset-0 grid place-items-center bg-sunken p-6 text-center text-ink-2">
					Map unavailable. Use the Dealers view instead.
				</div>
			{/if}
			{#if directOnly}
				<div class="direct-card" role="status" data-map-direct-notice>
					<p class="display text-[0.9375rem] leading-tight font-semibold text-ink">
						Direct-to-consumer delivery
					</p>
					<p class="mt-1 text-[0.75rem] leading-snug text-ink-2">
						Ships directly to {results.query.zip} rather than stocking at local dealers.
					</p>
					{#if !desktop.current && modelCounts.length > 1}
						<div class="mt-2">{@render modelCountChips()}</div>
					{/if}
					{#if !dealersOpen}
						<button type="button" class="direct-view-btn mt-2" onclick={openDirectSellers}>
							View {plural(unpinnedDirectVehicleCount, 'vehicle')}
						</button>
					{/if}
				</div>
			{:else}
				<div class="legend label-micro" role="region" aria-label="Map legend">
					<span><i class="lg solid" aria-hidden="true"></i>On lot</span>
					<span><i class="lg hollow" aria-hidden="true"></i>Arriving only</span>
					<span><i class="lg approx" aria-hidden="true"></i>Approx. location</span>
					<span><i class="lg cluster" aria-hidden="true">2</i># dealers</span>
					{#if pinDealers.some((d) => d.isDirect)}
						<span><i class="lg direct" aria-hidden="true"></i>Delivery center</span>
					{/if}
					{#if unpinnedDirectVehicleCount > 0}
						<button
							type="button"
							class="legend-direct-btn"
							data-map-direct-pill
							onclick={openDirectSellers}
						>
							+{count(unpinnedDirectVehicleCount)} direct delivery (no pin)
						</button>
					{/if}
					{@render modelCountChips()}
				</div>
			{/if}
			{#if loaded}
				<button
					type="button"
					class="recenter"
					onclick={fit}
					aria-label={directOnly ? 'Recenter on ZIP' : 'Recenter on search radius'}
				>
					<Crosshair size={18} />
				</button>
			{/if}
		</div>

		<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
		<aside
			id={DEALERS_PANEL_ID}
			hidden={!dealersOpen}
			onkeydown={onPanelKeydown}
			class={dealersOpen ? 'dealers-panel' : 'hidden'}
			aria-label="Dealers on the map"
		>
			{#if dealersOpen}
				{@render list()}
			{/if}
		</aside>
	</div>
</div>

<style>
	.mapview {
		display: flex;
		flex-direction: column;
		flex: 1 1 0;
		min-height: 0;
		width: 100%;
	}
	.dealers-toggle {
		min-height: 44px;
		height: 44px;
	}
	/* Desktop/tablet (>= 768px): map fills full width when closed; docks 320px list on the RIGHT when open. */
	.map-body.desktop {
		display: grid;
		flex: 1 1 0;
		min-height: 0;
		grid-template-columns: minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr);
	}
	.map-body.desktop.has-list {
		grid-template-columns: minmax(0, 1fr) 320px;
	}
	@media (orientation: landscape) and (max-height: 500px) {
		.map-body.desktop.has-list {
			grid-template-columns: minmax(0, 1fr) 260px;
		}
	}
	/* Phone (< 768px): full-bleed map by default; when open, list stacks cleanly below a usable-height map. */
	.map-body.phone {
		display: flex;
		flex-direction: column;
		flex: 1 1 0;
		min-height: 0;
	}
	.map-stage {
		position: relative;
		display: flex;
		flex-direction: column;
		flex: 1 1 0;
		min-width: 0;
		min-height: 0;
	}
	.map-body.phone .map-stage {
		min-height: 300px;
	}
	.map-body.phone.has-list .map-stage {
		flex: none;
		height: clamp(260px, 46dvh, 420px);
		min-height: 260px;
	}
	@media (orientation: landscape) and (max-height: 500px) {
		.map-body.phone .map-stage {
			min-height: 220px;
		}
		.map-body.phone.has-list .map-stage {
			height: 220px;
			min-height: 220px;
		}
	}
	.map-canvas-host {
		flex: 1 1 0;
		width: 100%;
		min-height: 0;
	}
	.map-body.desktop .dealers-panel {
		min-height: 0;
		overflow-y: auto;
		overscroll-behavior: contain;
		border-left: 1px solid var(--line);
		background: var(--bg);
		padding: 0.75rem 0.75rem 5rem;
	}
	.map-body.phone .dealers-panel {
		border-top: 1px solid var(--line);
		background: var(--bg);
		padding: 0.75rem 0.75rem max(5rem, env(safe-area-inset-bottom));
	}
	.dealer-row {
		background: var(--surface);
		box-shadow: inset 0 0 0 1px var(--line);
	}
	.dealer-row:hover,
	.dealer-row.hot {
		box-shadow: inset 0 0 0 1.5px var(--volt-ink);
	}
	.direct-card {
		position: absolute;
		left: 10px;
		top: 10px;
		z-index: 4;
		max-width: min(360px, calc(100% - 70px));
		padding: 10px 12px;
		border-radius: 8px;
		background: color-mix(in oklab, var(--surface) 94%, transparent);
		backdrop-filter: blur(6px);
		box-shadow:
			inset 0 0 0 1px var(--line),
			var(--shadow-sm);
	}
	.direct-view-btn {
		display: inline-flex;
		align-items: center;
		min-height: 32px;
		padding: 0 10px;
		border-radius: 6px;
		background: var(--bg-sunken);
		color: var(--ink);
		font-size: 0.75rem;
		font-weight: 600;
		box-shadow: inset 0 0 0 1px var(--line-strong);
		transition: background 0.12s;
	}
	.direct-view-btn:hover {
		background: var(--surface-2);
	}
	.legend-direct-btn {
		display: inline-flex;
		align-items: center;
		padding: 2px 7px;
		border-radius: 999px;
		background: var(--info-bg);
		color: var(--info);
		font-size: 0.625rem;
		font-weight: 700;
		letter-spacing: 0.03em;
		text-transform: uppercase;
		transition: background 0.12s;
	}
	.legend-direct-btn:hover {
		background: color-mix(in oklab, var(--info) 18%, var(--surface));
	}
	.legend {
		position: absolute;
		left: 10px;
		top: 10px;
		z-index: 4;
		display: flex;
		flex-wrap: wrap;
		gap: 4px 10px;
		max-width: calc(100% - 70px);
		padding: 6px 9px;
		border-radius: 6px;
		background: color-mix(in oklab, var(--surface) 90%, transparent);
		backdrop-filter: blur(6px);
		box-shadow: inset 0 0 0 1px var(--line);
		color: var(--ink-2);
		font-size: 0.625rem;
	}
	.legend span {
		display: inline-flex;
		align-items: center;
		gap: 5px;
	}
	.lg {
		width: 12px;
		height: 9px;
		border-radius: 3px;
	}
	.lg.solid {
		background: var(--volt);
	}
	.lg.hollow {
		box-shadow: inset 0 0 0 1.5px var(--volt-ink);
	}
	.lg.approx {
		box-shadow: inset 0 0 0 1.5px var(--ink-3);
		outline: 1px dashed var(--ink-3);
		outline-offset: 1px;
	}
	.lg.direct {
		border-radius: 999px;
		background: var(--volt);
		border: 1.5px solid #0a1400;
		box-shadow: inset 0 0 0 1.5px var(--surface);
	}
	.lg.cluster {
		display: inline-grid;
		place-items: center;
		width: 14px;
		height: 14px;
		border-radius: 99px;
		background: #0c0f14;
		color: #fff;
		font-family: var(--font-sans);
		font-style: normal;
		font-size: 9px;
		font-weight: 800;
		line-height: 1;
		box-shadow: 0 0 0 1px var(--line-strong);
	}
	.legend-models {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 8px;
		width: 100%;
		margin-top: 2px;
		padding-top: 4px;
		border-top: 1px solid var(--line);
		color: var(--ink);
		letter-spacing: 0.03em;
	}
	.legend-model {
		display: inline-flex;
		align-items: baseline;
		gap: 4px;
	}
	.legend-model b {
		color: var(--volt-ink);
		font-weight: 700;
	}
	.recenter {
		position: absolute;
		right: 10px;
		top: 98px;
		z-index: 4;
		display: grid;
		place-items: center;
		width: 44px;
		height: 44px;
		border-radius: 8px;
		background: var(--surface);
		color: var(--ink-2);
		box-shadow:
			inset 0 0 0 1px var(--line),
			var(--shadow-sm);
	}
	:global(.maplibregl-ctrl-group) {
		border-radius: 8px !important;
		background: var(--surface) !important;
		box-shadow:
			inset 0 0 0 1px var(--line),
			var(--shadow-sm) !important;
		overflow: hidden;
	}
	:global(.maplibregl-ctrl-group button) {
		width: 44px !important;
		height: 40px !important;
		background-color: transparent !important;
	}
	:global(.maplibregl-ctrl-group button + button) {
		border-top: 1px solid var(--line) !important;
	}
	:global(.maplibregl-ctrl-group button:not(:disabled):hover) {
		background-color: var(--surface-2) !important;
	}
	:global([data-theme='dark'] .maplibregl-ctrl-group .maplibregl-ctrl-icon) {
		filter: invert(1) brightness(1.1);
	}
	:global([data-theme='dark'] .maplibregl-ctrl-attrib) {
		background: color-mix(in oklab, var(--surface) 88%, transparent) !important;
		color: var(--ink-2) !important;
	}
	:global([data-theme='dark'] .maplibregl-ctrl-attrib a) {
		color: var(--ink) !important;
	}
	:global([data-theme='dark'] .maplibregl-ctrl-attrib-button) {
		filter: invert(1);
	}
	:global(.evf-pin) {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 3px;
		min-width: 34px;
		height: 30px;
		padding: 0 8px;
		border-radius: 7px;
		font-family: var(--font-sans);
		font-size: 13px;
		line-height: 1;
		cursor: pointer;
		transition:
			transform 0.12s,
			box-shadow 0.12s;
	}
	:global(.evf-pin::after) {
		content: '';
		position: absolute;
		left: 50%;
		bottom: -6px;
		width: 10px;
		height: 10px;
		translate: -50% 0;
		rotate: 45deg;
		background: inherit;
		border-right: inherit;
		border-bottom: inherit;
		z-index: -1;
	}
	:global(.evf-pin b) {
		font-weight: 800;
		font-variant-numeric: tabular-nums;
	}
	:global(.evf-pin b.nc) {
		font-family: var(--font-display);
		font-weight: 700;
		letter-spacing: 0.04em;
		font-size: 12px;
	}
	:global(.evf-pin em) {
		font-style: normal;
		font-size: 11px;
		font-weight: 600;
		opacity: 0.72;
	}
	:global(.evf-pin sup) {
		position: absolute;
		top: -8px;
		right: -8px;
		display: grid;
		place-items: center;
		min-width: 17px;
		height: 17px;
		padding: 0 4px;
		border-radius: 99px;
		background: #0c0f14;
		color: #fff;
		font-size: 10px;
		font-weight: 800;
		box-shadow: 0 0 0 1.5px #fff;
	}
	:global(.evf-pin.solid) {
		background: #70e000;
		color: #0a1400;
		border: 1.5px solid #0a1400;
		box-shadow: 0 4px 10px -2px rgb(0 0 0 / 0.45);
	}
	:global(.evf-pin.hollow) {
		background: var(--surface);
		color: var(--ink);
		border: 1.5px solid var(--volt-ink);
		box-shadow: 0 4px 10px -2px rgb(0 0 0 / 0.35);
	}
	:global(.evf-pin[data-direct-pin]) {
		border-radius: 999px;
	}
	:global(.evf-pin[data-direct-pin].solid) {
		box-shadow:
			inset 0 0 0 2px var(--surface),
			0 4px 10px -2px rgb(0 0 0 / 0.45);
	}
	:global(.evf-pin[data-direct-pin].hollow) {
		box-shadow:
			inset 0 0 0 2px var(--volt-tint),
			0 4px 10px -2px rgb(0 0 0 / 0.35);
	}
	:global(.evf-pin.approx) {
		border-style: dashed;
	}
	:global(.evf-pin.approx.solid) {
		background: color-mix(in oklab, #70e000 82%, #fff);
	}
	:global(.evf-pin:hover),
	:global(.evf-pin.hot) {
		transform: translateY(-2px) scale(1.06);
		z-index: 3;
	}
	:global(.evf-pin.focused) {
		outline: 3px solid var(--focus);
		outline-offset: 2px;
		transform: translateY(-2px) scale(1.1);
		z-index: 4;
	}
	:global(.evf-center) {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 3px;
		pointer-events: none;
	}
	:global(.evf-center span) {
		width: 14px;
		height: 14px;
		border-radius: 99px;
		border: 2px solid #0c0f14;
		background: #fff;
		box-shadow: 0 0 0 3px rgb(112 224 0 / 0.5);
	}
	:global(.evf-center b) {
		padding: 1px 5px;
		border-radius: 3px;
		background: #0c0f14;
		color: #fff;
		font-family: var(--font-sans);
		font-size: 11px;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
	}
</style>
