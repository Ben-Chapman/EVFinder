<script lang="ts">
	import { untrack } from 'svelte';
	import ArrowRight from '@lucide/svelte/icons/arrow-right';
	import {
		MODELS_EMPTY_MESSAGE,
		RADIUS_MESSAGE,
		ZIP_MESSAGE,
		isRadius,
		isZip
	} from '#lib/url/codec.ts';
	import RadiusSelector from '../ui/RadiusSelector.svelte';
	import VehiclesField from './VehiclesField.svelte';

	// Precision 3-field search: Vehicles (1–5) · ZIP · Radius → Search.
	let {
		models = $bindable(),
		zip = $bindable(),
		radius = $bindable(),
		onsubmit,
		submitLabel = 'Search',
		layout = 'console',
		pickerPresentation = 'popover'
	}: {
		models: string[];
		zip: string;
		radius: number;
		onsubmit: () => void;
		submitLabel?: string;
		layout?: 'console' | 'stack';
		pickerPresentation?: 'popover' | 'dialog';
	} = $props();

	// A typed ZIP shows its message once left or submitted; one that arrives invalid from a link shows it at once
	// (an empty one stays neutral). Only a link can bring an invalid radius (every preset is valid), so its message
	// also shows at once, and picking a preset clears it.
	let touched = $state(untrack(() => zip.length > 0 && !isZip(zip)));
	let submitted = $state(false);
	let zipInput: HTMLInputElement | undefined = $state();
	let radiusField: HTMLFieldSetElement | undefined = $state();
	const modelsError = $derived(submitted && models.length === 0 ? MODELS_EMPTY_MESSAGE : null);
	const zipError = $derived(touched && !isZip(zip) ? ZIP_MESSAGE : null);
	const radiusError = $derived(isRadius(radius) ? null : RADIUS_MESSAGE);

	// Nothing searches while a value is invalid: Search stays operable (aria-disabled, not disabled) and sends
	// focus to the first invalid control.
	function submit(e: SubmitEvent) {
		e.preventDefault();
		submitted = true;
		touched = true;
		if (models.length === 0) {
			document.querySelector<HTMLElement>('[data-model-picker]')?.focus();
			return;
		}
		if (!isZip(zip)) {
			zipInput?.focus();
			return;
		}
		if (radiusError) {
			radiusField?.querySelector('input')?.focus();
			return;
		}
		onsubmit();
	}
</script>

<!-- GET /search works before hydration (progressive enhancement); hydrated submits route client-side. -->
<form
	class="console {layout}"
	method="GET"
	action="/search"
	onsubmit={submit}
	novalidate
	aria-label="Search EV inventory"
>
	<input type="hidden" name="models" value={models.join(',')} />
	<div class="vehicles">
		<VehiclesField bind:selected={models} {pickerPresentation} class="h-full" />
		{#if modelsError}<p
				id="models-err-{layout}"
				class="mt-1 text-[0.75rem] font-medium text-markup"
				role="alert"
			>
				{modelsError}
			</p>{/if}
	</div>

	<div class="field zip" class:invalid={!!zipError}>
		<label for="zip-{layout}" class="label-micro block">ZIP code</label>
		<div class="mt-1 flex items-center gap-2">
			<input
				id="zip-{layout}"
				bind:this={zipInput}
				name="zip"
				bind:value={zip}
				onblur={() => (touched = zip.length > 0)}
				inputmode="numeric"
				autocomplete="postal-code"
				maxlength="5"
				pattern="[0-9]{5}"
				placeholder="90210"
				aria-invalid={!!zipError}
				aria-describedby={zipError ? `zip-err-${layout}` : undefined}
				class="num w-full min-w-0 bg-transparent text-[1.125rem] leading-none font-semibold text-ink placeholder:text-ink-3/60 focus:outline-none"
			/>
		</div>
		{#if zipError}<p
				id="zip-err-{layout}"
				class="mt-1 text-[0.75rem] font-medium text-markup"
				role="alert"
			>
				{zipError}
			</p>{/if}
	</div>

	<fieldset class="field radius" class:invalid={!!radiusError} data-radius bind:this={radiusField}>
		<legend class="label-micro float-left w-full">Radius · miles</legend>
		<RadiusSelector
			bind:value={radius}
			describedby={radiusError ? `radius-err-${layout}` : undefined}
			class="mt-1.5 clear-both"
		/>
		{#if radiusError}<p
				id="radius-err-{layout}"
				class="mt-1.5 text-[0.75rem] font-medium text-markup"
				role="alert"
			>
				{radiusError}
			</p>{/if}
	</fieldset>

	<button
		type="submit"
		class="btn-volt submit"
		aria-disabled={models.length === 0 || !isZip(zip) || !!radiusError}
	>
		{submitLabel}
		<ArrowRight size={19} strokeWidth={2.5} />
	</button>
</form>

<style>
	.console {
		display: grid;
		/* A single track must not grow to a nowrap label's max-content width (long model names). */
		grid-template-columns: minmax(0, 1fr);
		gap: 8px;
		padding: 10px;
		border-radius: 12px;
		background: color-mix(in oklab, var(--surface) 94%, transparent);
		backdrop-filter: blur(14px);
		box-shadow:
			var(--shadow-lg),
			inset 0 0 0 1px var(--line);
	}
	.console > * {
		min-width: 0;
	}
	.submit {
		height: 56px;
	}
	.radius {
		padding-bottom: 8px;
	}
	@media (min-width: 1024px) {
		.console.console {
			grid-template-columns: minmax(0, 1.55fr) 168px minmax(300px, 1.15fr) 150px;
			align-items: stretch;
			padding: 10px;
		}
		.console.console .submit {
			height: auto;
		}
		/* One-row console: compact radius options, as the row's other fields. */
		.radius {
			--radius-h: 34px;
		}
	}
	/* Tablet: Vehicles and Search span the row; ZIP and Radius share one. */
	@media (min-width: 640px) and (max-width: 1023px) {
		.console.console {
			grid-template-columns: 180px minmax(0, 1fr);
		}
		.console.console .vehicles,
		.console.console .submit {
			grid-column: 1 / -1;
		}
	}
</style>
