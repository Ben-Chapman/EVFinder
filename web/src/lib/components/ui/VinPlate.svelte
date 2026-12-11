<script lang="ts">
	import Copy from '@lucide/svelte/icons/copy';
	import { copyText } from '#lib/state/ui.svelte.ts';

	// Inline VIN row: label, the VIN as one unbroken monospace string (as OEM stickers print it), one-tap copy.
	let { vin }: { vin: string } = $props();
</script>

<div class="flex min-w-0 items-center gap-x-3">
	<span class="label-micro shrink-0">VIN</span>
	<span class="vin num min-w-0 font-mono" aria-label="VIN {vin.split('').join(' ')}">{vin}</span>
	<button
		type="button"
		class="ml-auto inline-flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-md px-2.5 text-[0.8125rem] font-semibold text-volt-ink hover:bg-volt-soft"
		aria-label="Copy VIN"
		onclick={() => copyText(vin, `VIN ${vin} copied`)}
	>
		<Copy size={15} strokeWidth={2} /><span>Copy</span>
	</button>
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
