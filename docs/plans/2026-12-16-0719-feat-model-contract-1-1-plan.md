---
title: Model Contract 1.1 - Plan
type: feat
date: 2026-12-16
topic: model-contract-1-1
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Model Contract 1.1 - Plan

## Goal Capsule

- **Objective:** A model team outside the service team can state its package's survey and band coverage, the requests it cannot serve, truncated input, validated ranges, and uncertainty calibration in contract terms the conformance kit checks, without inventing codes, names, or free-text workarounds.
- **Product authority:** This Product Contract. `packages/seldon-model-contract/SPEC.md` (version 1.0) stays normative for everything this plan does not change. This plan covers the contract-vocabulary area of the outside-team friction log (items 6, 7, 8, 9, 11); contract distribution, the public build path, and guide/reference accuracy fixes are not active scope (see How This Work Fits Together).
- **Means:** A version-tagged vocabulary and registry inside the contract package, optional head-declaration fields, and kit checks keyed to each package's declared minor version (KTD2, KTD3, KTD5).
- **Execution profile:** One pull request from a feature branch pushed to the `bot` remote, opened on `scimma/seldon-service`; units U1 to U6 in dependency order.
- **Stop conditions:** Stop and report if a 1.0 package (the current reference or a 1.0 stub) fails the 1.1 kit or stops registering on a 1.1 service, or if the reference forecaster image cannot be built from the branch.
- **Who finishes:** `ce-work` implements and verifies, including the reference image checks run under the no-consumer rule. The maintainer reviews and merges, then re-enables the new reference release's heads after deploy.
- **Product Contract preservation:** changed: R13 — the reference declares only its minimum points and leaves maximum points and maximum evaluation span undeclared, by user decision during planning (see Key Decisions); R6 — the evaluation span starts at the earliest accepted point, by user decision in plan review, to match how the kit measures it (KTD6). Otherwise unchanged; the deferred questions are answered in the Planning Contract.
- **Open blockers:** None.

---

## Product Contract

### Summary

Contract 1.1 adds a kit-enforced registry of survey names and band spellings, a refusal code for requested inputs a package cannot serve, and a `truncated_light_curve` caveat. Each head may optionally declare its validated range, whether its scalar uncertainty is calibrated, and the bands it can produce, and the kit checks a package's caveats against its declared validated range. The reference package adopts 1.1 as the worked example, and the guide explains the additions and how to ask for new vocabulary.

### Problem Frame

The first package built from outside the service team, `seldon-modular-model` 1.0.0, kept a friction log against contract 1.0 (`docs/contract-package/friction-log.md` in the seldon-modular-model repository). Five of its twelve items share one cause: the contract has no words for situations a real model meets, and the kit fails any word the contract does not define.

So each team improvises. Survey names beyond `lsst`, `ztf` and `roman` are undefined, so the modular package chose `ps1` and `des` and the reference chose `jwst`, with nothing to stop two packages or a broker from spelling the same filter differently. A requested band the package cannot produce gets `unknown_band` from the reference and `incompatible_checkpoint` from the modular package. A model trained on at most 256 points has no caveat to report that it cut a longer curve, and an invented one would fail the kit. A redshift head with weakly calibrated uncertainty can say so only in free text. And no package states the training span behind `eval_span_beyond_training`, so the reference never emits it and the modular team had to measure ELAsTiCC itself to pick a threshold.

The result is products whose limits are hidden or labelled inconsistently. That is the failure contract section 9 forbids, and the friction it creates grows with every outside team.

### Key Decisions

