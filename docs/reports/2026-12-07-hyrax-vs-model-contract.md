# Should hyrax replace the SELDON model contract?

**Summary.** No. Hyrax should not replace the SELDON model contract
(`packages/seldon-model-contract/SPEC.md`), wholly or in part. The grade is
**Reject** for that role. Hyrax and the contract do different jobs: the
contract defines how the service runs model packages that other teams own, and
hyrax is a research framework for building and training models. A model team
can still use hyrax on its own side of the contract and ship the result as a
contract package. No code changes follow from this report.

- **Question:** should hyrax, from LINCC Frameworks, replace all or part of the
  v1.0 model contract between seldon-service and model packages?
- **Assessed:** 2026-12-07, against `main` at `e86c179` and hyrax 0.13.3.
- **Grade:** Reject as a replacement. Hyrax remains an option for a model team
  to use inside its own package.

## The two things being compared

**The contract** (`packages/seldon-model-contract/SPEC.md`, version 1.0) is the
agreement between the service and model packages that other teams own. It
covers prediction time only:

- how the service finds an installed model: the `seldon.model_packages`
  entry-point group (SPEC.md section 2);
- the light-curve packet the service sends: survey, band, time, flux,
  flux_err, zero_point and detected for each point (section 3);
- the heads a package declares, with input templates the service resolves per
  object (sections 4 and 5), and four output kinds (section 6);
- per-object refusals and caveats drawn from fixed vocabularies (sections 8
  and 9);
- version checks between service and package (section 1), and a conformance
  kit that model teams run in CI (section 12).

The contract package depends only on the Python standard library
(`packages/seldon-model-contract/pyproject.toml`: `dependencies = []`).

**Hyrax** (LINCC Frameworks; PyPI version 0.13.3, released 2026-12-01; MIT
licence) is a framework for building models. It does data loading through
user-written dataset classes, training with PyTorch and pytorch-ignite, batch
inference into Lance storage, vector databases, UMAP and plots. It is used
mainly from Jupyter, with a command-line interface for HPC and Slurm. It works
with images, light curves and spectra, and ships a TS2Vec model for learning
time-series representations.

## Why hyrax cannot replace the contract

Hyrax has no counterpart to any part of the contract:

- **No way to find a separately installed model.** A hyrax model is a
  `torch.nn.Module` marked with `@hyrax_model`, kept in an in-process registry
  or named by its Python import path in a TOML config file. Hyrax's
  `pyproject.toml` declares only a console script, not an entry-point group
  for plugins.
- **No input or output format.** Hyrax declares no schema for survey, band,
  flux or zero point, and has no heads, output kinds, refusals, caveats or
  version checks. Its inference outputs are tensors and latent vectors.
