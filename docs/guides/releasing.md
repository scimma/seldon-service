# Releasing seldon-service

A release is a `v*.*.*` tag on `main`. The tag runs
`.github/workflows/build-image.yml`, which builds three images and pushes them,
public, to the GitLab registry of `ncsa-caps-rse/seldon-k8s-gitops`:

| Image | Dockerfile target | Runs |
|---|---|---|
| `registry.gitlab.com/ncsa-caps-rse/seldon-k8s-gitops/service` | `service` | web pages and API, consumer, metrics sidecar |
| `registry.gitlab.com/ncsa-caps-rse/seldon-k8s-gitops/forecaster-reference` | `worker` | the reference model's forecaster |
| `registry.gitlab.com/ncsa-caps-rse/seldon-k8s-gitops/forecaster-modular` | `worker` (with `MODEL_PACKAGE=seldon-modular-model`, `SELDON_CORE_REF=v1.3.0`) | the seldon-modular-model forecaster |

Each gets the tags `<major>.<minor>.<patch>`, `<major>.<minor>`, and
`sha-<short sha>`. Deploying a release is a separate, reviewed change to the
gitops repository's `values-dev.yaml`; see that repository's
`docs/releasing.md`.

## One-time setup: the two Actions secrets

The workflow needs two repository secrets on `scimma/seldon-service`. Setting
them needs admin rights on the repository.

1. **GitLab deploy token.** In GitLab, open `ncsa-caps-rse/seldon-k8s-gitops`,
   then Settings > Repository > Deploy tokens > Add token. Name it
   `seldon-service-ci`, leave the expiry empty or set one you will track, and
   tick `read_registry` and `write_registry`, nothing else. Copy the username
   and the token shown once. GitLab cannot change a deploy token's scopes
   later; a token with the wrong scopes has to be replaced.

   Both scopes are needed even though the project is public. Before it writes
   a tag, the client checks which layers and tags already exist, and the
   registry counts those checks as pulls. A token with `write_registry` alone
   is granted `push` but not `pull`: it logs in and uploads layers, then the
   tag write fails with `insufficient_scope: authorization failed` (from
   buildx) or `denied: requested access to the resource is denied` (from
   `docker push`).
2. **Store them.** From a checkout of `scimma/seldon-service`, with `gh` logged
   in as an account with admin rights on it:

   ```console
   $ gh secret set GITLAB_REGISTRY_USER --repo scimma/seldon-service
   ? Paste your secret: ****
   ✓ Set Actions secret GITLAB_REGISTRY_USER for scimma/seldon-service
   $ gh secret set GITLAB_REGISTRY_TOKEN --repo scimma/seldon-service
   $ gh secret list --repo scimma/seldon-service
   GITLAB_REGISTRY_TOKEN   ...
   GITLAB_REGISTRY_USER    ...
   ```

   `gh secret set` reads the value from the prompt, so it never lands in your
   shell history.

The gitops project must be public: the GitLab registry inherits the project's
visibility, and the cluster pulls anonymously.

## Publishing the forecaster images

Each forecaster image contains the SkAI team's `seldon_core` library, which is
public under the BSD 3-Clause license, and a trained checkpoint. The workflow
always builds it, but pushes it only when the repository variable `PUBLISH_FORECASTER_IMAGE` is
`true`. Until then every run publishes the service image alone. Set the
variable only after the SkAI team has agreed to a public forecaster image:

```console
$ gh variable set PUBLISH_FORECASTER_IMAGE --repo scimma/seldon-service --body true
✓ Created variable PUBLISH_FORECASTER_IMAGE for scimma/seldon-service
$ gh variable list --repo scimma/seldon-service
PUBLISH_FORECASTER_IMAGE  true  ...
```

Once pushed and pulled, a public image cannot be taken back.

Before the first push, try the workflow without a tag: Actions >
"Build and publish images" > Run workflow on `main`. It publishes
`sha-<short sha>` tags only, and the forecaster image only when the variable
above is set. Check that the published images pull without logging in:

```console
$ docker logout registry.gitlab.com
$ docker pull registry.gitlab.com/ncsa-caps-rse/seldon-k8s-gitops/service:sha-<short sha>
... Status: Downloaded newer image ...
```

## Cutting a release

1. On `main`, move the `[Unreleased]` entries in `CHANGELOG.md` under a new
   `## [<version>] - <YYYY-MM-DD>` heading, and merge that change.
2. Run every test suite on the commit you will tag. Changes run only the
   suites they need, so the last run on `main` may have skipped some, and a
   failing suite does not stop a merge or a tag. A run started by hand runs them
   all. The first two commands must print the same commit:

   ```console
   $ cd seldon-service
   $ git switch main && git pull --ff-only upstream main
   $ git rev-parse HEAD
   $ gh api repos/scimma/seldon-service/commits/main --jq .sha
   $ gh workflow run tests.yml --repo scimma/seldon-service --ref main
   $ gh run list --repo scimma/seldon-service --workflow tests.yml \
       --event workflow_dispatch --limit 1 --json databaseId,headSha,status
   [{"databaseId":<run id>,"headSha":"<the same commit>","status":"in_progress"}]
   $ gh run watch <run id> --repo scimma/seldon-service --exit-status
   ```

   The new run can take a few seconds to appear in the list. Go on only when
   its `headSha` is the commit above and `Tests passed` is green.
3. Tag that commit and push the tag:

   ```console
   $ git tag -a v<version> -m "v<version>"
   $ git push upstream v<version>
   ```

4. Watch the workflow: `gh run list --repo scimma/seldon-service --workflow
   build-image.yml --limit 1`. All three matrix jobs must finish green.
5. Pull each image by its new tag, as above, to confirm it is public.

A release that changes a model package's version needs its heads enabled
after the new forecaster first registers (`model_heads enable`); the gitops
repository's release runbook covers that step.
