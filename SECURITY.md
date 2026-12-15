# Security Policy

Myntos handles accounting data and credentials for Norwegian government
APIs. We take every report seriously.

## Reporting a vulnerability

**Please do not open a public issue for security problems.**

Email **[kontakt@myntos.no](mailto:kontakt@myntos.no)** or use GitHub's private
vulnerability reporting ("Report a vulnerability" under the repository's
*Security* tab). We aim to acknowledge reports within 72 hours and to ship a fix
or mitigation within 90 days, with credit to the reporter unless you prefer
otherwise.

## Scope

In scope:

- The backend API (`backend/`), including auth, storage and integration code
- The web frontends (`frontend/`, `ansatt/`, `timelister/`)
- The Cloudflare inbound email worker (`infra/cloudflare/email-worker/`)
- CI/CD and supply-chain issues in this repository

Out of scope:

- Skatteetaten, Altinn and Maskinporten themselves (report to the respective
  service owners)
- Vulnerabilities requiring a compromised developer machine

## Handling of secrets

- No credentials, tokens or private keys are ever committed. `.gitignore`
  excludes `.env` and `secrets/`, and gitleaks runs in pre-commit.
- Maskinporten private keys must live outside the repo (or in the gitignored
  `secrets/` directory) and be referenced by path via `.env`.
- If you find a leaked secret in the history: report it privately (above) so
  it can be rotated in Samarbeidsportalen before public disclosure.

## Baseline measures in this repository

- Locked dependencies (`uv.lock`, `pnpm-lock.yaml`) audited in CI (`pip-audit`,
  `pnpm audit --prod`) with Dependabot security alerts
- gitleaks secret scanning in pre-commit
- Weekly OpenSSF Scorecard supply-chain security checks
  (`.github/workflows/scorecard.yml`) with SHA-pinned GitHub Actions and SARIF
  results uploaded to GitHub Code Scanning
- Security headers on all API responses; the OpenAPI document is public at
  `/api/v1/openapi.json` (the source is public too, and agents and developers
  build against it), while the interactive `/docs` page is off in production
- Transport security: TLS 1.3 with hybrid post-quantum key exchange
  (`X25519MLKEM768`, RFC 10024 / NIST FIPS 203), HSTS, and HTTP/3 across web
  frontends and API (and by default in self-hosted Caddy 2 deployments)
- Least-privilege Maskinporten scopes; tokens cached in memory only
