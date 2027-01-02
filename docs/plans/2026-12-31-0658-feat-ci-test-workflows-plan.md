---
title: Automatic Tests on Pull Requests - Plan
type: feat
date: 2026-12-31
topic: ci-test-workflows
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Automatic Tests on Pull Requests - Plan

## Goal Capsule

- **Objective:** The maintainer can see on every pull request whether the change works, without running the tests by hand, and a document edit does not wait for tests it cannot affect.
- **Means:** GitHub Actions test workflows that choose which suites to run from the files changed, and image builds that take `seldon_core` from its public repository.
- **Product authority:** This Product Contract. It replaces the deferral of a test workflow in `docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md`, under "Scope additions considered and not built".
- **Execution profile:** One pull request from a `bot` feature branch, in unit order. The executor builds, tests and opens it; the maintainer reviews and merges.
- **Stop conditions:** Stop and ask if a forecaster built from the public source fails a model-package test that the private-source build passes, or if clearing a runner-only failure would need new reference outputs or a wider tolerance.
- **Open blockers:** None.

---

## Product Contract

### Summary

Tests run on every pull request and again on `main` after each merge.
The files changed decide which suites run, and every pull request reports one overall result.
All image builds install `seldon_core` from the public `skai-institute/seldon` repository, so pull requests from forks can test the forecaster images without a secret.

### Problem Frame

The repository's only workflow builds and publishes images when a release is tagged.
Nothing in GitHub runs the tests, so a pull request reports no checks and its reviewer relies on a local run that nobody else can see.

The tests differ widely in cost.
The service suite took about 40 seconds on the maintainer's workstation and needs only Postgres.
The model-package tests need forecaster images of roughly 3 to 4 GB each.
Many merges change only the changelog or files under `docs/`, which no test reads.

Pull requests come from the `skoranda-agent` fork, and GitHub gives fork pull requests no repository secrets.
The forecaster build currently requires a token for a private repository, so it cannot run on those pull requests.

### Key Decisions

- **Run model tests only when relevant** (session-settled: user-directed -- chosen over running everything on any code change, never running them in CI, or running them only after merge: most changes cannot affect the models, and the image builds are slow). Governs R5.
- **Report, do not block** (session-settled: user-directed -- chosen over a branch rule that blocks merging on red: no repository settings change, and blocking can be added later). Governs R8, R9.
- **Use the public `seldon_core` everywhere** (session-settled: user-directed -- chosen over a CI-only switch or keeping the private repository: the tested build is then the build that ships). Governs R11, R12, R13.
- **Treat unrecognized files as code** (session-settled: user-approved -- chosen over listing the code paths: a mistake costs an extra run, not a missed test). Governs R3, R4, R5.

### Requirements

**When tests run**

- R1. Tests run when a pull request into `main` is opened and on each new commit to it, including pull requests from forks.
- R2. Tests run on `main` after each merge, using the same selection rules as pull requests.

**Which tests run**

- R3. A document is a Markdown file outside `packages/`; every other file counts as code.
- R4. A change with any code file runs the service suite, inside the service image built from that change, and the contract package's own tests.
- R5. The model-package tests run for both forecasters, reference and modular, when a change has any code file outside a named list of paths the forecast worker does not use, such as the web pages.
- R6. For each forecaster, the model-package tests cover what `run/seldonctl slim_dev worker-test` covers today.
- R7. A change with only documents runs none of these suites.

**What the pull request shows**

- R8. Every pull request reports one overall result under a stable name, whichever suites ran.
- R9. The overall result fails if any selected suite fails, is cancelled or does not finish, and passes if the only suites missing were deliberately not selected.
- R10. A reader can tell from the run which suites were selected and which were not.

**Source of `seldon_core`**

- R11. Release, CI and local builds install `seldon_core` from `skai-institute/seldon`, at the tags used today: `v1.2.0` for the reference forecaster and `v1.3.0` for the modular one.
- R12. No build needs a GitHub token, and the handling of `SELDON_CORE_READ_TOKEN` and `GH_BUILD_TOKEN` is removed.
- R13. The guides, README and comments that describe the private repository or its token match the new build.

**Releasing**

- R14. The release guide tells the maintainer to check, before tagging, that the most recent run of each suite on `main` passed: service, contract, and the model-package tests of both forecasters.

**Safety**

- R15. Test workflows use no repository secrets, have read-only repository permissions and publish no images.

