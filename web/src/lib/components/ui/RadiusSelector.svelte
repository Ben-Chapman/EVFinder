<script lang="ts">
	import { RADII } from '#lib/url/codec.ts';

	// Segmented search-radius control over the presets: one look, two modes.
	// - field: a radio group bound to `value`. Arrow keys move the selection; nothing runs until its form submits.
	// - action: buttons, each an immediate search at its radius. The current radius shows pressed and smaller ones
	//   are disabled (they can't return more), so only larger radii run. Never radios here: a radio group changes
	//   on every arrow key, which would run a search per keypress.
	// A linked radius that isn't a preset (30) selects nothing. Options are 44px tall; a compact layout may lower
	// `--radius-h`.
	let {
		value = $bindable(),
		mode = 'field',
		name = 'radius',
		describedby,
		label,
		onpick,
		class: klass = ''
	}: {
		value: number;
		mode?: 'field' | 'action';
		/** Field mode: the radios' form field name. */
		name?: string;
		/** Field mode: id of the validation message tied to every radio. */
		describedby?: string;
		/** Action mode: the group's accessible name (it carries the unit; buttons read as their numbers). */
		label?: string;
		/** Action mode: runs the search at the picked radius. */
		onpick?: (radius: number) => void;
		class?: string;
	} = $props();
</script>

{#if mode === 'field'}
	<div class="seg {klass}">
		{#each RADII as r (r)}
			<label>
				<input
					type="radio"
					{name}
					value={r}
					bind:group={value}
					class="sr-only"
					aria-describedby={describedby}
				/>
				<span class="opt num">{r}</span>
			</label>
		{/each}
	</div>
{:else}
	<div class="seg {klass}" role="group" aria-label={label}>
		{#each RADII as r (r)}
			<button
				type="button"
				class="opt num"
				aria-pressed={r === value}
				disabled={r <= value}
				onclick={() => onpick?.(r)}
			>
				{r}
			</button>
		{/each}
	</div>
{/if}

<style>
	.seg {
		display: grid;
		grid-template-columns: repeat(5, minmax(0, 1fr));
		gap: 2px;
		padding: 2px;
		border-radius: 6px;
		background: var(--bg-sunken);
	}
	.opt {
		display: grid;
		place-items: center;
		width: 100%;
		height: var(--radius-h, 44px);
		border-radius: 5px;
		font-size: 0.9375rem;
		font-weight: 600;
		color: var(--ink-2);
		cursor: pointer;
		transition:
			background 0.12s,
			color 0.12s;
	}
	label:hover .opt,
	button.opt:enabled:hover {
		color: var(--ink);
		background: color-mix(in oklab, var(--surface) 60%, transparent);
	}
	input:checked + .opt,
	.opt[aria-pressed='true'] {
		background: var(--surface);
		color: var(--ink);
		box-shadow:
			var(--shadow-sm),
			inset 0 -2px 0 var(--volt-ink);
	}
	input:focus-visible + .opt,
	button.opt:focus-visible {
		outline: 2px solid var(--focus);
		outline-offset: 1px;
	}
	.opt:disabled {
		cursor: default;
	}
	.opt:disabled:not([aria-pressed='true']) {
		color: var(--ink-3);
		opacity: 0.5;
	}
</style>
