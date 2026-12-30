# Agent instructions

## Pull requests

- Title: a conventional commit subject with a scope, for example
  `feat(web): pre-render SEO pages, add share cards, and refine imagery`.
- Body: only a release-please commit override block, nothing else. No summary,
  testing or deploy-notes sections.
- Inside the block, write one conventional commit message per line, with a blank
  line between entries and after `BEGIN_COMMIT_OVERRIDE` and before
  `END_COMMIT_OVERRIDE`.
- Each entry becomes a CHANGELOG line, so write it for site users: one entry per
  user-visible change, not one per git commit. Split a commit that ships several
  visible changes into several entries.

```text
BEGIN_COMMIT_OVERRIDE

feat(web): share cards now show the vehicle being shared

feat(web): widen the comparator on desktop

fix(web): match the wordmark EV to the evfinder green

ci(cloudbuild): purge the Cloudflare zone after prod deploys

END_COMMIT_OVERRIDE
```

## Showcase images

When sourcing or replacing showcase hero images under `web/assets/heroes/` (and
generating renditions with `web/scripts/optimize-images.ts`):

- **Always start from the highest-resolution original mezzanine file available**
  (official OEM pressroom or media newsroom originals, typically `2000px` to
  `3000px+` wide and high-bitrate JPEG/PNG). Never use heavily compressed
  editorial CDN thumbnails (e.g., ~100–150 KB 1920px derivatives) or re-encode
  from an already lossy WebP/AVIF thumbnail—SSIMULACRA2 faithfully preserves
  source compression artifacts, which makes desktop heroes look pixelated.
- **Match EVFinder's showcase style:** sharp, unobstructed exterior 3/4 front
  photography in a real-world scenic or architectural setting. Avoid studio
  voids, distant dead-front shots, motion-blurred video grabs, watermarks, or
  people obstructing the vehicle.
- **Prefer `3:2` or `4:3` aspect ratios** when available so `1600w` renditions
  retain vertical pixel density (`1600×1067` or `1600×1200`) on tall desktop and
  portrait mobile/tablet viewports.
- **Generate and verify renditions:** run
  `cd web && UV_THREADPOOL_SIZE=8 node scripts/optimize-images.ts <paths>` to
  write the `480`/`960`/`1600` AVIF + WebP renditions and update
  `web/assets/image-manifest.json`, tune `focus` in `catalog/makes/<make>.yaml`,
  and visually inspect rendered desktop (`1920×1080`) and mobile (`390×844`)
  hero screenshots before pushing.