### Acceptance Examples

- AE1. **Covers R3, R7, R8.** **Given** a release pull request that changes only `CHANGELOG.md`, **when** it is opened, **then** no suite runs and the overall result passes.
- AE2. **Covers R3, R5.** **Given** a pull request that changes only `packages/seldon-model-contract/SPEC.md`, **when** it is opened, **then** the contract tests run, because they read that file, and so do the service suite and model-package tests.
- AE3. **Covers R4, R5.** **Given** a pull request that changes only a web page template, **when** it is opened, **then** the service and contract tests run and the model-package tests do not.
- AE4. **Covers R5.** **Given** a pull request that changes `app/Dockerfile`, **when** it is opened, **then** all suites run, for both forecasters.
- AE5. **Covers R3, R4.** **Given** a pull request that changes `docs/guides/releasing.md` and one Python file under `app/`, **when** it is opened, **then** the suites that run are the ones the Python file alone would select.
- AE6. **Covers R9.** **Given** the modular forecaster's image fails to build, **when** the run ends, **then** the overall result fails even though that forecaster's tests never started.
- AE7. **Covers R1, R15.** **Given** a pull request from the `skoranda-agent` fork that changes the forecast worker, **when** its run is allowed to start, **then** both forecaster images build and are tested without any secret.

- AE8. **Covers R14.** **Given** a forecaster change whose model-package tests failed on `main`, followed by a template-only merge that passed, **when** the maintainer prepares a release, **then** the guide's check finds the earlier failure even though the latest overall result is green.

### Success Criteria

- A document-only pull request shows its overall result within about a minute of its run starting.
- The maintainer no longer needs a local test run to decide whether to merge.

### Scope Boundaries

- Blocking merges on a red result. R8 leaves a stable name to require if this is wanted later.
- Testing branches that have no pull request.
- Making a release tag wait for tests. A changelog-only release pull request also runs none, so the maintainer makes the check in R14 instead.
- Formatting checks such as `black`, coverage thresholds and scheduled runs.
- Changing which images are published, or the `PUBLISH_FORECASTER_IMAGE` switch.

### Dependencies / Assumptions

- The public and private repositories hold the same library code at `v1.2.0` and `v1.3.0`. A comparison on 2026-12-31 found differences only in `docs/`, `LICENSE`, `README.md`, `RELEASING.md` and `SELDONI.pdf`.
- The public copy is under the BSD 3-Clause license and the private copy under MIT. Both are permissive, but published forecaster images must carry the notice of the copy they contain.
- GitHub may hold runs from the fork until the maintainer approves them. Until then the pull request has no result, which this project treats as red.
- The switch to the public source is proven in two steps before it merges. First, both forecasters' model-package tests pass with it on a machine where the current private-source build passes; this decides whether the source is safe. Then the same tests run on a GitHub runner.
- A failure seen only on the runner may be CPU rounding. The reference package's stored outputs come from batched float32 inference and have no documented check across CPU types; `packages/seldon-modular-model/HANDOFF.md` records batched float32 breaking the same 1e-4 tolerance on some CPUs. Outputs are not re-recorded, nor a tolerance widened, without the maintainer's decision.
- Removing the `SELDON_CORE_READ_TOKEN` secret from the repository is a maintainer step. It should follow the first successful image build from the public source.

### Sources / Research

- `.github/workflows/build-image.yml`: the existing workflow, its image matrix and its build arguments.
- `app/Dockerfile`: the `service` and `worker` targets, and the token-based `seldon_core` install.
- `run/seldonctl`: the `test` and `worker-test` commands.
- `app/seldon/tests/test_packaging.py`: checks that run only inside a built image, selected by `SELDON_IMAGE_TARGET`.
- `packages/seldon-model-contract/tests/test_spec.py`: tests that read `SPEC.md`.
- `docs/guides/releasing.md`: the Actions secrets, and why the forecaster images have a publishing switch.
- The full service suite ran 735 tests in 37 seconds on 2026-12-31, with 10 skipped.

---

## Planning Contract

Product Contract preservation: changed: R5 -- the exempt list is now "paths the forecast worker does not use" rather than "paths that cannot affect a forecaster", which the maintainer confirmed with the numbers in KTD3.

### Key Technical Decisions

