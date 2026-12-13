# Agent instructions

## Pull requests

- Title: a conventional commit subject with a scope, for example
  `feat(web): pre-render SEO pages, add share cards, and refine imagery`.
- Body: only a release-please commit override block, nothing else. No
  summary, testing or deploy-notes sections.
- Inside the block, write one conventional commit message per line, with a
  blank line between entries and after `BEGIN_COMMIT_OVERRIDE` and before
  `END_COMMIT_OVERRIDE`.
- Each entry becomes a CHANGELOG line, so write it for site users: one entry
  per user-visible change, not one per git commit. Split a commit that ships
  several visible changes into several entries.

```text
BEGIN_COMMIT_OVERRIDE

feat(web): share cards now show the vehicle being shared

feat(web): widen the comparator on desktop

fix(web): match the wordmark EV to the evfinder green

ci(cloudbuild): purge the Cloudflare zone after prod deploys

END_COMMIT_OVERRIDE
```
