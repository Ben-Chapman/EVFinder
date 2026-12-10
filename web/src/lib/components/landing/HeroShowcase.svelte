<script lang="ts">
  import { type Snippet, untrack } from "svelte";
  import { flip } from "svelte/animate";
  import { cubicOut } from "svelte/easing";
  import type { CatalogModel } from "#lib/api/types.ts";
  import { catalog, photoSrc, photoSrcset } from "#lib/state/catalog.svelte.ts";
  import { plainName } from "#lib/url/codec.ts";

  // Editorial showroom stage: one model full-bleed, morphing into a 2–5 slice filmstrip.
  // Below 768px the photo and headline stretch above the search console, which sits pinned to the
  // footer; from 768px the stage fills the viewport and the console docks over its lower edge.
  let { models, children }: { models: string[]; children?: Snippet } = $props();

  const list = $derived(
    models
      .map((k) => catalog.get(k))
      .filter((m): m is CatalogModel => m != null),
  );
  const single = $derived(list.length === 1);

  // Emptying the picker keeps the last photo on stage (the headline reverts to the generic one)
  // until another vehicle is picked.
  let retained = $state<CatalogModel[]>(untrack(() => list));
  $effect.pre(() => {
    if (list.length > 0) retained = list;
  });
  const shown = $derived(list.length > 0 ? list : retained);
  const shownSingle = $derived(shown.length === 1);

  function grow(_node: Element, { duration = 420 } = {}) {
    return {
      duration,
      easing: cubicOut,
      css: (t: number) => `flex-grow: ${t}; opacity: ${0.4 + 0.6 * t}`,
    };
  }
</script>

