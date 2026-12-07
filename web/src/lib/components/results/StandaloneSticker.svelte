<script lang="ts">
	import { goto, replaceState } from '$app/navigation';
	import { page } from '$app/state';
	import { isVin } from '#lib/vin-wmi.ts';
	import Landing from '../landing/Landing.svelte';
	import VinDrawer from './VinDrawer.svelte';

	// Vehicle-only share link (URL-008): `/search?vin=…[&make=…][&ref=…]` with no search. The Window Sticker opens
	// at once over the landing page; closing it replaces the URL with `/` and hands focus to the model picker.
	const sp = $derived(page.url.searchParams);
	const vin = $derived((sp.get('vin') ?? '').trim().toUpperCase());
	const make = $derived(/^[a-z][a-z-]*$/.test(sp.get('make')?.toLowerCase() ?? '') ? sp.get('make')!.toLowerCase() : null);
	const ref = $derived(sp.get('ref') || null);
	let dismissed = $state(false);

	$effect(() => {
		if (!isVin(vin)) {
			goto('/', { replace: true });
			return;
		}
		// A lowercase (or padded) VIN gets its canonical uppercase form in the address bar.
		if (sp.get('vin') !== vin) {
			const url = new URL(page.url.href);
			url.searchParams.set('vin', vin);
			replaceState(url.pathname + url.search, {});
		}
	});

	async function leave() {
		await goto('/', { replace: true });
		document.querySelector<HTMLElement>('[data-model-picker]')?.focus();
	}
</script>

<Landing />
{#if isVin(vin)}
	<VinDrawer vin={dismissed ? null : vin} lookup={{ make, ref }} standalone onclose={() => (dismissed = true)} onclosed={leave} />
{/if}
