"""The checks the conformance kit runs against an installed package.

Each check exercises one rule of ``SPEC.md`` through the package's own
``describe`` and ``predict``, using the sample packets under ``samples/`` and
variants derived from them. A check that cannot run because an earlier one
failed is reported as failed with the reason, never skipped silently.

The kit judges a package by the contract version it declares. A check for a
rule a later minor version added passes as not applicable for an older
package, and says so.
"""

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from importlib import resources
from typing import Any

from seldon_model_contract.heads import (
    Declaration,
    HeadDeclaration,
    HeadRequest,
    InputKind,
    TimeGrid,
)
from seldon_model_contract.packets import Packet, Point
from seldon_model_contract.registry import (
    is_registered,
    registered_bands,
    registered_surveys,
)
from seldon_model_contract.results import ObjectResult, Outcome, Product, Refusal
from seldon_model_contract.version import (
    CONTRACT_1_1,
    CONTRACT_VERSION,
    at_least,
    is_supported,
)
from seldon_model_contract.vocabulary import (
    CaveatCode,
    RefusalCode,
    caveat_known_at,
    refusal_known_at,
)

from seldon_model_contract.conformance.report import Report

REL_TOL = 1e-4
ABS_TOL = 1e-4
SAMPLE_FILES = ("rubin.json", "ztf.json", "roman.json", "mixed.json")
FALLBACK_UNACCEPTED = ("conformance-kit", "unknown")
DATA_REFUSALS = frozenset(
    {
        RefusalCode.UNKNOWN_BAND.value,
        RefusalCode.MISSING_ZERO_POINT.value,
        RefusalCode.NO_USABLE_OBSERVATIONS.value,
    }
)


def load_samples() -> list[Packet]:
    """Return every bundled sample packet, in file order."""
    folder = resources.files("seldon_model_contract.conformance") / "samples"
    packets: list[Packet] = []
    for name in SAMPLE_FILES:
        data = json.loads((folder / name).read_text(encoding="utf-8"))
        packets.extend(Packet.from_dict(p) for p in data)
    return packets


def requests_for(
    declaration: Declaration, packets: Sequence[Packet]
) -> list[HeadRequest]:
    """Build a request for every declared head, resolving default inputs.

    Args:
        declaration: The package's declaration.
        packets: The batch the requests are for.

    Returns:
        One request per head, with concrete inputs for every packet.
    """
    requests = []
    for head in declaration.heads:
        inputs: dict[str, dict[InputKind, tuple[Any, ...]]] = {}
        for packet in packets:
            times = [p.time for p in packet.points]
            concrete: dict[InputKind, tuple[Any, ...]] = {}
            for kind, template in head.inputs.items():
                if isinstance(template, TimeGrid):
                    concrete[kind] = (
                        template.resolve(min(times), max(times)) if times else ()
                    )
                else:
                    concrete[kind] = tuple(template)
            inputs[packet.object_id] = concrete
        requests.append(HeadRequest(head.name, inputs))
    return requests


def _variant(packet: Packet, index: int) -> Packet:
    """Return a distinct, deterministic copy of ``packet`` for batch checks."""
    scale = 1.0 + 0.05 * index
    shift = 0.25 * index
    return replace(
        packet,
        object_id=f"{packet.object_id}-v{index}",
        points=tuple(
            replace(
                p, time=p.time + shift, flux=p.flux * scale, flux_err=p.flux_err * scale
            )
            for p in packet.points
        ),
    )


def _close(a: Any, b: Any) -> bool:
    """Whether two JSON-like values agree within the contract's tolerance."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b))
    return a == b


def outcomes_agree(a: Outcome, b: Outcome) -> bool:
    """Whether two outcomes agree within the contract's tolerance.

    Args:
        a: One outcome.
        b: The other.

    Returns:
        ``True`` when both are refusals with the same code, or both are
        products of the same kind with the same caveat codes and payloads
        that agree within tolerance.
    """
    if isinstance(a, Refusal) or isinstance(b, Refusal):
        return isinstance(a, Refusal) and isinstance(b, Refusal) and a.code == b.code
    return (
        a.kind == b.kind
        and sorted(c.code for c in a.caveats) == sorted(c.code for c in b.caveats)
        and _close(a.payload, b.payload)
    )


def _resized(packet: Packet, n: int, object_id: str) -> Packet:
    """Return a deterministic copy of ``packet`` with exactly ``n`` points.

    Extra points repeat the originals a hundredth of a day later per pass, so
    the object's time span barely changes whatever ``n`` is.
    """
    points = tuple(
        replace(
            packet.points[i % len(packet.points)],
            time=packet.points[i % len(packet.points)].time
            + 0.01 * (i // len(packet.points)),
        )
        for i in range(n)
    )
    return replace(packet, object_id=object_id, points=points)


def _with_inputs(
    requests: Sequence[HeadRequest],
    head: str,
    object_id: str,
    kind: InputKind,
    value: tuple[Any, ...],
) -> list[HeadRequest]:
    """Return ``requests`` with one object's input of one kind replaced."""
    changed = []
    for request in requests:
        if request.head == head:
            inputs = {k: dict(v) for k, v in request.inputs.items()}
            inputs[object_id][kind] = value
            request = HeadRequest(request.head, inputs)
        changed.append(request)
    return changed


