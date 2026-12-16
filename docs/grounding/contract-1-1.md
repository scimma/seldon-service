# Grounding: model contract 1.0 -> 1.1

Extraction only. Paths relative to the repo root.

## 1. Versioning and extension policy

- `packages/seldon-model-contract/SPEC.md:9-12`
  > A contract version is `<major>.<minor>`, currently `1.0`.
  > A minor version adds things an older reader can ignore: a vocabulary code, an optional field, a new output kind a package may declare.
  > A major version changes something an older reader would misread.
  > The service runs a package only when the major versions match and the package's minor version is not newer than the service's. It refuses to start a package that fails this rule.
- `SPEC.md:163-165` (section 11, Unknown codes)
  > A reader keeps a refusal or caveat code it does not know, as given. The service stores it verbatim and logs a warning. The conformance kit fails a package that emits a code outside this version's vocabulary; propose new codes as a minor version instead.
- `SPEC.md:45` > `extensions` holds additional modalities (spectra, host-galaxy data) that later contract versions define. A package ignores names it does not know, and a reader ignores top-level keys it does not know.
- `SPEC.md:88` > Adding an input kind is a contract-version change.
- `src/seldon_model_contract/vocabulary.py:8-9` > Adding a code is a minor contract version. A reader that meets a code it does not know keeps it as given rather than dropping it.
- `src/seldon_model_contract/version.py:89` `CONTRACT_VERSION = "1.0"`; `version.py:140-142`:
  ```python
  package = ContractVersion.parse(package_version)
  service = ContractVersion.parse(service_version)
  return package.major == service.major and package.minor <= service.minor
  ```
- Plan `docs/plans/2026-11-16-0635-feat-model-integration-contract-plan.md:301` (risk table)
  > Contract vocabularies churn as the SELDON team adds classes and caveats. | Additions within a major version are allowed. The kit fails unknown codes, so drift shows up in the model team's CI, not on live alerts.
- Plan `:205` (KTD7) > The service stores a code outside the vocabulary verbatim and logs a warning, and the conformance kit fails a package that emits one.
- Plan `:86` (R13) > refusals start from today's four codes (...), and caveats from today's regime indicators (sparse light curve, untrained band, evaluation span).
- Plan `:152-154` (Deferred) > Acquiring ZTF or other non-Rubin photometry from live streams (Alert intake track); the packet only needs to carry it. ... Population-level inference, non-photometric modalities, and chained-head orchestration ... arrive with a later contract version for TEMPI.
- `docs/guides/plugging-in-a-model.md:154-156` > section 11 says an unknown code is kept by the service but fails the conformance kit, so propose new codes as a minor contract version rather than inventing them.

## 2. Vocabulary as defined today

- `vocabulary.py:15-49` -- `RefusalCode`: `missing_zero_point`, `unknown_band` ("No point is in a survey and band the package accepts."), `no_usable_observations`, `incompatible_checkpoint`. `CaveatCode`: `sparse_light_curve` (detail `n_observations`, `min_points`), `untrained_band` (`bands`), `eval_span_beyond_training` (`eval_span_days`), `excluded_points` (`pairs`, `n_points`).
- `vocabulary.py:52-65` membership is a frozenset of enum values:
  ```python
  _REFUSAL_VALUES = frozenset(c.value for c in RefusalCode)
  def is_known_refusal(code: str) -> bool:
      return code in _REFUSAL_VALUES
  ```
- `results.py:8-10` > Codes outside the shared vocabulary still load, so a reader keeps what a newer package said; ``is_known`` reports whether a code is in this version's vocabulary.
- `results.py:55-57`, `:168-170` `Caveat.is_known` / `Refusal.is_known` call `is_known_caveat` / `is_known_refusal`.
- `SPEC.md:154` > The package decides which caveats apply. It must not return a product that hides a reason it could not defend; when an input is outside its validated range, it says so in a caveat or refuses.

## 3. Conformance kit: what fails an invented code / version

- `src/seldon_model_contract/conformance/checks.py:197-203` (check_declaration)
  ```python
  if not is_supported(declaration.contract_version, CONTRACT_VERSION):
      self.report.add("declaration", False,
          f"contract version {declaration.contract_version} is not supported "
          f"by this kit ({CONTRACT_VERSION})")
  ```
