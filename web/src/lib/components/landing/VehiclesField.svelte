<script lang="ts">
	import { Dialog, Popover } from 'bits-ui';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import X from '@lucide/svelte/icons/x';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { desktop } from '#lib/state/ui.svelte.ts';
	import { MAX_MODELS, plainName } from '#lib/url/codec.ts';
	import Sheet from '../ui/Sheet.svelte';
	import ModelPicker from './ModelPicker.svelte';

	let {
		selected = $bindable(),
		pickerPresentation = 'popover',
		class: klass = ''
	}: { selected: string[]; pickerPresentation?: 'popover' | 'dialog'; class?: string } = $props();
	let open = $state(false);
	const dialogId = $props.id();
	const names = $derived(selected.map((k) => plainName(catalog.get(k)?.model ?? k)));
	const fullNames = $derived(
		selected.map((k) => {
			const m = catalog.get(k);
			return m ? `${m.make} ${plainName(m.model)}` : k;
		})
	);
	const pickerHint = $derived(
		selected.length === 0
			? 'Select at least one EV to continue.'
			: 'Pick up to five EVs to cross-shop in one search.'
	);

	function focusDialog(e: Event) {
		e.preventDefault();
		document.getElementById(dialogId)?.focus({ preventScroll: true });
	}
</script>

{#snippet face()}
	<span class="label-micro block">
		Vehicles <span class="num normal-case">· {selected.length} of {MAX_MODELS}</span>
	</span>
	<span class="mt-1 flex min-w-0 items-center gap-2">
		<!-- ≥768px: one chip per vehicle. Phones: compact "IONIQ 5, EV6 +1". -->
		<span class="chips flex min-w-0 flex-1 items-center gap-1.5 overflow-hidden max-md:hidden">
			{#each selected as key, i (key)}<span class="model-chip">{names[i]}</span>{/each}
			{#if selected.length === 0}<span
					class="truncate text-[1.0625rem] leading-tight font-semibold text-ink-3"
				>
					Select EVs
				</span>{/if}
		</span>
		<span class="flex min-w-0 flex-1 items-baseline gap-1.5 md:hidden">
			<span class="truncate text-[1.0625rem] leading-tight font-semibold text-ink">
				{names.slice(0, 2).join(', ') || 'Select EVs'}
			</span>
			{#if names.length > 2}<span class="num shrink-0 text-[0.9375rem] font-semibold text-ink-3">
					+{names.length - 2}
				</span>{/if}
		</span>
		<ChevronDown size={18} class="shrink-0 text-ink-3" />
	</span>
{/snippet}

{#if desktop.current && pickerPresentation === 'dialog'}
	<button
		type="button"
		class="field {klass}"
		data-model-picker
		aria-haspopup="dialog"
		aria-expanded={open}
		aria-label="Vehicles: {fullNames.join(', ') || 'None selected'}. Change"
		onclick={() => (open = true)}
	>
		{@render face()}
	</button>
	<Dialog.Root bind:open>
		<Dialog.Portal>
			<Dialog.Overlay
				class="anim-fade fixed inset-0 z-[70] bg-[rgb(var(--scrim)/0.55)] backdrop-blur-[2px]"
			/>
			<Dialog.Content
				id={dialogId}
				tabindex={-1}
				onOpenAutoFocus={focusDialog}
				data-model-picker-dialog
				class="anim-pop fixed top-1/2 left-1/2 z-[71] flex h-[min(80dvh,720px)] w-[min(780px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-[12px] border border-line bg-surface shadow-lift outline-none"
			>
				<div class="flex min-h-14 shrink-0 items-center gap-2 border-b border-line px-5 py-2">
					<div class="min-w-0 flex-1">
						<p class="label-micro truncate">Vehicles</p>
						<Dialog.Title class="display truncate text-[1.25rem] leading-tight font-semibold">
							Choose 1–5 EVs
						</Dialog.Title>
					</div>
					<Dialog.Close
						class="-mr-2 grid size-11 shrink-0 place-items-center rounded-md text-ink-2 hover:bg-surface-2 hover:text-ink"
						aria-label="Close"
					>
						<X size={20} strokeWidth={1.75} />
					</Dialog.Close>
				</div>
				<ModelPicker bind:selected layout="two-pane" fill />
				<div class="flex shrink-0 items-center justify-between border-t border-line px-5 py-3">
					<p class="text-[0.8125rem] text-ink-3">{pickerHint}</p>
					<Dialog.Close class="btn-volt h-10 px-5" disabled={selected.length === 0}>
						Done
					</Dialog.Close>
				</div>
			</Dialog.Content>
		</Dialog.Portal>
	</Dialog.Root>
{:else if desktop.current}
	<Popover.Root bind:open>
		<Popover.Trigger
			class="field {klass}"
			data-model-picker
			aria-label="Vehicles: {fullNames.join(', ') || 'None selected'}. Change"
		>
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
					<p class="text-[0.8125rem] text-ink-3">{pickerHint}</p>
					<Popover.Close class="btn-volt h-10 px-5" disabled={selected.length === 0}>
						Done
					</Popover.Close>
				</div>
			</Popover.Content>
		</Popover.Portal>
	</Popover.Root>
{:else}
	<button
		type="button"
		class="field {klass}"
		data-model-picker
		onclick={() => (open = true)}
		aria-haspopup="dialog"
	>
		{@render face()}
	</button>
	<Sheet bind:open title="Choose 1–5 EVs" kicker="Vehicles">
		<ModelPicker bind:selected layout="sheet" />
		{#snippet footer()}
			<button
				type="button"
				class="btn-volt h-12 w-full"
				disabled={selected.length === 0}
				onclick={() => (open = false)}
			>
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
