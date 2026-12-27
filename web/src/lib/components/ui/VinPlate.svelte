<script lang="ts">
	import Copy from '@lucide/svelte/icons/copy';
	import { copyText } from '#lib/state/ui.svelte.ts';

	// Inline VIN / Listing ID row: label, unbroken monospace string, one-tap copy.
	let { vin, id }: { vin: string | null; id?: string } = $props();
	const displayId = $derived(vin ?? id ?? '');
	const hasVin = $derived(vin != null && vin.length > 0);
</script>

<div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
	<span class="label-micro shrink-0">{hasVin ? 'VIN' : 'Listing ID'}</span>
	<span
		class="vin num min-w-0 font-mono"
		aria-label="{hasVin ? 'VIN' : 'Listing ID'} {displayId.split('').join(' ')}"
	>
		{displayId}
	</span>
	<button
		type="button"
		class="ml-auto inline-flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-md px-2.5 text-[0.8125rem] font-semibold text-volt-ink hover:bg-volt-soft"
		aria-label={hasVin ? 'Copy VIN' : 'Copy listing ID'}
		onclick={() =>
			copyText(displayId, hasVin ? `VIN ${displayId} copied` : `Listing ID ${displayId} copied`)}
	>
		<Copy size={15} strokeWidth={2} /><span>Copy</span>
	</button>
	{#if !hasVin}
		<p class="w-full text-[0.75rem] text-ink-3">VIN assigned after order</p>
	{/if}
</div>

<style>
	.vin {
		font-size: 1.0625rem;
		font-weight: 600;
		letter-spacing: 0.02em;
		color: var(--ink);
		overflow-wrap: anywhere;
	}
</style>