- `checks.py:238-252` (check_vocabulary)
  ```python
  if isinstance(outcome, Refusal):
      unknown = [] if outcome.is_known else [outcome.code]
  else:
      unknown = [c.code for c in outcome.caveats if not c.is_known]
  if unknown:
      return f"{result.object_id}/{head}: codes {unknown} are not in the vocabulary"
  ```
- `checks.py:26-27` `SAMPLE_FILES = ("rubin.json", "ztf.json", "roman.json", "mixed.json")`, `FALLBACK_UNACCEPTED = ("conformance-kit", "unknown")`. Survey values in `conformance/samples/*.json`: `lsst` (78), `roman` (36), `ztf` (28).
- `checks.py:254-259` unaccepted pair chosen from `("ztf","g")`, `("ztf","r")`, then the fallback.
- `checks.py:321-329` (check_exclusion) requires `unknown_band` with the pair in `detail.pairs` for an only-unaccepted packet:
  > `{head}: a packet with only {survey} {band} points was not refused with unknown_band`
- `tests/test_conformance.py:127` `class UnknownCaveatStub(ConformingStub)`; `:265-266` `test_unknown_caveat_code_fails_vocabulary` asserts `failed_checks(...) == {"vocabulary"}`.
- Survey names are not checked against any list: `packets.py:67-68` uses `_checks.required_text(data, "survey", where)`; `_checks.py:108-124` `pair()` only requires "two non-empty strings".
- `packets.py:27-28` > survey: The survey that measured it, lower case (``"lsst"``, ``"ztf"``). band: The band name in that survey's spelling (``"g"``, ``"F062"``).
- `SPEC.md:41` > `survey` (lower case, such as `lsst`, `ztf`, `roman`), `band` (in that survey's own spelling, such as `g` or `F062`)
- `SPEC.md:48` > The survey and band together identify a filter. A package must never treat a point from one survey as if it came from another survey with the same band name.

## 4. Declaration: where accepted pairs live (no range fields)

- `heads.py:225-247` `Declaration` fields: `package_name`, `package_version`, `contract_version`, `accepted: frozenset[tuple[str, str]]`, `heads`. `__post_init__` parses the version and requires `accepted` non-empty.
  > accepted: The ``(survey, band)`` pairs the package can use. Points from any other pair are excluded with a caveat, and an object with none of these pairs is refused.
- Plan `:41` > refusals and regime judgments are computed in the service from capabilities read out of the checkpoint, so knowledge of a release's validated range lives on the wrong side of the boundary once the model team ships the code.
- Plan `:56` > **The package decides refusals and caveats.** Only the model team knows a release's validated range. (... chosen over the service computing them from declared capabilities and over a service-side backstop)
- Plan `:104` (R22) > A model-developer guide ... structuring the package, declaring heads and validated ranges, running the kit ...
- `CONCEPTS.md:57` (Caveat) > A validity note the model package attaches to a product it returned, such as a forecast outside the release's validated range. The package decides caveats and refusals; the service stores and passes them on unchanged.

## 5. Service app consumption

- `app/seldon/deployments.py:60-71`
  ```python
  if not is_supported(declaration.contract_version):
      raise DeploymentRefused(
          f"{name} {version} implements contract "
          f"{declaration.contract_version}, which this service (contract "
          f"{CONTRACT_VERSION}) does not support.")
  ... defaults={"contract_version": declaration.contract_version, ...,
                "declaration": declaration.to_dict()}
  ```
- `app/seldon/models.py:277-279` `ModelDeployment.contract_version = models.CharField(max_length=16)`, `declaration = models.JSONField()`.
- `models.py:429-430,440` `HeadRefusal.code` > kept verbatim even when outside the contract's vocabulary. -- `code = models.CharField(max_length=64)`, `detail = models.JSONField(default=dict)`.
- `models.py:11-12` > Caveats are a JSON list with an index, so products to read with care can be queried by caveat code. `:415,421` `caveats = models.JSONField(default=list)`; `GinIndex(fields=["caveats"], name="seldon_product_caveats")`.
- `app/seldon/forecasting/store.py:360` > A product or refusal is stored as returned, unknown codes included.
- `store.py:435-442` and `:466-472` log on unknown codes:
  ```python
  if not caveat.is_known:
      logger.warning("Stored caveat code %r, outside the contract vocabulary, from "
                     "head %s for diaSource %s.", caveat.code, leased.head, ...)
  ```
  (same shape for `refusal.is_known` -> "Stored refusal code %r, outside the contract vocabulary ...")
- `app/seldon/read/objects.py:82` `fields["caveats"] = [caveat.get("code") for caveat in outcome.caveats]`; `:142` `fields["caveat_details"] = outcome.caveats`.
- `app/seldon/views.py:46` lists `"contract_version"` among API fields.
- Site display, `app/seldon/web/static/web/object.js`:
  - `:55` `if (outcome.kind === "refusal") return "Refused (" + outcome.code + ")";`
  - `:177` `text: "Refused: " + o.code + (o.message ? ". " + o.message : "")`
  - `:206` `caveats.map((c) => el("li", { text: (c.code || "caveat") + (c.message ? ": " + c.message : "") }))`
  (codes rendered raw; no code-to-label table found.)

## 6. Survey / band vocabulary on the service side

- `app/seldon/domain/contract/packets.py:5-8` > every Rubin measurement is an LSST detection in nJy, so it carries survey ``lsst`` and the LSST zero point, and a package can tell it from another survey's point in the same band.
- `packets.py:17-18` `#: The contract's survey name for every Rubin measurement.` `LSST_SURVEY = "lsst"`
- `app/seldon/domain/intake/light_curve.py:23` `_LSST_BANDS = frozenset("ugrizy")`; `:38-48` `normalize_band` > The lower-case LSST letter, or ``band`` unchanged when it is not one.
- `app/seldon/intake/engine.py:629` `band = normalize_band(point.band)`.
- `app/seldon/infrastructure/brokers/parsers/__init__.py:79-95` `band_name()` > Read a band name short enough to store. ... The band name as sent. (raises if longer than `MAX_BAND_LENGTH`); used at `:112` and `parsers/babamul.py:69`.
- `app/seldon/domain/intake/grid.py:9` `GRID_BANDS = ("u", "g", "r", "i", "z", "y")`.
- `app/seldon/comparison/compute.py:145` filters flux products with `if survey == LSST_SURVEY:`.

## 7. Reference model (seldon-reference-model)

- `src/seldon_reference_model/package.py:9-11` > The checkpoint names bands without saying which survey they come from, so the survey is inferred from the name: single letters are LSST, the eight Roman WFI filters are Roman, and every other name is a JWST NIRCam filter.
- `package.py:50-55,60-71` `LSST = "lsst"`, `ROMAN = "roman"`, `JWST = "jwst"`, `ROMAN_WFI = frozenset({"F062", ..., "F213"})`;
  ```python
  if len(band) == 1:
      return LSST
  return ROMAN if band in ROMAN_WFI else JWST
  ```
- `package.py:181-187` all points unaccepted -> `Refusal(RefusalCode.UNKNOWN_BAND.value, "no point is in a survey and band this package accepts", {"pairs": ...})`.
- `package.py:208-215` requested (flux head) bands not accepted also use `unknown_band`:
  ```python
  unknown = [b for b in bands if b not in pairs]
  if unknown:
      obj.flux_refusal = Refusal(RefusalCode.UNKNOWN_BAND.value,
          "a requested band is not one this package accepts",
          {"pairs": [list(b) for b in unknown]})
  ```
- `package.py:389-397` emits `sparse_light_curve` with `n_observations`, `min_points`; `:399-404` `untrained_band` with `_survey_pairs(untrained)`; `:405-413` `excluded_points`.
- `eval_span_beyond_training` is never emitted (no reference in `src/`). Span goes into the payload instead, `package.py:287-288`: `"eval_span_days"`, `"eval_span_in_time_scales"`; `forecast_service.py:33-35` > Span: the evaluation grid's extent over the training time scale, reported and never flagged.
- `forecast_service.py:31-32` > Sparsity: fewer usable observations than ``min_points``, the training selection filter, which kept light curves with at least that many.
- `docs/solutions/ml-runtime/seldon-servable-bands.md:15-19` > The checkpoint ... knows **43 band names, and they denote LSST, Roman WFI, and JWST NIRCam filters only.** Only **12 of them carry training weight** ... Roman `F146` and `F213` and all 29 JWST NIRCam bands have infinite weight, meaning they contributed no training observations.
- Plan `:446` > `describe` declares accepted pairs from the checkpoint's band vocabulary: LSST `ugrizy`, Roman WFI, and JWST NIRCam names under their surveys.

## Not found

- No survey-name registry, enum, or validation list anywhere in the contract package or app.
- No field in `Declaration` or `HeadDeclaration` for validated/training ranges.
- No caveat for truncated light curves or uncalibrated uncertainty in code, SPEC, plans, or solutions.
