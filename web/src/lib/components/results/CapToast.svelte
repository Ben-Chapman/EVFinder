<!--
  Copyright (C) 2023 - 2026 Ben Chapman

  This program is free software: you can redistribute it and/or modify
  it under the terms of the GNU General Public License as published by
  the Free Software Foundation, either version 3 of the License, or
  (at your option) any later version.

  This program is distributed in the hope that it will be useful,
  but WITHOUT ANY WARRANTY; without even the implied warranty of
  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
  GNU General Public License for more details.

  You should have received a copy of the GNU General Public License
  along with this program.  If not, see <https://www.gnu.org/licenses/>.
-->
<script lang="ts">
	import { quadOut, sineInOut } from 'svelte/easing';
	import { fade, fly } from 'svelte/transition';
	import Info from '@lucide/svelte/icons/info';
	import X from '@lucide/svelte/icons/x';
	import {
		groupCapWarnings,
		isCapWarningCode,
		type CapWarningInput
	} from '#lib/format/warnings.ts';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { useResults } from '#lib/state/results.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';

	const AUTO_HIDE_MS = 6500;
	const prefersReducedMotion = () =>
		typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

	let {
		toastId = 'cap-notice-toast',
		open = $bindable(false),
		hasNotices = $bindable(false),
		getVisibleToggle
	}: {
		toastId?: string;
		open?: boolean;
		hasNotices?: boolean;
		getVisibleToggle?: () => HTMLButtonElement | undefined;
	} = $props();

	const results = useResults();

	const capNotices = $derived.by(() => {
		const raw: CapWarningInput[] = [];
		for (const key of results.query.models) {
			const meta = results.metaFor(key);
			if (!meta?.warnings.length) continue;
			const entry = catalog.get(key);
			const make = entry?.make ?? null;
			const model = entry ? plainName(entry.model) : key;
			for (const w of meta.warnings) {
				if (!isCapWarningCode(w.code)) continue;
				raw.push({ make, model, code: w.code, message: w.message });
			}
		}
		return groupCapWarnings(raw);
	});

	// Key auto-open on the search tuple rather than warning text so staggered multi-model loads
	// never reopen a toast the user already dismissed or downgrade a manual open to auto-hide.
	const searchKey = $derived(
		`${results.query.models.join(',')}|${results.query.zip}|${results.query.radius}`
	);

	let manual = $state(false);
	let paused = $state(false);
	let shownForSearch = '';
	let toastEl = $state<HTMLDivElement>();

	const liveAnnouncement = $derived(
		capNotices.length > 0 ? capNotices.map((n) => `${n.label}: ${n.message}`).join(' ') : ''
	);

	$effect(() => {
		hasNotices = capNotices.length > 0;
	});

	$effect(() => {
		const key = searchKey;
		const count = capNotices.length;
		if (count === 0) {
			if (key !== shownForSearch) {
				open = false;
				manual = false;
				paused = false;
			}
			return;
		}
		if (key !== shownForSearch) {
			shownForSearch = key;
			open = true;
			manual = false;
			paused = false;
		}
	});

	// Reset paused whenever the toast closes so removing a hovered/focused node never sticks auto-hide off.
	$effect(() => {
		if (!open) paused = false;
	});

	$effect(() => {
		if (!open || manual || paused) return;
		const timer = setTimeout(() => {
			open = false;
		}, AUTO_HIDE_MS);
		return () => clearTimeout(timer);
	});

	export function toggle() {
		if (open) {
			dismiss();
		} else if (capNotices.length > 0) {
			open = true;
			manual = true;
			paused = false;
		}
	}

	function dismiss(restoreFocus = false) {
		open = false;
		manual = false;
		paused = false;
		if (restoreFocus) {
			getVisibleToggle?.()?.focus({ preventScroll: true });
		}
	}

	$effect(() => {
		if (!open) return;
		const onKey = (e: KeyboardEvent) => {
			if (e.key !== 'Escape') return;
			// Let open modal dialogs (Window Sticker, Comparator, Edit Search) own Escape.
			if (document.querySelector('[role="dialog"]')) return;
			e.preventDefault();
			dismiss(true);
		};
		// Use click (not pointerdown) so touch scrolling / map panning never dismisses the toast.
		const onClick = (e: MouseEvent) => {
			const target = e.target as Element | null;
			if (!target) return;
			if (toastEl?.contains(target) || target.closest('[data-cap-info-toggle]')) {
				return;
			}
			dismiss(false);
		};
		window.addEventListener('keydown', onKey);
		window.addEventListener('click', onClick, true);
		return () => {
			window.removeEventListener('keydown', onKey);
			window.removeEventListener('click', onClick, true);
		};
	});
