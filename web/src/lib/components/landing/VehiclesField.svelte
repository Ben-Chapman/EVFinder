<script lang="ts">
	import { Popover } from 'bits-ui';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { desktop } from '#lib/state/ui.svelte.ts';
	import { MAX_MODELS, plainName } from '#lib/url/codec.ts';
	import Sheet from '../ui/Sheet.svelte';
	import ModelPicker from './ModelPicker.svelte';

	let { selected = $bindable(), class: klass = '' }: { selected: string[]; class?: string } = $props();
	let open = $state(false);
	const names = $derived(selected.map((k) => plainName(catalog.get(k)?.model ?? k)));
	const fullNames = $derived(
		selected.map((k) => {
			const m = catalog.get(k);
			return m ? `${m.make} ${plainName(m.model)}` : k;
		})
	);
</script>

{#snippet face()}
	<span class="label-micro block">Vehicles <span class="num normal-case">· {selected.length} of {MAX_MODELS}</span></span>
	<span class="mt-1 flex min-w-0 items-center gap-2">
		<!-- ≥768px: one chip per vehicle. Phones: compact "IONIQ 5, EV6 +1". -->
		<span class="chips flex min-w-0 flex-1 items-center gap-1.5 overflow-hidden max-md:hidden">
			{#each selected as key, i (key)}<span class="model-chip">{names[i]}</span>{/each}
		</span>
		<span class="flex min-w-0 flex-1 items-baseline gap-1.5 md:hidden">
			<span class="truncate text-[1.0625rem] leading-tight font-semibold text-ink">{names.slice(0, 2).join(', ') || 'Select EVs'}</span>
			{#if names.length > 2}<span class="num shrink-0 text-[0.9375rem] font-semibold text-ink-3">+{names.length - 2}</span>{/if}
		</span>
		<ChevronDown size={18} class="shrink-0 text-ink-3" />
	</span>
{/snippet}

{#if desktop.current}
	<Popover.Root bind:open>
		<Popover.Trigger class="field {klass}" data-model-picker aria-label="Vehicles: {fullNames.join(', ') || 'None selected'}. Change">
			{@render face()}
		</Popover.Trigger>
		<Popover.Portal>
			<Popover.Content
				align="start"
				sideOffset={10}
				collisionPadding={{ top: 72, bottom: 16, left: 16, right: 16 }}
				class="anim-pop z-[70] flex max-h-[min(calc(100dvh-88px),var(--bits-popover-content-available-height,calc(100dvh-88px)))] w-[min(780px,calc(100vw-32px))] flex-col overflow-hidden rounded-[12px] border border-line bg-surface shadow-lift"
			>
				<ModelPicker bind:selected layout="two-pane" autofocus />
				<div class="flex shrink-0 items-center justify-between border-t border-line px-5 py-3">
					<p class="text-[0.8125rem] text-ink-3">Pick up to five EVs to cross-shop in one search.</p>
					<Popover.Close class="btn-volt h-10 px-5">Done</Popover.Close>
				</div>
			</Popover.Content>
		</Popover.Portal>
	</Popover.Root>
{:else}
	<button type="button" class="field {klass}" data-model-picker onclick={() => (open = true)} aria-haspopup="dialog">
		{@render face()}
	</button>
	<Sheet bind:open title="Choose 1–5 EVs" kicker="Vehicles">
		<ModelPicker bind:selected layout="sheet" />
		{#snippet footer()}
			<button type="button" class="btn-volt h-12 w-full" onclick={() => (open = false)}>
				Done · {selected.length} selected
			</button>
		{/snippet}
	</Sheet>
{/if}

<style>
	/* Chips that overflow the field fade out instead of hard-clipping. */
	.chips {
		mask-image: linear-gradient(to right, #000 calc(100% - 20px), transparent);
	}
</style>
