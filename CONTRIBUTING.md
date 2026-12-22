# Contributing to SquadOpt

Thanks for your interest in SquadOpt. This guide covers what you need to sign, how to set up a development environment, and how pull requests get reviewed.

## Contributor License Agreement

Before a pull request from an outside contributor can be merged, its author must sign the [Contributor License Agreement](CLA.md). You keep the copyright in your work. The CLA gives the project the right to distribute your contribution under the [AGPL](LICENSE) and under the commercial license described in the [README](README.md#commercial-license), and to relicense it later.

Signing takes one click, through [CLA Assistant](https://cla-assistant.io):

1. Open your pull request. CLA Assistant comments on it with a link, and its `license/cla` check stays pending until every commit author has signed.
2. Read [CLA.md](CLA.md), follow the link, sign in with GitHub and accept the agreement.
3. The check turns green. You sign once, and it covers your later pull requests too. If the check doesn't update, use the "recheck" link in CLA Assistant's comment.

Every commit author on the pull request needs to sign, so make sure your commits use an email linked to your GitHub account.

Maintainers: the check comes from the CLA Assistant GitHub App, set up once at [cla-assistant.io](https://cla-assistant.io) for this repository, with the text of [CLA.md](CLA.md) in a GitHub Gist. Signatures are stored by CLA Assistant, not in this repository. If CLA.md changes, update the Gist too.

## Before you start

- For anything bigger than a small fix, open an issue first with the [bug report](.github/ISSUE_TEMPLATE/bug_report.md) or [feature request](.github/ISSUE_TEMPLATE/feature_request.md) template, so the approach can be agreed on before you write code.
- Branch from `dev` and open your pull request against `dev`.

## Development setup

The [README](README.md) has everything you need:

- [Prerequisites](README.md#prerequisites): Docker, uv, bun and lefthook.
- [Running SquadOpt](README.md#running-squadopt): locally with uv and bun, with Docker Compose, on Kubernetes with k3d, or with Tilt.
- [All mise tasks](README.md#all-mise-tasks) for running, testing, linting and formatting each package.
- [Configuration](README.md#configuration) for the environment variables.

Run `mise run hooks-install` once after cloning. The pre-commit hooks run ruff, ty and biome on the files you stage. Don't bypass them with `--no-verify`.

Code conventions (typing, docstrings, module boundaries) are in [CLAUDE.md](CLAUDE.md). The main ones:

- The `optimizer` package holds the OR model and stays free of HTTP and I/O. The `backend` package holds the API and stays free of OR logic.
- Use `X | None`, not `Optional[X]`.
- Google-style docstrings on public top-level functions and classes only.
- Comments explain why, not what.

## Making a change

1. Add or update tests with your change: pytest in `optimizer/tests/` or `backend/tests/`, Playwright in `frontend/e2e/` for UI flows.
2. Run the checks for the packages you touched:

   | Package | Commands |
   |---------|----------|
   | optimizer | `mise run test-optimizer ::: typecheck-optimizer ::: lint-backend` |
   | backend | `mise run test-api ::: typecheck-backend ::: lint-backend` (needs Postgres: `mise run infra`) |
   | frontend | `mise run lint-frontend` and `bun run --cwd=frontend build` |

3. Write commit messages as `<type>: <imperative summary in lower case>`, where the type is `feat`, `fix`, `refactor`, `test` or `docs`, for example `fix: count alternative differences in assignments, not people`.
4. In the pull request description, link the issue it resolves (`Closes #123`) and explain what changed and how you tested it.

## How pull requests are reviewed

- [CI](README.md#continuous-integration) runs lint, type checks, tests and the frontend build on every pull request. All jobs must pass.
- The `license/cla` check must pass.
- The maintainer reviews the change for correctness, scope and the conventions above, and may ask for changes. Push follow-up commits to the same branch; the checks run again.
- Once approved, the maintainer merges the pull request into `dev`.