</script>

<!-- Persistent live region so assistive tech reliably announces newly loaded result limits. -->
<div class="sr-only" role="status" aria-live="polite">{liveAnnouncement}</div>

{#if open && capNotices.length > 0}
	<div
		class="cap-toast-wrap pointer-events-none"
		in:fly|global={{
			y: prefersReducedMotion() ? 0 : -10,
			delay: prefersReducedMotion() || manual ? 0 : 120,
			duration: prefersReducedMotion() ? 0 : manual ? 320 : 420,
			easing: quadOut
		}}
		out:fade|global={{
			duration: prefersReducedMotion() ? 0 : 500,
			easing: sineInOut
		}}
	>
		<div
			bind:this={toastEl}
			id={toastId}
			class="cap-toast pointer-events-auto"
			role="region"
			aria-label="Result limit notice"
			data-cap-toast
			onmouseenter={() => (paused = true)}
			onmouseleave={() => (paused = false)}
			onfocusin={() => (paused = true)}
			onfocusout={(e) => {
				const next = e.relatedTarget as Node | null;
				if (!next || !e.currentTarget.contains(next)) paused = false;
			}}
		>
			<Info size={16} class="cap-toast-icon mt-0.5 shrink-0" />
			<div class="min-w-0 flex-1 space-y-1">
				{#each capNotices as item (item.id)}
					<p data-warning-code={item.code}>
						<b>{item.label}:</b>
						{item.message}
					</p>
				{/each}
			</div>
			<button
				type="button"
				class="cap-toast-close shrink-0"
				aria-label="Dismiss notice"
				onclick={() => dismiss(manual)}
			>
				<X size={15} strokeWidth={2.25} />
			</button>
		</div>
	</div>
{/if}

<style>
	.cap-toast-wrap {
		position: absolute;
		top: calc(100% + 4px);
		inset-inline: 0;
		display: flex;
		justify-content: center;
		padding-inline: 12px;
	}
	@media (min-width: 768px) {
		.cap-toast-wrap {
			top: calc(100% + 8px);
			padding-inline: 24px;
		}
	}
	@media (min-width: 1024px) {
		.cap-toast-wrap {
			max-width: 1920px;
			margin-inline: auto;
			padding-inline: 12px;
		}
	}
	@media (min-width: 1280px) {
		.cap-toast-wrap {
			padding-inline: 16px;
		}
	}
	.cap-toast {
		display: flex;
		align-items: flex-start;
		gap: 9px;
		width: 100%;
		max-width: 560px;
		padding: 10px 10px 10px 12px;
		border-radius: 10px;
		background: var(--surface);
		color: var(--ink);
		font-size: 0.8125rem;
		line-height: 1.4;
		box-shadow:
			inset 3px 0 0 var(--info),
			inset 0 0 0 1px var(--line-strong),
			var(--shadow-lg);
	}
	@media (min-width: 640px) {
		.cap-toast {
			width: auto;
		}
	}
	.cap-toast :global(.cap-toast-icon) {
		color: var(--info);
	}
	.cap-toast-close {
		position: relative;
		display: inline-grid;
		place-items: center;
		width: 24px;
		height: 24px;
		margin: -2px -2px -2px 0;
		border-radius: 6px;
		color: var(--ink-3);
		transition:
			background 0.12s,
			color 0.12s;
	}
	/* 44x44px touch target without expanding the compact toast. */
	.cap-toast-close::after {
		content: '';
		position: absolute;
		inset: -10px;
	}
	.cap-toast-close:hover {
		background: var(--bg-sunken);
		color: var(--ink);
	}
</style>
