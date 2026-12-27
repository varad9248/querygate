# Git Branching, Code Review & PR Standards

We use trunk-based development with short-lived feature branches off `main`. Every change merged to `main` must be deployable and covered by automated tests.

## Branch Naming

Use lowercase kebab-case prefixed by type: `feat/add-jwt-claims`, `fix/chunk-token-cap`, or `chore/update-docker-image`. Branches older than 5 business days should be rebased onto `main` or split into smaller stacked PRs.

## Pull Request Size & Review SLA

Keep PRs under 400 lines of changed code whenever possible. Reviewers must respond within one business day (24 hours) for standard PRs and within 2 hours for Sev-1 or Sev-2 hotfixes. A minimum of one approving review is required before merging to `main`, and database schema migrations require approval from a senior backend engineer.

## Commit Hygiene & Squashing

We squash-merge pull requests into `main` using Conventional Commits format (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`). CI automatically runs linting, type checks, and the unit test suite on every push. Never force-push to `main` or bypass branch protection rules.
