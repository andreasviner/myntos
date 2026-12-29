# Contributing to Myntos

Myntos is developed in the open (the source is public so anyone can read and
audit it, and self-host it), but it is **source-available, not open source**:
the license is the Elastic License 2.0 (see [LICENSE](LICENSE) and
[docs/ROADMAP.md](docs/ROADMAP.md)). That is deliberate, for two reasons:

- **Security.** Myntos holds companies' books and bilag, and files to
  Skatteetaten under a person's own ID-porten login. A change from outside can
  look harmless and not be (the xz-utils backdoor of 2024 came in through a
  contributor who had spent two years earning trust), so nothing is merged
  that the maintainer does not answer for. The license also forbids offering
  Myntos to others as a hosted service, so nobody else can run a Myntos that
  holds other people's books without the promises this one makes: data kept
  in the EEA, KI only through Løynd.
- **Low-quality AI contributions.** Open-source projects now receive a steady
  stream of AI-generated pull requests and issues: plausible, untested, often
  wrong, and cheaper to produce than to review. In bookkeeping, where one wrong
  amount is a real error in somebody's books, reviewing that stream would eat
  the time the product needs. Code is taken only under a signed CLA (below),
  which a generated drive-by pull request does not come with.

Bug reports and feature discussion are very welcome. **Code contributions are
not accepted** without a signed copyright assignment or CLA. Myntos is offered
as a hosted service, free for good, and licensed to everyone else under the
Elastic License 2.0 by its one copyright holder; code somebody else holds the
copyright to could not be licensed on those terms.

This document describes the development setup and the conventions the codebase
follows.

## Development setup

Prerequisites: Python ≥ 3.12, [uv](https://docs.astral.sh/uv/), Node ≥ 22.23.5,
[pnpm](https://pnpm.io). See [README.md](README.md#getting-started) for the
full quickstart.

```bash
cp .env.example .env

cd backend && uv sync
cd ../frontend && pnpm install

# Install the git hooks (formatting, lint, secret scanning) once:
cd .. && uv run --directory backend pre-commit install
```

## Quality gates

CI must be green. Run the same checks locally:

| Area | Command |
| --- | --- |
| Backend lint/format | `uv run ruff check .` / `uv run ruff format .` (in `backend/`) |
| Backend types | `uv run mypy src tests` |
| Backend tests | `uv run pytest` |
| Frontend tests | `pnpm test` (in `frontend/`, `ansatt/`, and `timelister/`) + `pnpm test:workers` (in `frontend/`) |
| Frontend types | `pnpm check` (in `frontend/`, `ansatt/`, and `timelister/`), `pnpm check:workers` (in `frontend/`), and `pnpm check:shared` (in `ansatt/` and `timelister/`) |
| Frontend build | `pnpm build` (in `frontend/`, `ansatt/`, and `timelister/`) |
| What search engines see | `pnpm check:seo`, after `pnpm build` |
| English i18n coverage (100%) | `pnpm check:i18n --strict` (in `frontend/`), `pnpm check:i18n` (in `ansatt/` & `timelister/`), after `pnpm build` |

## Guidelines

- **Small, focused PRs** with a clear description beat big ones.
- **Tests accompany behavior.** Accounting logic especially: ledger, MVA and
  SAF-T code needs tests before it merges.
- **No secrets, ever.** Not in code, not in tests, not in fixtures.
- **Domain language:** we use the Norwegian domain terms (bilag, hovedbok,
  mva, skattemelding) in the domain layer (they are precise legal concepts)
  and English for everything else (infrastructure, comments, docs).
- **Commit messages:** imperative mood, explain the *why* in the body when it
  isn't obvious. [Conventional Commits](https://www.conventionalcommits.org)
  prefixes (`feat:`, `fix:`, `docs:` …) are appreciated but not enforced yet.
- **Copyright in contributions:** any merged code must be covered by a signed
  CLA or copyright assignment. A DCO-only flow would leave the contributor
  holding the copyright, and the licensor could not license their code. See [docs/ROADMAP.md](docs/ROADMAP.md).
- **Legal requirements are not negotiable.** Changes touching bookkeeping
  rules (immutability of posted entries, retention, SAF-T mapping) must
  reference the relevant regulation in the PR description.
- **KI goes through the EEA plugin boundary, or it does not go.** Built-in AI
  on the hosted service attaches through the extension hooks in
  [`backend/src/myntos/ext.py`](backend/src/myntos/ext.py) and routes through
  Løynd in Norway/EU (plus Vertex AI in the EU when a company explicitly opts
  into «Ultra»), never an ad-hoc third-party LLM endpoint "just for this
  feature". A model's answer is never posted to the ledger without a person
  confirming it, and a new use must be described on [/ki/about](https://myntos.no/ki/about/)
  and in the personvernerklæring in the same PR. See
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#ki-optional-in-process-plugin-myntos-ki-løynd-by-default--vertex-ai-eu-for-ultra).
  This is about what Myntos sends. A company's own agent reading its books with
  a key the company issued is not Myntos sending anything
  ([docs/agents-and-api.md](docs/agents-and-api.md) rule 8).
- **Every feature is an API feature, and teaches agents, both ways.** The
  route under `/api/v1` comes first and the page is its first client. Every
  route has an OpenAPI description (its docstring) written for someone who has
  never kept Norwegian books. In the same PR the feature has a skill in
  `docs/agents/skills/` (for an agent working through the API) and help
  articles in `docs/agents/help/` (for an AI helping a person use the page,
  with its exact labels), all listed in `docs/agents/llms.txt`. A renamed
  button or a new step on a page updates the articles that name that page.
  Every route also declares what a key may do with it (`openapi_extra=KEY_READ`,
  `key_write("…")`, `key_post("…")`, `key_send("…")`, or `KEY_PREVIEW` from
  `myntos.api.deps`; `key_post` for anything that cannot be undone and
  `key_send` for anything that leaves Myntos, with the bokmål a person approves
  when the request waits on `/godkjenning/`), or is listed in `_NOT_FOR_AGENTS`
  with the reason no key may. A route that says nothing is closed to keys.
  `backend/tests/test_agent_surface.py` fails a route, or a page, without all
  of this. An AI agent's `key_send` always waits for human approval (and ID-porten
  login where Skatteetaten requires it); only an owner-created, IP-bound
  invoicing integration key (`FAKTURA_INTEGRATION`) may send invoices directly.
  No key may move money, change a kontonummer, manage access, or approve
  requests. See [docs/agents-and-api.md](docs/agents-and-api.md) and
  [docs/agents/README.md](docs/agents/README.md).

## Reporting bugs and proposing features

Open a GitHub issue or email [kontakt@myntos.no](mailto:kontakt@myntos.no) if
you spot a bug or anything strange. For security problems, **do not** open an
issue. Email [kontakt@myntos.no](mailto:kontakt@myntos.no) or follow
[SECURITY.md](SECURITY.md).

## Conduct

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md)
(Contributor Covenant 3.0). Report a problem to conduct@myntos.no.