- KTD1. **One workflow with a selection job, suite jobs and a result job.** GitHub's own path filters leave a skipped workflow with no result, which would break R8. The selection job always runs, the suite jobs depend on its outputs, and the result job always runs last.
- KTD2. **The selection rule is a small Python script over `git diff`.** It uses the standard library only and has its own tests.
  - On a pull request it compares the merge commit with its first parent; on `main` it compares the pushed commit with the one before the push.
  - It turns rename detection off, so moving a code file to a document path still counts as a code change.
  - If the comparison cannot be made, it selects every suite.
- KTD3. **The exempt list covers code the worker does not use, and a test keeps it true.** Over the last 60 merges, 29 changed code. Exempting only templates and static files would have run the model tests for all 29; this list would have run them for 24.
  - Exempt under `app/seldon/`: `web/`, `read/`, `api/`, `mcp/`, `comparison/` and `replay/`.
  - Not exempt: `web/__init__.py` and `read/__init__.py`, which every worker process loads.
  - Exempt under `app/seldon/tests/`: test modules that the worker tests do not import.
  - Exempt elsewhere: `deploy-contract.yaml` and `.gitignore`.
  - Django's startup checks do load the web, API and chat code in a worker. A change there that stops the worker from starting also stops the service suite, which runs on every code change.
- KTD4. **CI and `run/seldonctl` call the same test scripts.** The commands now written inside `run/seldonctl` move into scripts under `app/entrypoints/`, so R6 cannot drift.
- KTD5. **Tests run in the built image with no `app/` source mounted over it.** The development compose file mounts `app/` over the image, which would hide a file missing from the image. CI runs the image directly, against a `postgres:17` service.
  - The one mount is the contract package's source, because its tests are not in the image.
- KTD6. **Only `main` runs write the layer cache.** Pull requests read it. The test builds use the release build's cache scopes and build arguments, so a release can reuse the layers that were tested. On 2026-12-31 the repository's cache was already at its 10 GB limit, with about 3 GB of it for `main` and the rest for release tags. GitHub evicts the least recently used entries first, so old tags should go first, but a slow build can be a cache miss rather than a fault.
- KTD7. **A manual run selects every suite.** The release guide has the maintainer start one on `main` before tagging, which makes the most recent run of every suite a single result (R14).
- KTD8. **New pushes cancel older pull request runs; `main` runs are never cancelled or replaced.** A dropped `main` run could hide a failure from R2.

### High-Level Technical Design

```mermaid
flowchart TB
  PR[Pull request into main] --> S
  M[Push to main] --> S
  D[Manual run] --> S
  S[Select suites from changed files] -->|any code file| V[Service image: service and contract tests]
  S -->|code outside the exempt list| R[Reference forecaster image and tests]
  S -->|code outside the exempt list| O[Modular forecaster image and tests]
  S --> G[Overall result]
  V --> G
  R --> G
  O --> G
```

How the result job decides, for each suite (R9):

| Selection job | Suite selected | Suite job ended as | Overall result |
|---|---|---|---|
| Succeeded | Yes | Success | Pass |
| Succeeded | Yes | Failure, cancelled or skipped | Fail |
| Succeeded | No | Skipped | Pass |
| Failed or cancelled | Unknown | Any | Fail |

The run passes only when every suite's row passes.

### Risks

- **Runner disk space.** A standard runner has 14 GB of storage, and a forecaster image is about 4 GB unpacked. Each forecaster is built and tested in its own job. If space still runs out, U4 frees it before the build.
- **Unpinned libraries.** `seldon_core` does not pin numpy, scipy or torchode, and changing its source line rebuilds that layer. A shift in the reference outputs could therefore come from a newer library. U1 compares the installed versions in the old and new images before blaming the source.
- **Workflows may be held in the fork.** The fork has never run one, and GitHub can hold a fork's workflows until someone enables them in its Actions tab. If the trials do not start, the maintainer has to do that.
- **PyPI name clash.** PyPI has an unrelated `seldon-core`. The install must keep naming the Git repository explicitly.

---

## Implementation Units

### U1. Install `seldon_core` from the public repository