- **The service team keeps control of the vocabulary.** New codes, surveys, and bands arrive only through contract minor versions. (session-settled: user-directed — chosen over package-namespaced extension codes and an advisory registry the kit only warns about: one vocabulary across packages and brokers is worth outside teams waiting for a minor release.) Governs R2, R3.
- **The registry covers bands as well as surveys.** (session-settled: user-directed — chosen over a survey-only registry and enforced surveys with advisory bands: spelling drift happens at the band level, such as DES `Y` versus LSST `y`.) Governs R1, R2.
- **An unservable request gets its own refusal code; `unknown_band` keeps its 1.0 meaning.** (session-settled: user-directed — chosen over widening `unknown_band`: keeps an operator misconfiguration distinguishable from an object with no usable data.) Governs R4.
- **Validated ranges are declared by the package and reported by the package in caveats.** (session-settled: user-directed — chosen over caveats only, with ranges left in hand-off notes, and over declaration only, with the service deriving caveats: ranges become visible and checkable, and the service still never interprets model behavior.) Governs R5, R6, R9.
- **Calibration is a declared head property, not a per-product caveat.** It does not vary by object, so repeating it on every product adds noise. Governs R7.
- **1.1 is the package-side cut.** Everything an outside team writes against lands now; service-side use of the new declarations follows without a contract change. (session-settled: user-directed — chosen over a vocabulary-only 1.1, one plan shipped as two releases, and everything at once: unblocks outside teams without waiting on site and intake work.) Governs R12.
- **Producible bands are declared in 1.1, though the service's enable-time check waits.** The field is something packages write, so deferring it would force a 1.2 just to add it. (session-settled: user-approved — chosen over deferring the field along with the check: avoids a contract version for one optional field.) Governs R8.
- **The reference declares only the range it can stand behind.** It declares its minimum of 32 points and no maximum points or maximum evaluation span, so its behavior on long light curves stays as it is today. (session-settled: user-directed — chosen over truncating to 256 points, adding a "more points than validated" caveat, and supplying a span value: no change to live products, and nothing in the repository measures the training span.) Governs R13.

### Requirements

**Survey and band registry**

- R1. The contract carries a registry of survey names and, for each survey, its band spellings. The initial registry covers `lsst`, `ztf`, `roman`, `ps1`, `des` and `jwst`, with the band spellings the reference package, the modular package, and service broker intake already use.
- R2. The kit fails a 1.1 package whose `accepted` pairs, head band inputs, or producible bands name a survey or band outside the registry.
- R3. Adding a survey or band to the registry is a contract minor version, like adding a code.

**Refusal and caveat vocabulary**

- R4. A new refusal code means a requested input (a band today, any input kind later) is one the package cannot serve, such as a band outside the head's producible bands. `unknown_band` keeps its 1.0 meaning: no observed point is in an accepted pair. `incompatible_checkpoint` narrows to the carried model being unable to serve the request for reasons other than a requested input. `untrained_band` stays a caveat on a product for a band the package can produce but has no training data for.
- R5. A new caveat, `truncated_light_curve`, marks a product computed from fewer points than the object has because it had more than the model's validated maximum. Its detail carries `n_observations` and `max_points`.

**Declared head properties**

- R6. A head may declare a validated range: minimum points, maximum points, and maximum evaluation span in days, each optional. Points count the well-formed points in accepted pairs, detections and non-detections alike. Evaluation span is the time from the earliest of those points to the latest requested time. `SPEC.md` section 9 states both definitions beside the caveats they trigger.
- R7. A head whose output kind is `scalar` may declare whether its uncertainty is calibrated.
- R8. A head may declare the `[survey, band]` pairs it can produce.
- R9. When a head declares part of a validated range, the kit fails a package that returns a product outside that range without the matching caveat: `sparse_light_curve` below minimum points, `eval_span_beyond_training` past the maximum evaluation span. Above maximum points, a product must be computed from at most that many points and carry `truncated_light_curve`. A refusal satisfies the check in every case.

**Versioning and compatibility**

- R10. The contract version becomes 1.1. Every declaration addition is optional, so a 1.0 package passes the 1.1 kit and runs on a 1.1 service unchanged.
- R11. The kit checks each package against the vocabulary, registry, and declaration rules of the minor version the package declares, not the kit's own version.
- R12. The service deploys and runs 1.1 packages, treats the new codes as known vocabulary rather than logging them as unknown, and keeps the declared head properties available for the deferred service work.

**Reference package and guide**

