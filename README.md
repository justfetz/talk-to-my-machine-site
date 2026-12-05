# Talk to My Machine Site

Public landing page for `Talk to My Machine`, served at https://talktomymachine.com from this repo's `main` branch with GitHub Pages.

## What is here

- `index.html`: the home page. `scheduler/`, `evaluations/` and `research/` hold the flagship scheduler page, the evaluation program and the research hub (`research/bond.html` is the first full note). `load/` is a computational note on loading a trailer for the most MSF; its numbers, tables and figures are written by `load/code/python/build_page.py` from the code in `load/code/`, so edit the code and rebuild rather than editing those parts of the page.
- `site.css`, `fonts.css`, `fonts/`: one stylesheet and self-hosted fonts (Barlow, Barlow Condensed, IBM Plex Mono, SIL OFL). There is no build step and no third-party requests.
- `CNAME` for talktomymachine.com, `.nojekyll`, `robots.txt` (with `/archive/` disallowed) and `sitemap.xml`.
- `archive/v2/` and `archive/v3/`: earlier versions, marked noindex, kept for rollback.

## Rolling back

To v2, the design export:

```bash
cp archive/v2/index.html archive/v2/readiness.html .
git commit -am "Roll back to landing v2" && git push
```

To v3: copy `archive/v3/index.html` to the root and change its `../../fonts.css` link back to `fonts.css`.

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
