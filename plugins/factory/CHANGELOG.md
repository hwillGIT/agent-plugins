# Factory changelog

Versions up to 3.1.0 are in the `CHANGELOG.md` at the root of this repository.

## 3.2.0 — 2027-01-01

Three gaps in the gate closed.

- **Pull request check** (`templates/github/checks.yml`, installed by "factory: setup --github"): runs `tickets/checks.sh` from the base branch on every pull request. A person marks `factory checks` as required on GitHub for it to block a merge.
- **Python type errors fail the gate.** `checks.sh` ran `mypy . || true`. It now runs mypy when the project configures it, fails on errors, and fails if mypy is missing. It also says when ruff or pytest is skipped.
- **`go vet` failures fail the gate.** They used to skip `go test` and pass.
- **Locked tests**: `tickets.py ready` records the commit at the tip of `spec/<id>` as `spec_commit`; the gate fails if the ticket changes or removes a file from it.

Repositories set up earlier keep their own copy of `tickets/checks.sh`: apply the mypy and Go changes there by hand. A running ticket with an unlocked `spec/<id>` branch fails the gate until it is set to blocked and then ready.