- R13. `seldon-reference-model` declares 1.1, uses registered survey and band names, uses the R4 refusal code for requested bands outside its producible bands, and declares its producible bands and its minimum of 32 points on every head. It declares no maximum points or maximum evaluation span, so it neither truncates nor emits `eval_span_beyond_training`.
- R14. `docs/guides/plugging-in-a-model.md` explains the registry, the new refusal code and caveat, the narrowed `incompatible_checkpoint`, and the declared head properties. It says where a model team gets values for its validated range, and how an outside team asks for a new survey, band, or code.

### Acceptance Examples

- AE1. **Covers R2, R10, R11.** **Given** a package whose `accepted` list includes a pair with an unregistered survey, **when** it declares contract 1.0, **then** the 1.1 kit passes it as the 1.0 kit did; **when** the same package declares 1.1, **then** the kit fails it and names the unregistered pair.
- AE2. **Covers R4.** **Given** an operator enables a flux head with a requested band the package cannot produce, **when** the package runs, **then** that head's outcome for each object is a refusal with the R4 code, not `unknown_band`. **Given** an object whose observed points are all in unaccepted pairs, **then** the refusal is still `unknown_band`.
- AE3. **Covers R5, R6, R9.** **Given** a head that declares a maximum of 256 points, **when** an object with 300 points is sent, **then** the package either refuses it or returns a product computed from at most 256 points that carries `truncated_light_curve` with `n_observations` 300 and `max_points` 256, and the kit fails a product without that caveat.
- AE4. **Covers R9.** **Given** a head that declares no validated range, **then** the kit runs no range check on it, and the package's 1.0 behavior still conforms.
- AE5. **Covers R10, R12.** **Given** a service updated to 1.1, **when** the existing 1.0 reference release is deployed, **then** it deploys and runs as before.

### Success Criteria

- The modular-model package can move to 1.1 using only contract vocabulary: the R4 code instead of `incompatible_checkpoint`, `truncated_light_curve` for its 256-point cut, a declared calibration flag for its redshift head, and registered `ps1` and `des` names. The 1.1 kit passes it.
- Each of friction-log items 6, 7, 8, 9 and 11 maps to a requirement that closes it.

### Scope Boundaries

- The service checking an operator's input overrides against declared producible bands when a head is enabled is deferred to service follow-up work. Until then, R4 refusals are the signal.
- Showing declared ranges, producible bands, uncertainty calibration, and readable labels for new codes on the site and API is deferred to the same follow-up.
- Checking broker intake's survey and band names against the registry is deferred to the same follow-up.
- Package-defined extension codes are excluded by the vocabulary decision above.
- The reference package does not truncate long light curves or declare a training span in this plan; the test stubs exercise the truncation and span checks instead.
- Friction-log items 1 (distribution), 3 and 4 (public build path), and 2, 5, 10 and 12 (guide and reference accuracy, including the batch-independence tolerance) belong to other plans.

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan covers the contract-vocabulary area of the friction log. The rest of the breakdown below is the current understanding, not a committed roadmap.

- Contract distribution (item 1): publish the contract package and kit under their own versions.
  - Enables cheap contract minor releases, which R3's gatekeeping depends on to stay tolerable for outside teams.
  - Can proceed independently of this plan.
- Service use of 1.1 declarations: enable-time override check, site and API display (including calibration), broker intake against the registry.
  - Depends on this plan's R1, R7, R8 and R12.
  - Needs no further contract change.
- Public build path (items 3, 4): public `seldon_core` source, optional build secret, rules on which dependencies the image owns.
  - Can proceed independently of this plan.
- Guide and reference accuracy (items 2, 5, 10, 12).
  - Can proceed independently of this plan.
  - Shares `docs/guides/plugging-in-a-model.md` and `seldon-reference-model` with R13 and R14, so whichever lands second rebases on the first.

### Dependencies / Assumptions

- The modular package's `ps1` and `des` band spellings come from its repository. The registry's initial band lists are drawn from that package, the reference, and broker intake, not from a survey's full filter catalog.
- Until the distribution plan lands, a contract minor release still ships as a seldon-service release.

### Outstanding Questions

