<script lang="ts">
	import { goto, replaceState } from '$app/navigation';
	import { page } from '$app/state';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { isVin, normalizeVin } from '#lib/vin/wmi.ts';
	import Landing from '../landing/Landing.svelte';
	import VinDrawer from './VinDrawer.svelte';

	// Vehicle-only share link (URL-008): `/search?vin=…[&make=…][&ref=…]` with no search.
	// The Window Sticker opens immediately over the landing page; closing it replaces the URL with `/`
	// and hands focus to the model picker.
	const sp = $derived(page.url.searchParams);
	const vin = $derived(normalizeVin(sp.get('vin') ?? ''));
	const rawMake = $derived((sp.get('make') ?? '').trim().toLowerCase());
	// URL-008: a `make` that is not a catalog slug is treated as absent (falls back to WMI).
	const make = $derived(rawMake && catalog.hasMake(rawMake) ? rawMake : null);
	const ref = $derived(sp.get('ref') || null);
	let dismissed = $state(false);

	$effect(() => {
		if (!isVin(vin)) {
			goto('/', { replaceState: true });
			return;
		}
		// URL-008: normalize lowercase/padded VIN and strip extraneous query params with history replace.
		const clean = new URLSearchParams();
		clean.set('vin', vin);
		if (make) clean.set('make', make);
		if (make && ref) clean.set('ref', ref);
		const next = `/search?${clean.toString()}`;
		if (next !== location.pathname + location.search) {
			replaceState(next, {});
		}
	});

	async function leave() {
		await goto('/', { replaceState: true });
		document.querySelector<HTMLElement>('[data-model-picker]')?.focus();
	}
</script>

<Landing deterministic />
{#if isVin(vin)}
	<VinDrawer vin={dismissed ? null : vin} lookup={{ make, ref }} standalone onclose={() => (dismissed = true)} onclosed={leave} />
{/if}
