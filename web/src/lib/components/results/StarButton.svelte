<script lang="ts">
	import Star from '@lucide/svelte/icons/star';
	import type { UiVehicle } from '#lib/api/types.ts';
	import { shortlist } from '#lib/state/ui.svelte.ts';

	let { vehicle, class: klass = '' }: { vehicle: UiVehicle; class?: string } = $props();
	const on = $derived(shortlist.has(vehicle.id));
</script>

<button
	type="button"
	class="grid size-11 shrink-0 place-items-center rounded-md transition-colors hover:bg-surface-2 {on
		? 'text-star'
		: 'text-ink-3 hover:text-ink'} {klass}"
	aria-pressed={on}
	aria-label="{on
		? 'Remove from'
		: 'Add to'} Comparator: {vehicle.modelYear} {vehicle.model} {vehicle.trim ?? ''}, {vehicle.vin
		? `VIN ${vehicle.vin}`
		: `ID ${vehicle.id}`}"
	onclick={(e) => {
		e.stopPropagation();
		shortlist.toggle(vehicle);
	}}
>
	<Star size={19} strokeWidth={1.9} fill={on ? 'currentColor' : 'none'} />
</button>