**Resolve Before Planning**

None.

**Deferred to Implementation**

- Exact helper and constant names in the contract package and kit.
- Whether the reference's 32-point minimum is read from the checkpoint at `describe()` time or written as a constant beside the accepted pairs; either keeps `describe()` from changing its cost.

### Sources / Research

- Grounding dossier: `docs/grounding/contract-1-1.md`.
- Contract text: `packages/seldon-model-contract/SPEC.md` sections 1 (versioning), 3 (survey and band), 8 (refusals), 9 (caveats), 11 (unknown codes).
- The kit checks against its own version only: `packages/seldon-model-contract/src/seldon_model_contract/conformance/checks.py:197`; vocabulary enforcement at `checks.py:238-252`; survey checked only as a non-empty string at `packets.py:67-68`.
- Input overrides are shape-checked but not checked against accepted pairs: `app/seldon/deployments.py:157-195`.
- The reference uses `unknown_band` for unaccepted requested bands at `packages/seldon-reference-model/src/seldon_reference_model/package.py:208-215` and infers survey from band name at `package.py:60-71`.
- Service survey and band handling: `app/seldon/domain/contract/packets.py:18`, `app/seldon/domain/intake/light_curve.py:23`.
- Unknown codes stored verbatim with a warning: `app/seldon/forecasting/store.py:437`, `store.py:467`; `app/seldon/models.py:440`.
- Original contract plan: `docs/plans/2026-11-16-0635-feat-model-integration-contract-plan.md`.
- Declarations are stored once at first registration and never refreshed: `app/seldon/deployments.py:43-88` (`get_or_create`), so a changed declaration needs a new package version.
- The reference declares whatever `CONTRACT_VERSION` the installed library holds: `packages/seldon-reference-model/src/seldon_reference_model/package.py:21,108`; the guide gives the same advice at `docs/guides/plugging-in-a-model.md:89-90`.
- The reference checkpoint's training limits: `packages/seldon-reference-model/src/seldon_reference_model/checkpoints/seldon-2.0-roman-elasticc/hparams.yaml:155-157,184-212` (min 32, max 256 points, the 29 NIRCam band names).
- Band naming learnings: `docs/solutions/ml-runtime/seldon-servable-bands.md`.
- The modular package's band spellings (lower-case `ps1` and `des` bands, DES `y`) are in `packages/seldon-modular-model/src/seldon_modular_model/bands.py` of the seldon-modular-model repository.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Packages declare their contract version as a literal string.** The reference writes `"1.1"`, and the guide tells outside teams to do the same instead of copying the library's `CONTRACT_VERSION`. Today a package's declared minor floats with whatever contract library is installed, so every unchanged 1.0 package would claim 1.1 the day the library moves and be judged by 1.1 rules. Governs R10, R11, R13.
- KTD2. **Every vocabulary code and registry entry records the minor version that introduced it.** The kit's checks ask "known at the package's declared minor"; the existing `is_known` on refusals and caveats keeps meaning "known to this reader", which the service relies on when deciding whether to log a warning (`app/seldon/forecasting/store.py:435-472`). All 1.0 codes are tagged 1.0; `unsupported_request`, `truncated_light_curve`, and every initial registry entry are tagged 1.1, since the registry itself starts in 1.1 and applies only to packages that declare 1.1 or later. Governs R2, R3, R11, R12.
- KTD3. **New declaration fields are optional, default absent, and serialize only when set.** `from_dict` defaults missing keys and `to_dict` omits unset ones, so a 1.0 declaration round-trips byte-identically, the kit's identity check holds, and stored deployment rows need no migration (the declaration is a JSON field). The kit fails a package that uses a 1.1 field while declaring 1.0. Governs R6, R7, R8, R10, R12.
- KTD4. **The registry is data in the contract package, mirrored by a table in a new SPEC section 13.** Spellings are exact and case-sensitive. Adding the section at the end avoids renumbering sections 1 to 12, which the guide and outside packages cite. A spec test keeps the table and the data in step with its own parser, since the existing table pattern cannot match upper-case bands. Initial contents: `lsst` u g r i z y; `ztf` g r i; `ps1` g r i z y; `des` u g r i z y; `roman` F062 F087 F106 F129 F146 F158 F184 F213; `jwst` the 29 NIRCam names the reference accepts. Governs R1, R2.
- KTD5. **Working names for the 1.1 surface.** Refusal code `unsupported_request`. Per-head fields: `validated_range` with optional `min_points`, `max_points`, `max_eval_span_days`; `uncertainty_calibrated` (a yes/no flag, allowed only on `scalar` heads); `producible` (a list of `[survey, band]` pairs, allowed only on heads with a `bands` input). Governs R4, R6, R7, R8.
- KTD6. **The kit measures ranges the way R6 defines them, and checks every product it sees.** Points are the well-formed points in accepted pairs, before any truncation. Evaluation span runs from the earliest such point to the latest requested time, and applies only to heads with a `times` input. Thresholds are strict: below the minimum is fewer than `min_points`, above the maximum is more than `max_points`, past the span is more than `max_eval_span_days`. Beyond the sample packets, the kit builds deterministic synthetic packets at one below and at each threshold, an over-maximum packet with non-detections and unaccepted points sent in two point orders, and a request whose times reach past the declared span. The kit can check that the caveat and its detail are present; it cannot verify how many points the model actually used. Governs R6, R9.
- KTD7. **Producible bands get two declaration checks and one exercised request.** A head's default bands must be within its declared producible pairs, and the producible pairs must be accepted-and-registered. When a head declares producible pairs, the kit also sends one request naming a registered pair outside them and expects the R4 code for each object whose own data does not already earn a refusal. Data refusals (`unknown_band`, `missing_zero_point`, `no_usable_observations`) take precedence over request refusals, which the reference already does. Governs R2, R4, R8.
- KTD8. **Out-of-range refusals have recommended codes, but any refusal satisfies the kit.** The guide recommends `incompatible_checkpoint` for an object with too many points and `unsupported_request` for requested times past the declared span. Governs R4, R9, R14.
- KTD9. **A 1.1 package requires the 1.1 contract library.** The reference raises its floor to `seldon-model-contract>=1.1,<2` and the guide's example does the same, so an older service image refuses to install it rather than failing inside `describe()` with an unexpected keyword. The reference bumps its own version to 2.1.0, because a stored declaration is never refreshed and the wheel digest changes. The contract package becomes 1.1.0. Governs R10, R13.

