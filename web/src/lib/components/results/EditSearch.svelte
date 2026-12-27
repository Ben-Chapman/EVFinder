<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { useResults } from '#lib/state/results.svelte.ts';
	import { desktop } from '#lib/state/ui.svelte.ts';
	import { MODELS_EMPTY_MESSAGE, ZIP_MESSAGE, isZip, resultsHref } from '#lib/url/codec.ts';
	import ModelPicker from '../landing/ModelPicker.svelte';
	import SearchConsole from '../landing/SearchConsole.svelte';
	import RadiusSelector from '../ui/RadiusSelector.svelte';
	import Sheet from '../ui/Sheet.svelte';

	// Opened from the summary bar, or from the no-inventory card with the radius field focused. The form edits
	// copies of the search: the search itself (and everything worded from it) changes only on Update.
	const results = useResults();
	const open = $derived(results.editSearch != null);
	const initialFocus = $derived(
		results.editSearch === 'radius' ? '[data-radius] input:checked' : undefined
	);

	let models = $state<string[]>([]);
	let zip = $state('');
	let radius = $state(25);
	// Phone sheet ZIP guidance, as in the search console: shown once the field is left or Update pressed.
	let touched = $state(false);
	let zipInput: HTMLInputElement | undefined = $state();
	let submitted = $state(false);
	const zipId = $props.id();
	const zipError = $derived(touched && !isZip(zip) ? ZIP_MESSAGE : null);
	const modelsError = $derived(submitted && models.length === 0 ? MODELS_EMPTY_MESSAGE : null);
	// Copied before the sheet renders, so the radius it focuses is the search's.
	$effect.pre(() => {
		if (!open) return;
		untrack(() => {
			models = [...results.query.models];
			zip = results.query.zip;
			radius = results.query.radius;
			touched = false;
			submitted = false;
		});
	});

	// Update stays operable (aria-disabled): with no vehicle or an invalid ZIP it shows the message (focusing the field) and stays put.
	function submit() {
		touched = true;
		submitted = true;
		if (models.length === 0) return;
		if (!isZip(zip)) {
			zipInput?.focus();
			return;
		}
		results.editSearch = null;
		goto(resultsHref({ models, zip, radius, view: results.query.view }));
	}
</script>

{#if desktop.current}
	<Sheet
		bind:open={() => open, (o) => !o && (results.editSearch = null)}
		{initialFocus}
		title="Edit search"
		kicker="Vehicles · ZIP · Radius"
		variant="center"
	>
		<div class="p-5">
			<SearchConsole
				bind:models
				bind:zip
				bind:radius
				onsubmit={submit}
				submitLabel="Update"
				pickerPresentation="dialog"
			/>
		</div>
	</Sheet>
{:else}
	<Sheet
		bind:open={() => open, (o) => !o && (results.editSearch = null)}
		{initialFocus}
		title="Edit search"
		kicker="Vehicles · ZIP · Radius"
	>
		<div class="grid grid-cols-1 gap-3 border-b border-line px-4 py-3">
			<div class="field" class:invalid={!!zipError}>
				<label for={zipId} class="label-micro block">ZIP code</label>
				<input
					id={zipId}
					bind:this={zipInput}
					bind:value={zip}
					onblur={() => (touched = zip.length > 0)}
					inputmode="numeric"
					maxlength="5"
					autocomplete="postal-code"
					aria-invalid={!!zipError}
					aria-describedby={zipError ? `${zipId}-err` : undefined}
					class="num mt-1 w-full bg-transparent text-[1.125rem] font-semibold text-ink focus:outline-none"
				/>
				{#if zipError}<p
						id="{zipId}-err"
						class="mt-1 text-[0.75rem] font-medium text-markup"
						role="alert"
					>
						{zipError}
					</p>{/if}
			</div>
			<fieldset data-radius>
				<legend class="label-micro mb-1.5">Radius · miles</legend>
				<RadiusSelector bind:value={radius} />
			</fieldset>
		</div>
		<ModelPicker bind:selected={models} layout="sheet" />
		{#snippet footer()}
			{#if modelsError}<p
					class="mb-2 text-center text-[0.75rem] font-medium text-markup"
					role="alert"
				>
					{modelsError}
				</p>{/if}
			<button
				type="button"
				class="btn-volt h-12 w-full"
				aria-disabled={models.length === 0 || !isZip(zip)}
				onclick={submit}
			>
				Update
				<span
					class="num font-sans text-[0.875rem] font-semibold tracking-normal normal-case opacity-80"
				>
					{models.length}
					{models.length === 1 ? 'EV' : 'EVs'} · {zip} · {radius} mi
				</span>
			</button>
		{/snippet}
	</Sheet>
{/if}
