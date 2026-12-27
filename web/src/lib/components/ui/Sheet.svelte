<script lang="ts">
	import { Dialog } from 'bits-ui';
	import { Drawer } from 'vaul-svelte';
	import X from '@lucide/svelte/icons/x';
	import type { Snippet } from 'svelte';
	import { desktop } from '#lib/state/ui.svelte.ts';

	// Responsive overlay: draggable bottom sheet below 768px (no keyboard auto-focus),
	// right slide-over or centered dialog at 768px and up. `width` sizes the desktop panel;
	// `initialFocus` (a selector inside the panel) takes focus on open instead of the panel itself;
	// `onclosed` runs once the closing animation has finished.
	let {
		open = $bindable(false),
		title,
		kicker,
		variant = 'side',
		width,
		children,
		footer,
		actions,
		initialFocus,
		scrollbarGutter = false,
		contentId,
		onclosed
	}: {
		open?: boolean;
		title: string;
		kicker?: string;
		variant?: 'side' | 'center';
		width?: string;
		children: Snippet;
		footer?: Snippet;
		actions?: Snippet;
		initialFocus?: string;
		scrollbarGutter?: boolean;
		contentId?: string;
		onclosed?: () => void;
	} = $props();

	// `onclosed` fires once per close, after the exit animation. vaul reports only the closes it starts itself
	// (swipe, Close button), so the drawer's own animationend covers closes driven by `open`; `armed` keeps
	// the two from both firing.
	let armed = false;
	$effect(() => {
		if (open) armed = true;
	});
	function closed() {
		if (open || !armed) return;
		armed = false;
		onclosed?.();
	}

	// Opening focuses the panel itself, not its first button: focus is inside the dialog (screen readers
	// announce it, Tab reaches the header actions next) but no button lights up before the user presses a key.
	// Looked up by id because vaul binds its `ref` only after this first focus has run.
	const generatedId = $props.id();
	const panelId = $derived(contentId ?? generatedId);
	function focusPanel(e: Event) {
		e.preventDefault();
		const panel = document.getElementById(panelId);
		const target = (initialFocus && panel?.querySelector<HTMLElement>(initialFocus)) || panel;
		target?.focus({ preventScroll: true });
	}
</script>

{#snippet header(Title: typeof Dialog.Title, Close: typeof Dialog.Close)}
	<div class="flex min-h-14 items-center gap-2 border-b border-line px-4 py-2 md:px-5">
		<div class="min-w-0 flex-1">
			{#if kicker}<p class="label-micro truncate">{kicker}</p>{/if}
			<Title class="display truncate text-[1.25rem] leading-tight font-semibold">{title}</Title>
		</div>
		{@render actions?.()}
		<Close
			class="-mr-2 grid size-11 shrink-0 place-items-center rounded-md text-ink-2 hover:bg-surface-2 hover:text-ink"
			aria-label="Close"
		>
			<X size={20} strokeWidth={1.75} />
		</Close>
	</div>
{/snippet}

{#if desktop.current}
	<Dialog.Root bind:open onOpenChangeComplete={(o) => !o && closed()}>
		<Dialog.Portal>
			<Dialog.Overlay
				class="anim-fade fixed inset-0 z-[60] bg-[rgb(var(--scrim)/0.55)] backdrop-blur-[2px]"
			/>
			{#if variant === 'side'}
				<Dialog.Content
					id={panelId}
					tabindex={-1}
					onOpenAutoFocus={focusPanel}
					class="anim-side fixed inset-y-0 right-0 z-[61] flex flex-col border-l border-line bg-surface shadow-lift outline-none"
					style="width: {width ?? 'min(560px, 100vw)'}"
				>
					{@render header(Dialog.Title, Dialog.Close)}
					<div
						class="min-h-0 flex-1 overflow-y-auto overscroll-contain {scrollbarGutter
							? '[scrollbar-gutter:stable]'
							: ''}"
					>
						{@render children()}
					</div>
					{#if footer}<div class="border-t border-line bg-surface px-5 py-3">
							{@render footer()}
						</div>{/if}
				</Dialog.Content>
			{:else}
				<Dialog.Content
					id={panelId}
					tabindex={-1}
					onOpenAutoFocus={focusPanel}
					class="anim-pop fixed top-1/2 left-1/2 z-[61] flex max-h-[88dvh] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-[12px] border border-line bg-surface shadow-lift outline-none"
					style="width: {width ?? 'min(1120px, 94vw)'}"
				>
					{@render header(Dialog.Title, Dialog.Close)}
					<div class="min-h-0 flex-1 overflow-auto overscroll-contain">{@render children()}</div>
					{#if footer}<div class="border-t border-line px-5 py-3">{@render footer()}</div>{/if}
				</Dialog.Content>
			{/if}
		</Dialog.Portal>
	</Dialog.Root>
{:else}
	<Drawer.Root bind:open onAnimationEnd={(o) => !o && closed()}>
		<Drawer.Portal>
			<Drawer.Overlay class="fixed inset-0 z-[60] bg-[rgb(var(--scrim)/0.55)]" />
			<Drawer.Content
				id={panelId}
				tabindex={-1}
				onOpenAutoFocus={focusPanel}
				class="fixed inset-x-0 bottom-0 z-[61] flex max-h-[94dvh] w-full max-w-full flex-col overflow-x-hidden rounded-t-[14px] border-t border-line bg-surface shadow-lift outline-none"
				onanimationend={(e) => e.target === e.currentTarget && closed()}
			>
				<div
					class="mx-auto mt-2 h-1.5 w-11 shrink-0 rounded-full bg-line-strong"
					aria-hidden="true"
				></div>
				{@render header(Drawer.Title, Drawer.Close)}
				<div class="min-h-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain">
					{@render children()}
				</div>
				{#if footer}
					<div
						class="border-t border-line bg-surface px-4 pt-3 pb-[max(12px,env(safe-area-inset-bottom))]"
					>
						{@render footer()}
					</div>
				{/if}
			</Drawer.Content>
		</Drawer.Portal>
	</Drawer.Root>
{/if}
