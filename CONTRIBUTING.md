# Contributing

To set up the app on your computer, see [Developing Sections](docs/developers.md). For how the code fits together, see [docs/development.md](docs/development.md).

If you're a new developer, you can make changes in a fork, or ask for write access to this repository on Slack, which any TA can do. PRs from forks don't get a preview.

If you're unsure whether a change fits, open an [issue](https://github.com/berkeley-cdss/sections/issues) first. Features should be useful for all courses using Sections.

## Making a change

1. Make your changes on a branch, not on `main`, in this repository or your fork.
2. Add tests with your change, and update the docs if it changes what they say. Before you push, run what CI does: the tests (see [Testing](docs/testing.md)), `flake8`, `yarn typecheck`, `yarn lint` and `yarn build`. `yarn format` formats the frontend with Prettier, which CI doesn't check.
3. Open a PR into this repository's `main`. Say what it changes and why, and name the issue it closes, if any (`Closes #123`). If its branch is in this repository, a preview is deployed to staging, and its URL is commented on the PR. A PR with a migration can't be tried there (see [Migrations and PR Previews](docs/migrations.md#migrations-and-pr-previews)).
4. To merge, the PR needs an approving review, and these checks to pass: the server, frontend, end to end and accessibility tests, flake8, and the dependency checks. flake8 fails only for syntax errors and undefined names, but also lists style problems, so look at what it says about your change.
5. Once it's merged, staging deploys the change. A branch in this repository is then deleted.

Codecov also comments on each PR, and its check fails if the PR lowers the server tests' total coverage. That check isn't required to merge, but add tests rather than ignore it.

## Guidelines

- Aim for **singular, focused updates.** If your contribution spans multiple features, consider submitting separate PRs. For complex overhauls that can't be easily split, please keep maintainers in the loop to ensure a smooth merge.
- Follow the existing **style and structure** of the code and docs.
- Use **inclusive language**, both in your documentation and code.

Some changes need something more:

- **A new page** has to be added to the accessibility audit, or its tests fail (see [a11y.md](docs/a11y.md)).
- **A new environment variable** goes in `.env.example`, both deployment workflows (`deploy-production.yml` and `pr-staging.yml`), and staging's Cloud Run service, whose variables are set by hand.
- **A script, style or font from another site** is blocked by the Content-Security-Policy (`server/security_headers.py`). Bundle it instead.
- **A new Canvas API scope** needs approval from bCourses for the production key. Read [Canvas API Keys](README.md#canvas-api-keys) before starting.

## Releases

Merging doesn't change production. To release, publish a GitHub Release with a new tag on a commit that staging has deployed, numbered after the last one (`v1.0.3`, then `v1.0.4`). Only maintainers can make these tags, and someone listed as a reviewer has to approve the deploy. See [Deploying](docs/developers.md#deploying) first, for rolling back and for when not to release.