### High-Level Technical Design

How the 1.1 kit decides which checks apply to a package:

```mermaid
flowchart TB
  A[describe] --> B{declared minor supported by kit?}
  B -->|no| F1[FAIL: version]
  B -->|yes| C[vocabulary and registry known at declared minor]
  C --> D{declared minor 1.1 or later?}
  D -->|no, and uses a 1.1 field| F2[FAIL: field newer than declared minor]
  D -->|no| G[1.0 checks only]
  D -->|yes| E[registry check on accepted, default bands, producible]
  E --> H{head declares producible?}
  H -->|yes| I[defaults within producible; send one unproducible request; expect unsupported_request]
  H -->|no| J[skip]
  E --> K{head declares validated_range?}
  K -->|yes| L[boundary and over-range packets; every product checked for the matching caveat or a refusal]
  K -->|no| M[skip]
```

### Assumptions

- The reference forecaster image builds from the branch on this workstation with the build secret taken from `gh auth token`; the machine account can read the private `seldon_core` repository (checked 2026-12-16).

---

## Implementation Units

### U1. Version-tagged vocabulary, registry, and contract 1.1 text

**Goal:** The contract package knows 1.1: its version, its two new codes, its registry, and which minor introduced each.

**Requirements:** R1, R3, R4, R5, R10, R11; KTD2, KTD4, KTD5.

**Dependencies:** None.

