# Talk to My Machine Site

Public landing page for `Talk to My Machine`, served at https://talktomymachine.com from this repo's `main` branch with GitHub Pages.

## What is here

- `index.html`, `site.css`, `fonts.css`, `fonts/`: the landing page, hand-built with no build step. The fonts are self-hosted (Barlow, Barlow Condensed, IBM Plex Mono), so the page needs no third-party requests.
- `research/`: sourced research notes, starting with `bond.html`.
- `CNAME` for talktomymachine.com, `.nojekyll`, `robots.txt` and `sitemap.xml`.
- `archive/v2/` and `archive/first-draft/`: earlier versions, kept for rollback.

## Rolling back to v2

```bash
git checkout main
cp archive/v2/index.html archive/v2/readiness.html .
git commit -am "Roll back to landing v2" && git push
```

v2 is a self-contained design export, so it works without `site.css`, `fonts.css` or `fonts/`.

## Goals

- present `Talk to My Machine` as the flagship technical project
- explain corrugator and paper mill decision support clearly
- show deterministic optimization and grounded AI working together
- create a strong public portfolio artifact before publishing a broader demo

## Planned sections

- Hero
- Project overview
- Production lanes
- Optimization layer
- Agent layer
- Architecture
- Technical notes
- Roadmap

## Domain posture

Recommended split:

- `talktomymachine.com`
  - public landing page / project narrative
  - GitHub Pages or similar static deployment
- `talktomymachine.ai`
  - live application or application entrypoint
  - app runtime, API, auth, and environment-specific infrastructure

See [`docs/domain-deployment-plan.md`](./docs/domain-deployment-plan.md).

## Next steps

1. add screenshots and diagrams from the local app
2. optionally add a small public demo later
3. connect this site to the algorithm showcase repos