<section class="stage">
  <div class="media">
    <div class="slices" role="group" aria-label="Selected vehicles">
      {#each shown as m, i (m.key)}
        {@const photo = m.photos[0]}
        <figure
          class="slice"
          animate:flip={{ duration: 380 }}
          in:grow
          out:grow={{ duration: 260 }}
        >
          {#if photo}
            {@const sizes = shownSingle ? "100vw" : "min(960px, 100vw)"}
            <picture>
              <source
                type="image/avif"
                srcset={photoSrcset(photo, "avif")}
                {sizes}
              />
              <img
                src={photoSrc(photo, 960)}
                srcset={photoSrcset(photo)}
                {sizes}
                alt="{m.make} {plainName(m.model)}"
                style="object-position: {photo.focus}"
                loading={i === 0 ? "eager" : "lazy"}
                fetchpriority={i === 0 ? "high" : "auto"}
                decoding="async"
              />
            </picture>
          {:else}
            <div
              class="poster"
              role="img"
              aria-label="{m.make} {plainName(m.model)} (no photo yet)"
            >
              <span class="display">{plainName(m.model)}</span>
            </div>
          {/if}
          {#if !shownSingle && list.length > 0}
            <figcaption>
              <span class="kicker-make max-md:sr-only">{m.make}</span>
              <span class="display name">{plainName(m.model)}</span>
            </figcaption>
          {/if}
        </figure>
      {/each}
    </div>
    <div class="scrim" aria-hidden="true"></div>
  </div>

  <div class="content">
    <div class="headline">
      {#if list.length === 0}
        <p class="label-micro kicker">Find your new</p>
        <h1 class="display title">
          <span class="model">Electric Vehicle</span>
        </h1>
      {:else if single}
        <p class="label-micro kicker">Find your new</p>
        <h1 class="display title">
          <span class="make">{list[0].make}</span>
          <span class="model">{plainName(list[0].model)}</span>
        </h1>
      {:else}
        <p class="label-micro kicker">
          Cross-shop · {list.length} EVs · one search
        </p>
        <h1 class="display title multi" class:dense={list.length >= 4}>
          {#each list as m, i (m.key)}<span class="whitespace-nowrap">
              {plainName(m.model)}
            </span>{#if i < list.length - 1}<span
                class="sep"
                aria-hidden="true"
              >
                /
              </span><wbr /><span class="sr-only">, </span>{/if}{/each}
        </h1>
      {/if}
    </div>
    {@render children?.()}
  </div>
</section>

<style>
  .stage {
    --photo-h: clamp(330px, 46dvh, 440px);
    position: relative;
    display: flex;
    flex-direction: column;
    isolation: isolate;
  }
  .media {
    position: absolute;
    inset: 0 0 auto;
    height: var(--photo-h);
    overflow: hidden;
    background: #07090c;
  }
  @media (min-width: 768px) {
    .stage {
      flex: 1 1 auto;
      min-height: 540px;
    }
    .media {
      bottom: 0;
      height: auto;
    }
  }
  .slices {
    position: absolute;
    inset: 0;
    display: flex;
    gap: 3px;
  }
  .slice {
    position: relative;
    flex: 1 1 0;
    min-width: 0;
    margin: 0;
    overflow: hidden;
  }
  .slice picture {
    display: contents;
  }
  .slice img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    transition: transform 0.9s var(--ease-snap);
  }
  .slice:hover img {
    transform: scale(1.02);
  }
  .poster {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    background: repeating-linear-gradient(
        90deg,
        rgb(255 255 255 / 0.06) 0 1px,
        transparent 1px 12px
      ),
      radial-gradient(120% 80% at 50% 30%, #222a35, #07090c);
  }
  .poster span {
    font-size: clamp(2rem, 8vw, 5rem);
    font-weight: 700;
    color: transparent;
    -webkit-text-stroke: 1px rgb(255 255 255 / 0.35);
    text-transform: uppercase;
    letter-spacing: 0.04em;
    text-align: center;
    line-height: 0.95;
    padding: 0 1rem;
  }
  /* Frosted Make · Model badge per slice (typographic; no color coding). */
  figcaption {
    position: absolute;
    top: 14px;
    left: 12px;
    z-index: 3;
    display: inline-flex;
    align-items: baseline;
    gap: 7px;
    max-width: calc(100% - 24px);
    padding: 6px 11px 7px;
    border-radius: 7px;
    background: rgb(8 8 8 / 0.56);
    backdrop-filter: blur(8px) saturate(1.2);
    box-shadow: inset 0 0 0 1px rgb(255 255 255 / 0.14);
    color: #fff;
    line-height: 1;
    white-space: nowrap;
  }
  .kicker-make {
    flex: none;
    font-size: 0.6875rem;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: rgb(255 255 255 / 0.74);
  }
  .name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 1.0625rem;
    font-weight: 600;
    letter-spacing: 0.01em;
  }
  @media (max-width: 767px) {
    figcaption {
      top: 12px;
      left: 50%;
      translate: -50% 0;
      max-width: calc(100% - 12px);
      padding: 5px 9px 6px;
      border-radius: 999px;
    }
    .name {
      font-size: 0.875rem;
    }
  }
  .scrim {
    position: absolute;
    inset: 0;
    z-index: 1;
    pointer-events: none;
    background: linear-gradient(
        180deg,
        rgb(6 8 11 / 0.45) 0%,
        transparent 20%,
        transparent 40%,
        rgb(6 8 11 / 0.88) 100%
      ),
      linear-gradient(90deg, rgb(6 8 11 / 0.45), transparent 55%);
  }
  .content {
    position: relative;
    z-index: 2;
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    justify-content: flex-end;
  }
  .headline {
    display: flex;
    flex-direction: column;
    justify-content: flex-end;
    width: 100%;
    max-width: 1240px;
    min-height: var(--photo-h);
    margin: 0 auto;
    padding: 0 20px 56px;
    color: #fff;
  }
  @media (min-width: 768px) {
    .headline {
      min-height: 0;
      padding: 48px 34px 22px;
    }
  }
  .kicker {
    color: #9df24a;
    text-shadow: 0 1px 2px rgb(0 0 0 / 0.6);
    font-size: 1rem;
  }
  .title {
    margin-top: 6px;
    line-height: 0.92;
    text-shadow: 0 2px 18px rgb(0 0 0 / 0.45);
  }
  .make {
    display: block;
    font-size: clamp(1.25rem, 3.2vw, 2rem);
    font-weight: 500;
    letter-spacing: 0.02em;
    color: rgb(255 255 255 / 0.86);
  }
  .model {
    display: block;
    font-size: clamp(3rem, 10vw, 7rem);
    font-weight: 700;
    letter-spacing: -0.005em;
  }
  .multi {
    font-size: clamp(1.4rem, 4.8vw, 4rem);
    font-weight: 700;
    line-height: 1.08;
  }
  .multi.dense {
    font-size: clamp(1.25rem, 4.2vw, 3.5rem);
  }
  @media (min-width: 768px) {
    .multi {
      max-width: 24ch;
      line-height: 1.02;
    }
  }
  .sep {
    margin: 0 0.16em;
    color: #9df24a;
    font-weight: 500;
  }
  /* Phones: the stage fills the space between header and footer. The photo and headline share
	   the stretchy first row; the console sits in the second row, pinned to the footer. */
  @media (max-width: 767px) {
    .stage {
      flex: 1 1 auto;
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: minmax(220px, 1fr) auto;
    }
    .media {
      position: relative;
      inset: auto;
      grid-area: 1 / 1;
      height: auto;
    }
    .content {
      display: contents;
    }
    .headline {
      position: relative;
      z-index: 2;
      grid-area: 1 / 1;
      align-self: end;
      min-height: 0;
      padding-bottom: 36px;
    }
    .content > :global(:not(.headline)) {
      grid-area: 2 / 1;
    }
  }
</style>