**Files:**
- Modify: `packages/seldon-model-contract/src/seldon_model_contract/version.py`, `vocabulary.py`, `__init__.py`
- Create: `packages/seldon-model-contract/src/seldon_model_contract/registry.py`
- Modify: `packages/seldon-model-contract/SPEC.md` (title, section 1, section 3 pointer to section 13, sections 4, 8, 9, 12, new section 13), `packages/seldon-model-contract/pyproject.toml` (1.1.0)
- Test: `packages/seldon-model-contract/tests/test_vocabulary.py`, `tests/test_spec.py`, `tests/test_registry.py` (new)

**Approach:**
1. Set `CONTRACT_VERSION` to `"1.1"` and tag every refusal and caveat code with its introducing minor per KTD2; add `unsupported_request` and `truncated_light_curve` (detail `n_observations`, `max_points`).
2. Add the registry data per KTD4 with an "is this pair registered at minor X" query and a list of surveys.
3. Rewrite SPEC.md per R4, R5, R6, R9 and KTD4: the narrowed `incompatible_checkpoint`, the range-counting definitions in section 9, version-aware conformance in section 12, and the registry table in section 13.

**Patterns to follow:** The existing enum-with-docstring style in `vocabulary.py`; `test_spec.py`'s enum-to-table checks.

**Test scenarios:**
- The refusal vocabulary is the four 1.0 codes plus `unsupported_request`; the caveat vocabulary adds `truncated_light_curve`.
- `unsupported_request` is known at 1.1 and not known at 1.0; `unknown_band` is known at both.
- `("des", "y")` is registered and `("des", "Y")` is not; `("jwst", "F444W")` and `("roman", "F146")` are registered; `("conformance-kit", "unknown")` is not.
- A pair added in a hypothetical later minor is not registered at 1.1 (the query honors the introducing minor).
- The SPEC title names version 1.1; the section 8 and 9 tables match the enums; the section 13 table matches the registry data exactly, including upper-case bands.

**Verification:** The contract package's unit tests pass and SPEC.md reads as contract 1.1.

### U2. Optional head-declaration fields

**Goal:** A head can declare a validated range, uncertainty calibration, and producible pairs, and 1.0 declarations are unaffected.

**Requirements:** R6, R7, R8, R10, R12; KTD3, KTD5.

**Dependencies:** U1.

**Files:**
- Modify: `packages/seldon-model-contract/src/seldon_model_contract/heads.py`
- Test: `packages/seldon-model-contract/tests/test_results.py`

**Approach:**
1. Add the three optional fields to `HeadDeclaration`, parsed through the `_checks` helpers with the existing field-path error style; reject `uncertainty_calibrated` on a non-scalar head, `producible` on a head with no `bands` input, and a range with `min_points` greater than `max_points` or a non-positive value.
2. Emit each field from `to_dict` only when set (KTD3).
3. Expose a way to ask a declaration which 1.1 fields it uses, for the kit's version check in U3.

**Patterns to follow:** `description` as the only existing optional field (`heads.py:173,211`).

**Test scenarios:**
- A 1.0-shaped declaration round-trips to the identical dict, with no new keys.
- A head with all three fields round-trips, and the parsed values match.
- `uncertainty_calibrated` on a `flux_series` head raises a ValueError naming the field.
- `producible` on a head without a `bands` input raises.
- `validated_range` with `min_points` 40 and `max_points` 30 raises; one with only `max_eval_span_days` parses.
- A stored declaration dict lacking the new keys parses with all three fields absent.

**Verification:** Contract unit tests pass; `to_dict` output for the existing test declarations is unchanged.

### U3. Version-aware conformance kit with registry, producible, and range checks

**Goal:** The kit judges each package by its declared minor and checks the 1.1 additions.

**Requirements:** R2, R4, R9, R10, R11; AE1, AE2, AE3, AE4; KTD2, KTD6, KTD7, KTD8.

**Dependencies:** U1, U2.

**Files:**
- Modify: `packages/seldon-model-contract/src/seldon_model_contract/conformance/checks.py`, `conformance/__init__.py` if the check list is exported there
- Test: `packages/seldon-model-contract/tests/test_conformance.py`