- **No deployment support yet.** Its scaling and deployment docs page was
  removed because it had no content (hyrax issue #844). Where models from
  outside hyrax should live is still an open question (#502).

So no part of the contract could be handed to hyrax. The one overlap is
`infer_stream` with a Kafka dataset. That overlaps the service's own alert
intake and forecasting, not the contract. It is new (in the 0.12 to 0.13
releases) and can be called only from Python code, not from the command-line
interface.

## What switching would cost

**It would reverse two approved design decisions** in
`docs/plans/2026-11-16-0635-feat-model-integration-contract-plan.md`:

- KTD1 (line 199) made the contract a standard-library-only distribution, so
  that any model team can depend on it without version conflicts. It was chosen
  over having model teams run their models as network services.
- KTD2 (line 200) runs each model package in its own worker image, because
  separately shipped packages can pin different torch versions.

Hyrax has 41 required dependencies and no smaller core install. They include
torch, torchvision, pytorch-ignite (pinned to `<=0.5.5`), mlflow, onnx,
onnxruntime, chromadb, qdrant-client, lancedb, holoviews, umap-learn, lsdb and
confluent-kafka. Building the contract on hyrax would force every model team
onto hyrax's torch version and all of those packages.

**It would go against the project strategy.** `STRATEGY.md:42-44` says this
repo does no retraining or model evolution, and that every model is used at a
pinned release from the team that owns it. Most of what hyrax offers is for
training and exploration.

**The code that would change:**

- 13 imports of `seldon_model_contract` in 10 service modules: intake, the
  forecasting worker and store, deployments, services, and the read paths;
- 9 test files that import it;
- the storage migrations `0005_model_contract_schema.py` and
  `0006_copy_outcomes.py`, whose tables follow the contract's shape;
- `deploy-contract.yaml`, the worker image build in `app/Dockerfile`, and
  `docs/guides/plugging-in-a-model.md`.

The last change to this boundary, scimma/seldon-service#13 to #15, took three
PRs and included a step that cannot be undone (dropping the stored latent
values; plan KTD8).

**Hyrax is not stable yet.** It is marked Beta on PyPI, is before 1.0, and has
had a minor release about every month since March 2025, with no stated promise
of a stable interface. Its model interface is still changing: issue #457 asks
for a model base class, and renamed methods still carry compatibility code for
the old names. The contract is meant to be the part model teams can rely on
not changing.

## What the current contract costs

No evidence was found of a problem with the contract itself: no TODO or FIXME
notes near it, no GitHub issues, and no open PRs on scimma/seldon-service. The
open problems on DEV are operational: forecaster memory (fixed in
ncsa-caps-rse/seldon-k8s-gitops!10) and the forecast-comparison page loading
every flux forecast at once. A framework change would fix neither.

## Where hyrax could fit

A model team, including the SELDON team, could train or explore with hyrax and
ship the result as a contract package. The contract allows this: a package may
depend on hyrax. Hyrax would then be installed only in that package's worker
image, which would make the image much larger.

A lighter option is to export the trained model with hyrax's ONNX export and
call it from `predict()` without hyrax installed at prediction time.

Both options are inferences from the evidence. No project was found doing
either.

## What would change this verdict

- Hyrax adds a versioned, lightweight way to package separately owned models
  (entry points or similar, declared inputs and outputs, refusals) and promises
  a stable interface at 1.0.
- The project decides to train or change models in this repo, which would mean
  changing `STRATEGY.md`.
- A model team's package turns out to need hyrax at prediction time. Even
  then, the question would be the worker image's size and dependencies, not the
  contract.

## Evidence and its limits

**Project sources** (read from the repository):

- `packages/seldon-model-contract/SPEC.md` and `pyproject.toml`;
- `docs/plans/2026-11-16-0635-feat-model-integration-contract-plan.md`
  (KTD1, KTD2, KTD8);
- `STRATEGY.md:42-44`;
- import counts from a search of `app/seldon`;
- scimma/seldon-service#13, #14 and #15.

No earlier decision on hyrax, LINCC Frameworks, or other model frameworks
(MLflow, ONNX, BentoML) was found in the docs, the git history, or the GitHub
tracker.

**Hyrax sources** (fetched 2026-12-07):

- repository: <https://github.com/lincc-frameworks/hyrax>, including
  `pyproject.toml`, `src/hyrax/models/model_registry.py`,
  `src/hyrax/plugin_utils.py`, `src/hyrax/verbs/infer_stream.py` and
  `src/hyrax/model_exporters.py`;
- releases: <https://github.com/lincc-frameworks/hyrax/releases>;
- PyPI metadata: <https://pypi.org/pypi/hyrax/json>. The version, Beta status,
  licence, required dependencies, and the absence of an entry-point group were
  checked against both PyPI and the repository;
- documentation: <https://hyrax.readthedocs.io/en/latest/>;
- issues #457, #502, #844 and #1072 on the hyrax repository.

**Limits:**

- Two findings rest on not finding something in hyrax's source, docs and
  issues, not on an exhaustive search: that no one runs hyrax inside a
  production service, and that it has nothing comparable to the contract.
- seldon-service has no LICENSE file, so licence compatibility was not checked
  formally. Hyrax's MIT licence would not normally be a barrier.
