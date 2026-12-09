# Free public frontend hosting: evaluation

Status: evaluation only. **Nothing was signed up for, configured or published.** Constraint: strictly zero cost,
no payment information, no billing exposure, synthetic demonstration data only. The terms below come from
the providers' documentation as found on 2026-12-09 and can change; re-read them before relying on any figure.

## What can be hosted

Only the **static frontend** can be hosted for free in practice. The frontend has two build modes, fixed at build
time (`frontend/src/config/api.ts`):

- `VITE_DATA_SOURCE=demo` (the default): the app runs entirely in the browser on the built-in synthetic datasets. No
  backend, no database, no login against a server. **This is the only mode suitable for a public free host.**
- `VITE_DATA_SOURCE=api`: needs the FastAPI backend and PostgreSQL. A free host would then need a free backend
  host and database, and free tiers of those either require payment details, sleep, or expire. Not recommended; use the
  local stack for the full application.

A public demo-mode site shows the interface and the synthetic data only. It must say so on the page and must not suggest
the data or the security features are real.

## Candidates

| Host | Free offer relevant here | Payment details at sign-up | Billing exposure | Notes |
|---|---|---|---|---|
| GitHub Pages | Free for public repositories; limits per docs: published site up to 1 GB, soft 100 GB/month bandwidth, soft 10 builds/hour (not for custom Actions workflows), 10-minute deployment timeout | None beyond the existing GitHub account | None found; no pay-as-you-go | Pages sites are public even if the repository is private (private repositories need a paid plan for Pages). Uses the existing free Actions allowance. No custom response headers, so no CSP header (a `<meta>` CSP is a weaker substitute that cannot set `frame-ancestors`) |
| Cloudflare Pages | Free plan: 500 builds/month, 20,000 files and 25 MiB per asset, 100 custom domains; supports `_headers` (100 rules) so a CSP and the other headers can be set | Cloudflare states no credit card is required to start | None found for static hosting on the free plan; verify before enabling any add-on | Adds a third-party account and a Cloudflare-hosted domain (`*.pages.dev`), no purchase needed |
| Other static hosts (Netlify, Vercel and similar) | Free tiers exist | Not checked | Not checked | Not evaluated; many have usage-based paid overage or trial-to-paid conversion. Rejected by default under the $0 rule until read in full |

## Recommendation

1. The local Compose stack is the primary deliverable and needs no hosting.
2. If a public link is wanted, use **GitHub Pages** with a demo-mode build published by a GitHub Actions workflow
   (existing free allowance, no new account, no payment details). Accept that it cannot send a CSP header.
   Choose **Cloudflare Pages** instead only if response headers matter more than adding an account; do not
   enable any paid feature.
3. Do **not** buy a domain; use the provider's default `*.github.io` or `*.pages.dev` address.

## Requirements before any public publication (not done)

- Maintainer approval, and a repository visibility decision (GitHub Pages free hosting needs a public repository).
- A banner on every page: "Demonstration with synthetic data. Not a medical product."
- A check that the demo-mode build contains no secrets, internal hostnames or real data (the existing
  build-separation test covers the data-source split; add a scan for the final artifact).
- A history check of the repository for credentials before it is made or kept public.
- A workflow that publishes only on an explicit trigger, with the minimum permissions, and no stored cloud secrets.

## Sources

[GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits),
[Cloudflare Pages limits](https://developers.cloudflare.com/pages/platform/limits),
[Cloudflare Pages](https://www.cloudflare.com/developer-platform/pages/).