**Approach:**
1. `check_declaration` keeps the kit-supports-this-minor rule and adds the "no field newer than the declared minor" rule (KTD3).
2. `check_vocabulary` uses the declared-minor predicate from U1, not `is_known`.
3. New `check_registry`, `check_producible`, and `check_ranges`, added to the fixed sequence in `run_checks`, each skipping cleanly for a 1.0 package or a head that declares nothing.
4. Synthetic packets come from a deterministic builder in the style of `_variant`, per KTD6; the unproducible request per KTD7.

**Execution note:** Write the 1.0-compatibility stubs first and keep them passing through every later change; they are the guard on the stop condition.

**Patterns to follow:** The stub-per-failure pattern and `failed_checks()` in `test_conformance.py`; `_guarded` for turning messages into FAIL results.

**Test scenarios:**
- Covers AE1. A 1.0 stub accepting `("hst", "F606W")` passes; the same stub declaring 1.1 fails `check_registry`, and the failure names the pair.
- Covers AE4. The existing `ConformingStub` (1.0, no 1.1 fields) passes every check.
- A 1.0 stub that sets `validated_range` fails the declaration check.
- A 1.0 stub emitting `unsupported_request` fails `check_vocabulary`; a 1.1 stub emitting it passes.
- Covers AE2. A 1.1 stub with producible pairs that refuses the unproducible request with `unknown_band` fails `check_producible`; one returning `unsupported_request` passes; an object with only unaccepted points still gets `unknown_band` and passes.
- A 1.1 stub whose default bands fall outside its producible pairs fails `check_producible`.
- Covers AE3. A 1.1 stub declaring `max_points` 256 that returns a product for a 300-point object without `truncated_light_curve` fails `check_ranges`; one with the caveat and `n_observations` 300, `max_points` 256 passes; one that refuses passes.
- A stub declaring `min_points` 32 passes with `sparse_light_curve` on a 31-point object and fails without it; a 32-point object needs no caveat.
- A stub declaring `max_eval_span_days` fails without `eval_span_beyond_training` when the latest requested time is past the span measured from the earliest accepted point; a classification head with no `times` input is not span-checked.
- Truncation results agree across the two point orders of the over-maximum packet.
- The ordered list of check names includes the three new checks.

**Verification:** Contract unit tests pass; the kit run against the 1.0 stubs is unchanged.

### U4. Service accepts 1.1 packages alongside 1.0

**Goal:** A 1.1 service registers both 1.0 and 1.1 packages, keeps their declarations, and treats the new codes as known.

**Requirements:** R10, R12; AE5.

**Dependencies:** U1, U2.

**Files:**
- Test: `app/seldon/tests/test_deployments.py`, `app/seldon/tests/test_forecast_worker.py` (where outcome storage and the unknown-code warning are exercised)

**Approach:** No service code change is expected: `register` already accepts any supported minor and stores `to_dict()`, and the store's unknown-code warning follows `is_known`. This unit adds the tests that pin that behavior; if one fails, fix the service code it exposes.

**Test scenarios:**
- Covers AE5. A stub declaring 1.0 registers on the 1.1 service, and its stored declaration has no 1.1 keys.
- A stub declaring 1.1 with `validated_range` and `producible` registers, and the stored declaration parses back with those fields.
- A stub declaring 1.2 is refused with the existing unsupported-version message.
- Storing a refusal with `unsupported_request` or a product with `truncated_light_curve` logs no unknown-code warning; an invented code still does.

**Verification:** The deployment tests pass in the service suite (one-off app container, only `db` running). The worker test that covers stored codes needs a model package, so it skips in the app image and runs in the reference image checks of the Verification Contract.

### U5. Reference package adopts contract 1.1

**Goal:** The reference is the worked 1.1 example within the range it can stand behind.

**Requirements:** R2, R4, R8, R13; KTD1, KTD7, KTD9.

**Dependencies:** U1, U2, U3.

**Files:**
- Modify: `packages/seldon-reference-model/src/seldon_reference_model/package.py`, `errors.py`, `packages/seldon-reference-model/pyproject.toml`
- Test: `packages/seldon-reference-model/tests/test_package.py`

