# Talk to My Machine Site

Public landing page for `Talk to My Machine`, served at https://talktomymachine.com from this repo's `main` branch with GitHub Pages.

## What is here

- `index.html`: the landing page. It links to the live machines: the data agent at https://shift.talktomymachine.ai and The Paper Network at https://justfetz.github.io/the-paper-network/. The scheduler is marked private preview.
- `readiness.html`: the AI readiness details page, linked from the landing page's ladder section.
- `CNAME`: the custom domain for GitHub Pages. `.nojekyll` serves the files as they are.
- `archive/first-draft/`: the first hand-built version of the page, kept for reference.

Both pages are self-contained exports from a design canvas: fonts, scripts and the page template are bundled inside each HTML file, so there is no build step.

This repo is intended to be the public-facing project surface for the private/local application. It explains the product, architecture, manufacturing context, optimization layer, and AI/agent layer without exposing the full internal implementation.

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