- **Goal:** Every forecaster build works with no token.
- **Requirements:** R11, R12, R13.
- **Dependencies:** None.
- **Files:** Modify `app/Dockerfile`, `app/requirements.txt` (comment only), `docker/docker-compose.dev.yaml`, `run/seldonctl`, `.github/workflows/build-image.yml`, `packages/seldon-reference-model/pyproject.toml` (comment only), `README.md`, `docs/guides/releasing.md`, `docs/guides/plugging-in-a-model.md`, `CHANGELOG.md`.
- **Approach:**
  1. Point the install at `skai-institute/seldon` and remove the secret mount and URL rewrite.
  2. Remove the token from the compose file, `run/seldonctl` and the release workflow.
  3. Search the repository for the token names, the private repository's name and "private", and correct what remains. Leave past changelog entries and plans as they are.
  4. In the release guide, drop the token's setup step and correct the reason for the publishing switch: the code is public, and the switch itself stays.
- **Execution note:** Record the current images' model-package results and installed library versions before rebuilding, so there is a baseline to compare with.
- **Test scenarios:**
  - With no token in the environment, both forecaster images build.
  - Each image reports `seldon_core` at the expected version, installed from `skai-institute/seldon`.
  - Each image carries the public repository's BSD 3-Clause license file in the installed package's metadata.
  - Both forecasters' model-package tests pass, including the stored reference outputs, on the workstation where the private-source build passes.
  - The model package wheel's recorded digest is unchanged, so deployments do not register as new releases.
- **Verification:** The scenarios above hold, and the repository search finds no live reference to the token.

### U2. Shared test scripts

- **Goal:** One definition of what each suite runs, used locally and in CI.
- **Requirements:** R4, R6; KTD4.
- **Dependencies:** U1.
- **Files:** Create `app/entrypoints/test-service.sh` and `app/entrypoints/test-worker.sh`; modify `run/seldonctl`.
- **Approach:** Move the command sequences for `test` and `worker-test` unchanged. Each script stops at the first failure and returns its status. `run/seldonctl` keeps its actions, arguments and output.
- **Patterns to follow:** `app/entrypoints/docker-entrypoint.app.sh`.
- **Test scenarios:**
  - The service script runs the same tests as before and prints the coverage report.
  - The worker script runs all four steps for each forecaster: worker tests, image checks, the package's own tests and the conformance kit.
  - When one step fails, the script exits non-zero and later steps do not run.
- **Verification:** `run/seldonctl slim_dev worker-test` passes for both forecasters. The service script passes in a one-off container.

### U3. Suite selection

- **Goal:** Given the changed files, say which suites run.
- **Requirements:** R3, R4, R5, R7, R10; KTD2, KTD3, KTD7.
- **Dependencies:** None.
- **Files:** Create `.github/scripts/select_suites.py`, `.github/scripts/test_select_suites.py`, `app/seldon/tests/worker_unused_paths.txt` and `app/seldon/tests/test_worker_imports.py`.
- **Approach:**
  1. Keep the rule a pure function from a list of paths to a set of suites, with the Git and GitHub handling around it.
  2. Keep the exempt list in the text file, which both the script and the import test read. It sits under `app/` so that it is present in the image.
  3. Write the selected and unselected suites, with the reason, to the run's summary page.
  4. In the import test, start a fresh interpreter, set up Django, load the forecast worker command and compare the loaded modules with the exempt list. Do not run Django's startup checks there: they load the web, API and chat code, which KTD3 accepts.
- **Execution note:** Write the selection tests first; the acceptance examples are the cases.
- **Test scenarios:**
  - Covers AE1. Only `CHANGELOG.md` selects nothing.
  - Covers AE2. Only the contract package's `SPEC.md` selects every suite.
  - Covers AE3. Only a web template selects the service job and no forecaster.
  - Covers AE4. `app/Dockerfile` selects every suite.
  - Covers AE5. A document plus one Python file selects what the Python file alone selects.
  - A file in a new, unlisted directory selects every suite.
  - `app/seldon/read/__init__.py` and `app/seldon/web/__init__.py` select the forecasters; other files in `read/` and `web/` do not.
  - A code file renamed to a document path selects suites for the old path.
  - A file name with spaces or non-ASCII characters is classified correctly.
  - A missing or all-zero earlier commit selects every suite.
  - A manual run selects every suite.
  - The import test passes today, and fails when a module the worker loads is added to the list.
- **Verification:** Replaying the rule over the last 60 merges gives the counts in KTD3.

### U4. Test workflow