def accepted_points(declaration: Declaration, packet: Packet) -> list[Point]:
    """Return the packet's points in pairs the declaration accepts, in order."""
    return [p for p in packet.points if (p.survey, p.band) in declaration.accepted]


def _refused_for_the_data(code: str | None, earned: Outcome) -> bool:
    """Whether ``code`` is the data refusal the object earns on its own.

    A problem with the object's own data takes precedence over a problem with
    the request, so repeating the default request's data refusal is correct.
    """
    return code in DATA_REFUSALS and isinstance(earned, Refusal) and earned.code == code


def range_problem(
    declaration: Declaration,
    head: HeadDeclaration,
    packet: Packet,
    request: HeadRequest,
    outcome: Outcome,
) -> str | None:
    """Describe how ``outcome`` breaks the head's declared validated range.

    Points are the packet's points in accepted pairs, counted before any
    truncation. The evaluation span runs from the earliest of them to the
    latest requested time, for a head with a ``times`` input. A refusal
    always satisfies the range.

    Args:
        declaration: The package's declaration.
        head: The head, which declares a validated range.
        packet: The object that was sent.
        request: The request for this head.
        outcome: What the package returned for the object and head.

    Returns:
        ``None`` when the outcome is a refusal or carries every caveat the
        range calls for; otherwise a message naming the first gap.
    """
    bounds = head.validated_range
    if bounds is None or isinstance(outcome, Refusal):
        return None
    where = f"{packet.object_id}/{head.name}"
    caveats = {c.code: c for c in outcome.caveats}
    points = accepted_points(declaration, packet)
    n = len(points)
    if bounds.min_points is not None and n < bounds.min_points:
        if CaveatCode.SPARSE_LIGHT_CURVE.value not in caveats:
            return (
                f"{where}: {n} points is below min_points {bounds.min_points} "
                "and the product has no sparse_light_curve caveat"
            )
    if bounds.max_points is not None and n > bounds.max_points:
        truncated = caveats.get(CaveatCode.TRUNCATED_LIGHT_CURVE.value)
        if truncated is None:
            return (
                f"{where}: {n} points is above max_points {bounds.max_points} "
                "and the product has no truncated_light_curve caveat"
            )
        expected = {"n_observations": n, "max_points": bounds.max_points}
        got = {k: truncated.detail.get(k) for k in expected}
        if got != expected:
            return (
                f"{where}: truncated_light_curve detail is {got}, expected {expected}"
            )
    times = request.for_object(packet.object_id).get(InputKind.TIMES)
    if bounds.max_eval_span_days is not None and times and points:
        span = max(times) - min(p.time for p in points)
        if span > bounds.max_eval_span_days:
            if CaveatCode.EVAL_SPAN_BEYOND_TRAINING.value not in caveats:
                return (
                    f"{where}: evaluation span {span:.2f} days is past "
                    f"max_eval_span_days {bounds.max_eval_span_days} and the "
                    "product has no eval_span_beyond_training caveat"
                )
    return None


class IncompleteResultsError(AssertionError):
    """A predict call did not return exactly what the contract requires."""