**Approach:**
1. Declare `"1.1"` as a literal (KTD1) and bump to 2.1.0 with the `>=1.1,<2` contract floor (KTD9).
2. Declare `min_points` 32 on all three heads, since the sparse caveat applies to every head's product, and declare producible pairs on the flux head as all 43 accepted pairs.
3. Refuse a requested flux band outside the producible pairs with `unsupported_request`, keeping the existing order: data refusals first, then the request, then an unknown head.
4. Leave truncation and span untouched (Key Decision on the reference's range).

**Patterns to follow:** The existing refusal flow in `_prepare` and `RejectionCode` in `errors.py`.

**Test scenarios:**
- `describe()` reports contract version 1.1, package version 2.1.0, `min_points` 32 on each head, and 43 producible pairs on the flux head, all registered.
- A request for `("ztf", "g")` on an LSST object is refused with `unsupported_request` (replacing today's `unknown_band` expectation).
- An object with only ZTF points is still refused with `unknown_band`.
- An object with 300 accepted points still gets a product with no truncation caveat.
- The conformance kit passes against the installed reference.

**Verification:** In a forecaster image built from the branch, run in one-off containers with only `db` up: the worker tests, the packaging checks, the reference's own tests, and the kit against `seldon-reference`.

### U6. Guide and changelog for contract 1.1

**Goal:** Outside teams can adopt 1.1 from the guide alone.

**Requirements:** R14; KTD1, KTD8, KTD9.

**Dependencies:** U1 to U5.

**Files:**
- Modify: `docs/guides/plugging-in-a-model.md` (sections 1 to 4), `CHANGELOG.md` (Unreleased)

**Approach:**
1. Section 1: the contract floor `>=1.1,<2`.
2. Section 2: write the contract version as a literal; the registry; the three per-head fields with an example.
3. Section 3: `unsupported_request`, the narrowed `incompatible_checkpoint`, `truncated_light_curve`, where validated-range values come from (measure the training set, or leave a bound undeclared, as the reference does for span), the recommended refusal codes per KTD8, and how to ask for a new survey, band, or code.
4. Section 4: what the 1.1 kit checks and that it judges by the declared minor.
5. CHANGELOG: contract 1.1.0 and reference 2.1.0 under Unreleased, with the operator step to re-enable the reference's heads after it deploys.

**Test expectation:** none -- documentation only; U1's spec test keeps SPEC.md, not the guide, in step with the code.

**Verification:** The guide's example declaration matches the reference's 1.1 `describe()` shape, and every code and field it names exists in U1 and U2.

---

## Verification Contract

| Check | How | Proves |
|---|---|---|
| Contract package tests | `uv run python -m unittest discover -s tests` from `packages/seldon-model-contract` | U1, U2, U3 |
| Service tests | Start only `db`, rebuild the app image so it carries the 1.1 contract package, then run `python manage.py test seldon.tests` in a one-off `docker compose run --rm --no-deps app` container | U4 |
| Reference image checks | Build `forecaster-seldon-reference` from the branch (build secret from `gh auth token`), then in one-off `docker compose run --rm` containers with only `db` up run what `run/seldonctl` `worker-test` runs: the worker tests, `seldon.tests.test_packaging`, the reference's tests, and `python -m seldon_model_contract.conformance seldon-reference` | U5, AE1 to AE5 end to end |
| Formatting | `black` on every changed Python file | Project convention |

Never start `consumer` or run `seldonctl slim_dev up`; stop `db` when done.

---

## Definition of Done

- Every unit's verification holds, and every check in the Verification Contract passes.
- The 1.0 compatibility stubs pass the 1.1 kit unchanged, and a 1.0 stub still registers on the 1.1 service.
- SPEC.md, the registry data, and the vocabulary agree, enforced by the spec test.
- No dead-end or experimental code from abandoned approaches remains in the diff.
- The work is one pull request on `scimma/seldon-service` from a `bot` branch, with this plan and `docs/grounding/contract-1-1.md` committed as a `docs:` commit in the same PR; the merge is pending the maintainer.
