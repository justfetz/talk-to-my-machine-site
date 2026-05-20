# Domain Deployment Plan

## Recommended split

Use two public surfaces with different jobs:

- `talktomymachine.com`
  - project landing page
  - public-safe screenshots
  - architecture notes
  - manufacturing narrative
  - links to algorithm repos

- `talktomymachine.ai`
  - live application
  - authenticated product surface
  - backend/API entrypoint
  - environment-aware runtime

This keeps the public story stable even when the application is still changing fast.

## Why this split works

### `.com` as the durable front door

The landing page should explain:

- what the product is
- why corrugator and paper mill operations are hard
- how deterministic optimization and grounded AI fit together
- what is safe to show publicly today

That content changes slower than the app itself.

### `.ai` as the application surface

The application domain can evolve with:

- authentication
- API routing
- deployment environment
- internal vs external demos
- future hosted runtime choices

This avoids tying the marketing / project narrative to the same hosting constraints as the app.

## Suggested near-term deployment

### `talktomymachine.com`

- host from `justfetz/talk-to-my-machine-site`
- deploy with GitHub Pages first
- connect the custom domain after DNS is ready

### `talktomymachine.ai`

Use one of these later:

1. frontend app only
   - `talktomymachine.ai` points to the deployed frontend
   - API lives under `api.talktomymachine.ai`

2. single app entrypoint
   - `talktomymachine.ai` serves the web app
   - backend is hidden behind the same deployment

3. staged rollout
   - keep `.ai` parked or redirected until the app is safe to expose
   - ship `.com` first

## DNS outline

### For `talktomymachine.com`

- apex/root domain -> GitHub Pages A records
- `www` -> GitHub Pages CNAME target

### For `talktomymachine.ai`

Depends on where the app lives:

- Vercel / Netlify / Azure Static Web Apps for frontend
- Render / Railway / Fly / Azure / other host for backend
- optional `api.talktomymachine.ai` subdomain for the backend

## Recommended order

1. publish and refine the public landing site
2. connect `talktomymachine.com`
3. decide what public-safe version of the live app exists
4. connect `talktomymachine.ai`
5. add app/auth/runtime routing only after the site is stable