def completeness_problem(
    declaration: Declaration, packets: Sequence[Packet], results: Sequence[ObjectResult]
) -> str | None:
    """Describe how ``results`` break the one-outcome-per-head rule, if they do.

    Args:
        declaration: The package's declaration; every head was requested.
        packets: The batch that was sent.
        results: What ``predict`` returned for it.

    Returns:
        ``None`` when there is one result per packet in packet order, each
        with exactly one outcome per declared head and products of the
        declared kind; otherwise a message naming the first problem.
    """
    if [r.object_id for r in results] != [p.object_id for p in packets]:
        return (
            f"batch of {len(packets)}: results are not one per packet in packet order"
        )
    names = {h.name for h in declaration.heads}
    for result in results:
        for head in declaration.heads:
            outcome = result.outcomes.get(head.name)
            if outcome is None:
                return f"{result.object_id}: no outcome for head {head.name!r}"
            if isinstance(outcome, Product) and outcome.kind != head.output_kind:
                return (
                    f"{result.object_id}: head {head.name!r} returned "
                    f"{outcome.kind.value}, declared {head.output_kind.value}"
                )
        extra = set(result.outcomes) - names
        if extra:
            return f"{result.object_id}: outcomes for unrequested heads {sorted(extra)}"
    return None


class Run:
    """One conformance run: the package, its declaration, and the report."""

    def __init__(self, package: Any, report: Report, max_batch: int) -> None:
        self.package = package
        self.report = report
        self.max_batch = max_batch
        self.declaration: Declaration | None = None

    @property
    def version(self) -> str:
        """The contract version the package declares."""
        assert self.declaration is not None
        return self.declaration.contract_version

    @property
    def has_registry(self) -> bool:
        """Whether the declared version includes the 1.1 additions."""
        return at_least(self.version, CONTRACT_1_1)

    def predict(
        self,
        packets: Sequence[Packet],
        requests: Sequence[HeadRequest] | None = None,
    ) -> list[ObjectResult]:
        """Call the package for ``packets`` with every head requested.

        Every call is held to the completeness rule, so a package cannot drop
        objects or heads at batch sizes only one check uses.

        Args:
            packets: The batch.
            requests: One request per declared head; the heads' default
                inputs when omitted.

        Raises:
            IncompleteResultsError: When the results break that rule.
        """
        assert self.declaration is not None
        if requests is None:
            requests = requests_for(self.declaration, packets)
        results = list(self.package.predict(packets, requests))
        problem = completeness_problem(self.declaration, packets, results)
        if problem:
            raise IncompleteResultsError(problem)
        return results

    def check_declaration(self) -> bool:
        """The declaration is well formed and its contract version supported."""
        try:
            declaration = self.package.describe()
            if not isinstance(declaration, Declaration):
                raise TypeError("describe() must return a Declaration")
            again = Declaration.from_dict(json.loads(json.dumps(declaration.to_dict())))
        except Exception as error:  # noqa: BLE001 - any package error fails the check
            self.report.add("declaration", False, f"{type(error).__name__}: {error}")
            return False
        if not is_supported(declaration.contract_version, CONTRACT_VERSION):
            self.report.add(
                "declaration",
                False,
                f"contract version {declaration.contract_version} is not supported "
                f"by this kit ({CONTRACT_VERSION})",
            )
            return False
        if again.to_dict() != declaration.to_dict():
            self.report.add("declaration", False, "declaration does not survive JSON")
            return False
        if not declaration.heads:
            self.report.add("declaration", False, "the package declares no heads")
            return False
        if not at_least(declaration.contract_version, CONTRACT_1_1):
            for head in declaration.heads:
                newer = head.fields_added_in_1_1()
                if newer:
                    self.report.add(
                        "declaration",
                        False,
                        f"head {head.name!r} sets {', '.join(newer)}, added in "
                        f"contract {CONTRACT_1_1}, but the package declares "
                        f"{declaration.contract_version}",
                    )
                    return False
        self.declaration = declaration
        self.report.add(
            "declaration",
            True,
            f"{declaration.package_name} {declaration.package_version}, "
            f"{len(declaration.heads)} heads, {len(declaration.accepted)} accepted pairs",
        )
        return True

    def _guarded(self, name: str, body: Callable[[], str | None]) -> None:
        """Run a check, turning an exception or a failure message into FAIL."""
        try:
            failure = body()
        except Exception as error:  # noqa: BLE001 - any package error fails the check
            self.report.add(name, False, f"{type(error).__name__}: {error}")
            return
        self.report.add(name, failure is None, failure or "ok")

    def check_completeness(self, samples: Sequence[Packet]) -> None:
        """One result per packet, in order, with one outcome per requested head."""

        def body() -> str | None:
            self.predict(samples)
            return None

        self._guarded("completeness", body)

    def check_vocabulary(self, samples: Sequence[Packet]) -> None:
        """Every refusal and caveat code is in the declared version's vocabulary."""

        def body() -> str | None:
            for result in self.predict(samples):
                for head, outcome in result.outcomes.items():
                    if isinstance(outcome, Refusal):
                        known = refusal_known_at(outcome.code, self.version)
                        unknown = [] if known else [outcome.code]
                    else:
                        unknown = [
                            c.code
                            for c in outcome.caveats
                            if not caveat_known_at(c.code, self.version)
                        ]
                    if unknown:
                        return f"{result.object_id}/{head}: codes {unknown} are not in the contract {self.version} vocabulary"
            return None

        self._guarded("vocabulary", body)

    def _unaccepted_pair(self) -> tuple[str, str]:
        assert self.declaration is not None
        for pair in (("ztf", "g"), ("ztf", "r"), FALLBACK_UNACCEPTED):
            if pair not in self.declaration.accepted:
                return pair
        raise AssertionError("no unaccepted pair available")

    def _accepted_base(self, samples: Sequence[Packet]) -> Packet | None:
        assert self.declaration is not None
        best = None
        for packet in samples:
            kept = tuple(accepted_points(self.declaration, packet))
            if kept and (best is None or len(kept) > len(best.points)):
                best = replace(
                    packet, object_id=f"{packet.object_id}-accepted", points=kept
                )
        return best

    def check_exclusion(self, samples: Sequence[Packet]) -> None:
        """Unaccepted points are excluded with a caveat; only-unaccepted objects are refused."""

        def body() -> str | None:
            base = self._accepted_base(samples)
            if base is None:
                return "no sample has points in an accepted pair"
            survey, band = self._unaccepted_pair()
            foreign = tuple(
                replace(p, survey=survey, band=band, flux=p.flux * 3.0)
                for p in base.points[: max(3, len(base.points) // 3)]
            )
            mixed = replace(base, object_id="mixed", points=base.points + foreign)
            only_foreign = replace(base, object_id="only-foreign", points=foreign)
            clean, dirty, alien = self.predict([base, mixed, only_foreign])
            for head, outcome in dirty.outcomes.items():
                expected = clean.outcomes[head]
                if isinstance(outcome, Product):
                    excluded = [
                        c
                        for c in outcome.caveats
                        if c.code == CaveatCode.EXCLUDED_POINTS
                    ]
                    named = excluded and [survey, band] in [
                        list(p) for p in excluded[0].detail.get("pairs", ())
                    ]
                    if not named:
                        return f"{head}: product for a packet with {survey} {band} points has no excluded_points caveat naming them"
                    if excluded[0].detail.get("n_points") != len(foreign):
                        return f"{head}: excluded_points caveat reports n_points={excluded[0].detail.get('n_points')!r}, expected {len(foreign)}"
                    stripped = replace(
                        outcome,
                        caveats=tuple(
                            c
                            for c in outcome.caveats
                            if c.code != CaveatCode.EXCLUDED_POINTS
                        ),
                    )
                    if not outcomes_agree(stripped, expected):
                        return f"{head}: {survey} {band} points changed the product, so they were not excluded"
                elif not (
                    isinstance(expected, Refusal) and expected.code == outcome.code
                ):
                    return f"{head}: refused a packet that still has accepted points ({outcome.code}); it should use them and add an excluded_points caveat"
            for head, outcome in alien.outcomes.items():
                if not (
                    isinstance(outcome, Refusal)
                    and outcome.code == RefusalCode.UNKNOWN_BAND
                ):
                    return f"{head}: a packet with only {survey} {band} points was not refused with unknown_band"
                if [survey, band] not in [
                    list(p) for p in outcome.detail.get("pairs", ())
                ]:
                    return f"{head}: unknown_band refusal does not name {survey} {band} in detail.pairs"
            return None

        self._guarded("exclusion", body)

    def _not_applicable(self, name: str) -> bool:
        if self.has_registry:
            return False
        self.report.add(
            name,
            True,
            f"not applicable: the package declares contract {self.version}",
        )
        return True

    def check_registry(self) -> None:
        """Every pair in a 1.1 declaration is a registered survey and band."""
        if self._not_applicable("registry"):
            return

        def body() -> str | None:
            assert self.declaration is not None
            named: list[tuple[str, tuple[str, str]]] = [
                ("accepted", pair) for pair in sorted(self.declaration.accepted)
            ]
            for head in self.declaration.heads:
                for pair in head.inputs.get(InputKind.BANDS, ()):
                    named.append((f"head {head.name!r} default bands", tuple(pair)))
                for pair in sorted(head.producible or ()):
                    named.append((f"head {head.name!r} producible", pair))
            for where, (survey, band) in named:
                if not is_registered(survey, band, self.version):
                    return (
                        f"{where} names {survey} {band}, which is not a registered "
                        f"survey and band in contract {self.version}"
                    )
            return None

        self._guarded("registry", body)

    def _unproducible_pair(self, head: HeadDeclaration) -> tuple[str, str] | None:
        assert head.producible is not None
        for survey in registered_surveys(self.version):
            for band in registered_bands(survey, self.version):
                if (survey, band) not in head.producible:
                    return survey, band
        return None

    def check_producible(self, samples: Sequence[Packet]) -> None:
        """Default bands are producible, and an unproducible band is refused."""
        if self._not_applicable("producible"):
            return

        def body() -> str | None:
            assert self.declaration is not None
            heads = [h for h in self.declaration.heads if h.producible is not None]
            for head in heads:
                assert head.producible is not None
                outside = [
                    tuple(p)
                    for p in head.inputs.get(InputKind.BANDS, ())
                    if tuple(p) not in head.producible
                ]
                if outside:
                    return f"head {head.name!r} default bands {outside} are not among its producible pairs"
                if not head.producible <= self.declaration.accepted:
                    extra = sorted(head.producible - self.declaration.accepted)
                    return (
                        f"head {head.name!r} producible pairs {extra} are not accepted"
                    )
            base = self._accepted_base(samples)
            if base is None:
                return "no sample has points in an accepted pair"
            default: ObjectResult | None = None
            for head in heads:
                pair = self._unproducible_pair(head)
                if pair is None:
                    continue
                requests = _with_inputs(
                    requests_for(self.declaration, [base]),
                    head.name,
                    base.object_id,
                    InputKind.BANDS,
                    (pair,),
                )
                outcome = self.predict([base], requests)[0].outcomes[head.name]
                code = outcome.code if isinstance(outcome, Refusal) else None
                if code == RefusalCode.UNSUPPORTED_REQUEST.value:
                    continue
                if code in DATA_REFUSALS:
                    if default is None:
                        default = self.predict([base])[0]
                    if _refused_for_the_data(code, default.outcomes[head.name]):
                        continue
                got = f"refusal {code}" if code else "a product"
                return f"head {head.name!r}: a request for unproducible {pair[0]} {pair[1]} got {got}, expected unsupported_request"
            return None

        self._guarded("producible", body)

    def check_ranges(self, samples: Sequence[Packet]) -> None:
        """Products outside a declared validated range carry the matching caveat."""
        if self._not_applicable("ranges"):
            return

        def body() -> str | None:
            assert self.declaration is not None
            heads = [h for h in self.declaration.heads if h.validated_range]
            if not heads:
                return None
            base = self._accepted_base(samples)
            if base is None:
                return "no sample has points in an accepted pair"
            # Every head is checked on every packet, so each bound size needs
            # one packet however many heads declare it.
            sizes = sorted(
                {
                    size
                    for head in heads
                    for n in (
                        head.validated_range.min_points,
                        head.validated_range.max_points,
                    )
                    if n is not None
                    for size in (n - 1, n, n + 1)
                    if size > 0
                }
            )
            packets = list(samples) + [
                _resized(base, size, f"range-n{size}") for size in sizes
            ]
            problem, _ = self._range_problems(packets)
            if problem:
                return problem
            over_maximum_done: set[int] = set()
            for head in heads:
                maximum = head.validated_range.max_points
                if maximum is not None and maximum not in over_maximum_done:
                    over_maximum_done.add(maximum)
                    problem = self._over_maximum_problem(maximum, base)
                    if problem:
                        return problem
                problem = self._span_problem(head, base)
                if problem:
                    return problem
            return None

        self._guarded("ranges", body)

    def _range_problems(
        self,
        packets: Sequence[Packet],
        requests: Sequence[HeadRequest] | None = None,
    ) -> tuple[str | None, list[ObjectResult]]:
        """Predict ``packets`` and check every head's outcome against its range.

        Returns:
            The first range problem, or ``None``, and the results.
        """
        assert self.declaration is not None
        if requests is None:
            requests = requests_for(self.declaration, packets)
        by_head = {r.head: r for r in requests}
        results = self.predict(packets, requests)
        for packet, result in zip(packets, results):
            for head in self.declaration.heads:
                problem = range_problem(
                    self.declaration,
                    head,
                    packet,
                    by_head[head.name],
                    result.outcomes[head.name],
                )
                if problem:
                    return problem, results
        return None, results

    def _over_maximum_problem(self, maximum: int, base: Packet) -> str | None:
        """An over-long curve with non-detections and foreign points, in two orders.

        Every head that declares ``maximum`` must give the same result for
        both orders.
        """
        assert self.declaration is not None
        long = _resized(base, maximum + 20, f"over-max-{maximum}")
        survey, band = self._unaccepted_pair()
        points = tuple(
            replace(p, detected=False) if i % 5 == 0 else p
            for i, p in enumerate(long.points)
        ) + tuple(replace(p, survey=survey, band=band) for p in long.points[:3])
        forward = replace(long, points=points)
        backward = replace(
            long, object_id=f"{long.object_id}-reversed", points=points[::-1]
        )
        problem, (a, b) = self._range_problems([forward, backward])
        if problem:
            return problem
        for head in self.declaration.heads:
            if (
                head.validated_range is None
                or head.validated_range.max_points != maximum
            ):
                continue
            if not outcomes_agree(a.outcomes[head.name], b.outcomes[head.name]):
                return f"head {head.name!r}: an over-long curve gives a different result when its points arrive in reverse order"
        return None

    def _span_problem(self, head: HeadDeclaration, base: Packet) -> str | None:
        """A request whose times reach past the declared span."""
        bounds = head.validated_range
        if (
            bounds is None
            or bounds.max_eval_span_days is None
            or InputKind.TIMES not in head.inputs
        ):
            return None
        assert self.declaration is not None
        packet = replace(base, object_id=f"{head.name}-past-span")
        accepted = [p.time for p in accepted_points(self.declaration, packet)]
        requests = requests_for(self.declaration, [packet])
        default = next(r for r in requests if r.head == head.name)
        times = tuple(default.for_object(packet.object_id)[InputKind.TIMES]) + (
            min(accepted) + bounds.max_eval_span_days + 1.0,
        )
        requests = _with_inputs(
            requests, head.name, packet.object_id, InputKind.TIMES, times
        )
        problem, _ = self._range_problems([packet], requests)
        return problem

    def check_batch_independence(self, samples: Sequence[Packet]) -> None:
        """An object's results do not depend on its batch or batch size."""

        def body() -> str | None:
            pool = [
                _variant(samples[i % len(samples)], i) for i in range(self.max_batch)
            ]
            alone = {p.object_id: self.predict([p])[0] for p in pool[:8]}
            for size in sorted({8, self.max_batch}):
                batch = list(reversed(pool[:size]))
                for result in self.predict(batch):
                    reference = alone.get(result.object_id)
                    if reference is None:
                        continue
                    for head, outcome in result.outcomes.items():
                        if not outcomes_agree(outcome, reference.outcomes[head]):
                            return f"{result.object_id}/{head} differs in a batch of {size}"
            return None

        self._guarded("batch_independence", body)

    def check_json_round_trip(self, samples: Sequence[Packet]) -> None:
        """Results survive a JSON round trip."""

        def body() -> str | None:
            for result in self.predict(samples):
                again = ObjectResult.from_dict(json.loads(json.dumps(result.to_dict())))
                if again.to_dict() != result.to_dict():
                    return f"{result.object_id}: result does not survive JSON"
            return None

        self._guarded("json_round_trip", body)

    def check_determinism(self, samples: Sequence[Packet]) -> None:
        """The same inputs give the same results."""

        def body() -> str | None:
            first, second = self.predict(samples), self.predict(samples)
            for a, b in zip(first, second):
                for head, outcome in a.outcomes.items():
                    if not outcomes_agree(outcome, b.outcomes[head]):
                        return (
                            f"{a.object_id}/{head} differs between two identical calls"
                        )
            return None

        self._guarded("determinism", body)


def run_checks(package: Any, report: Report, max_batch: int = 32) -> Report:
    """Run every check against ``package`` and fill ``report``.

    Args:
        package: The loaded model package.
        report: The report to fill.
        max_batch: The largest batch size to test for batch independence.

    Returns:
        The filled report.
    """
    run = Run(package, report, max(8, max_batch))
    if not run.check_declaration():
        return report
    samples = load_samples()
    run.check_completeness(samples)
    run.check_vocabulary(samples)
    run.check_exclusion(samples)
    run.check_registry()
    run.check_producible(samples)
    run.check_ranges(samples)
    run.check_batch_independence(samples)
    run.check_json_round_trip(samples)
    run.check_determinism(samples)
    return report


__all__ = ["load_samples", "outcomes_agree", "requests_for", "run_checks"]
