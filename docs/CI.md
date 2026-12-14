<!-- The generated block below does not wrap its prose, so the line-length
     rule is off for this file. -->
<!-- markdownlint-disable MD013 -->

<!-- BEGIN GENERATED CI DESCRIPTION -->

This section is generated from the workflow files in `.github/workflows/`. Do not edit between the two marker lines: a change here is refused the next time it is regenerated. Anything outside the markers is kept as written.

## What CI does

- When commits are pushed to `master` →
  - the "CI / Pre-commit checks" check runs
  - the "CI / Build" check runs (only when its condition holds)
  - the "CI / Semgrep" check runs
  - the "CI / OSV-Scanner" check runs
  - the "CI / DAST (ZAP baseline)" check runs
  - the "CI / CI gate" check runs (after "Pre-commit checks", "Build", "Semgrep", "OSV-Scanner" and "DAST (ZAP baseline)" finish; only when its condition holds)
  - the "CI / Release image" check runs (after "Pre-commit checks", "Semgrep", "OSV-Scanner" and "DAST (ZAP baseline)" finish; only when its condition holds)
- When a tag matching `backend/v*` or `frontend/v*` is pushed →
  - the "CI / Pre-commit checks" check runs
  - the "CI / Build" check runs (only when its condition holds)
  - the "CI / Semgrep" check runs
  - the "CI / OSV-Scanner" check runs
  - the "CI / DAST (ZAP baseline)" check runs
  - the "CI / CI gate" check runs (after "Pre-commit checks", "Build", "Semgrep", "OSV-Scanner" and "DAST (ZAP baseline)" finish; only when its condition holds)
  - the "CI / Release image" check runs (after "Pre-commit checks", "Semgrep", "OSV-Scanner" and "DAST (ZAP baseline)" finish; only when its condition holds)
- When a pull request targeting `master` is opened, updated with new commits or reopened →
  - the "CI / Pre-commit checks" check runs
  - the "CI / Build" check runs (only when its condition holds)
  - the "CI / Semgrep" check runs
  - the "CI / OSV-Scanner" check runs
  - the "CI / DAST (ZAP baseline)" check runs
  - the "CI / CI gate" check runs (after "Pre-commit checks", "Build", "Semgrep", "OSV-Scanner" and "DAST (ZAP baseline)" finish; only when its condition holds)
  - the "CI / Release image" check runs (after "Pre-commit checks", "Semgrep", "OSV-Scanner" and "DAST (ZAP baseline)" finish; only when its condition holds)
- On a schedule, every Monday, at 06:17 UTC (`17 6 * * 1`) →
  - the "Image scan / Scan image" check runs
- When someone starts the `Image scan` workflow by hand →
  - the "Image scan / Scan image" check runs

## Details

### CI (`ci.yml`)

Runs on:

- `push`
  - Branches: `master`
  - Tags: `backend/v*` and `frontend/v*`
- `pull_request`
  - Branches: `master`

#### Pre-commit checks (`precommit`)

- What it does: Pre-commit checks
- Matrix:
  - `python-version`: `3.12` and `3.14`

#### Build (`build`)

- What it does: Build
- Runs only when: `${{ !startsWith(github.ref, 'refs/tags/') }}`

#### Semgrep (`semgrep`)

- What it does: Semgrep

#### OSV-Scanner (`osv-scanner`)

- What it does: OSV-Scanner

#### DAST (ZAP baseline) (`dast`)

- What it does: DAST (ZAP baseline)

#### CI gate (`gate`)

- What it does: CI gate
- Waits on: `precommit`, `build`, `semgrep`, `osv-scanner` and `dast`
- Runs only when: `${{ always() }}`

#### Release image (`release`)

- What it does: Release image
- Waits on: `precommit`, `semgrep`, `osv-scanner` and `dast`
- Runs only when: `${{ startsWith(github.ref, 'refs/tags/backend/v') || startsWith(github.ref, 'refs/tags/frontend/v') }}`

### Image scan (`image-scan.yml`)

Runs on:

- `schedule`
  - every Monday, at 06:17 UTC (`17 6 * * 1`)
- `workflow_dispatch` — started by hand

#### Scan image (`scan`)

- What it does: Scan image
- Matrix:
  - `component`: `backend` and `frontend`

<!-- END GENERATED CI DESCRIPTION sha256:eea555fe76d1b05a -->

## Keeping the weekly Image scan running

GitHub disables a scheduled workflow in a public repository after 60 days with no repository activity, so the weekly Image scan stops when the repository goes quiet; re-enable it from the Actions tab or with `gh workflow enable image-scan.yml`.