- **Goal:** Pull requests and `main` run the selected suites and report one result.
- **Requirements:** R1, R2, R4, R5, R8, R9, R10, R15; KTD1, KTD5, KTD6, KTD8.
- **Dependencies:** U1, U2, U3.
- **Files:** Create `.github/workflows/tests.yml`.
- **Approach:**
  1. Trigger on pull requests into `main`, pushes to `main` and manual runs. Use the ordinary pull request event, never `pull_request_target`, which would give fork code a write token.
  2. In the selection job, run the selection script's own tests, then the script.
  3. In the service job, build the service image, run the service script in it, then run the contract package's tests in the same image with that package's source mounted read-only.
  4. In the forecaster job, use one matrix entry per forecaster, with the build arguments from the release workflow and no fail-fast.
  5. Pass the containers only the settings the tests need. Docker cannot read `env/.env.default`, because its lines have spaces around the equals sign.
  6. Give every job a time limit, so a hung test fails.
  7. Name the result job `Tests passed` and keep that name stable.
- **Fork trials:** The fork's `main` has no workflows and must not be pushed, so a pull request into it would select every suite.
  1. Create a trial base branch from the finished feature branch, plus one commit that adds the trial branch to the pull request trigger.
  2. Branch each trial from that base and open its pull request into it, inside `skoranda-agent/seldon-service`.
  3. Keep the trigger commit off the feature branch.
- **Patterns to follow:** `.github/workflows/build-image.yml` for the image matrix, build context, cache scopes, action versions and header comment.
- **Test scenarios:**
  - Covers AE7. On this work's own pull request, all suites run from the fork with no secret.
  - Covers AE6. On a scratch branch in the fork, a broken modular build fails the overall result while the reference job still finishes.
  - A document-only pull request inside the fork passes with no suite run, within about a minute of starting.
  - A template-only pull request inside the fork runs the service job alone.
  - A failing service test fails the overall result.
  - A second push to a pull request cancels the first run.
- **Verification:** This work's pull request shows `Tests passed` green, and its summary lists the suites. A model-package failure seen only on the runner is handled as the Product Contract's Dependencies / Assumptions say.

### U5. Release check and contributor notes

- **Goal:** The maintainer knows what CI covers and what to check before tagging.
- **Requirements:** R13, R14; KTD7.
- **Dependencies:** U4.
- **Files:** Modify `docs/guides/releasing.md`, `README.md`, `CHANGELOG.md`.
- **Approach:**
  1. Add a step to "Cutting a release", after the changelog merge and before the tag: start a manual run on `main`, confirm it is for the commit to be tagged, and wait for `Tests passed`. Give the full `gh` commands and expected output.
  2. In the README, say what runs when, what counts as a document, and where the exempt list is.
  3. Give the local command for the contract package's tests, which `run/seldonctl` does not run.
- **Test expectation:** none -- documentation. AE8 is met by the manual run, which repeats the earlier failing suite.
- **Verification:** The commands use flags that exist in the installed `gh`, and each step names its expected result.

---

## Operational Notes

These steps belong to the maintainer, after merging:

1. Run "Build and publish images" by hand on `main` and confirm all three jobs finish green. It publishes `sha-` tags, as a manual run does today.
2. Then delete the `SELDON_CORE_READ_TOKEN` secret from `scimma/seldon-service` and revoke the token.

The first run on `main` builds both forecasters from scratch and fills the cache. Expect about 6 minutes for each build, plus the tests.

---

## Verification Contract

| Check | How | Units |
|---|---|---|
| Selection rule | `python -m unittest discover -s .github/scripts` | U3 |
| Service suite | `app/entrypoints/test-service.sh` in a one-off service container with the database running | U2, U3 |
| Contract package tests | `python -m unittest discover` over `packages/seldon-model-contract/tests` in the service image | U4 |
| Reference forecaster | `run/seldonctl slim_dev worker-test reference` | U1, U2 |
| Modular forecaster | `run/seldonctl slim_dev worker-test modular` | U1, U2 |
| Formatting | `black --check` on the new Python files | U3 |
| Workflow | A green `Tests passed` on the pull request, and the fork trials in U4 | U4 |

Do not start the alert consumer or `run/seldonctl slim_dev up` on the workstation. One-off containers with the database are enough.

## Definition of Done

- Every requirement R1 to R15 is met, and each acceptance example is shown by a test or a trial run.
- The pull request is open on `scimma/seldon-service` with `Tests passed` green. "No checks reported" counts as red.
- `CHANGELOG.md` has entries under `[Unreleased]`.
- Trial branches and pull requests in the fork are listed for the maintainer, who decides on their removal.
- No abandoned attempt, debugging step or temporary trigger is left in the diff.
