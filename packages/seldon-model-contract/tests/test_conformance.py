"""The conformance kit passes a conforming stub and fails each broken one."""

import io
import unittest
from dataclasses import replace
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from seldon_model_contract import (
    Caveat,
    Declaration,
    HeadDeclaration,
    HeadRequest,
    InputKind,
    ObjectResult,
    Outcome,
    OutputKind,
    Packet,
    Product,
    Refusal,
    TimeGrid,
    ValidatedRange,
)
from seldon_model_contract.conformance import check_package
from seldon_model_contract.conformance.checks import load_samples
from seldon_model_contract.conformance.__main__ import main

ACCEPTED = frozenset(
    {("lsst", b) for b in "ugrizy"} | {("roman", b) for b in ("F062", "F106", "F158")}
)


class ConformingStub:
    """Accepts LSST and Roman points; forecasts flux as a smooth function of them."""

    def describe(self) -> Declaration:
        return Declaration(
            package_name="conforming-stub",
            package_version="0.1.0",
            contract_version="1.0",
            accepted=ACCEPTED,
            heads=(
                HeadDeclaration(
                    "flux_forecast",
                    OutputKind.FLUX_SERIES,
                    {
                        InputKind.TIMES: TimeGrid(0.0, 10.0, 5.0),
                        InputKind.BANDS: (("lsst", "g"), ("lsst", "r")),
                    },
                ),
                HeadDeclaration("classification", OutputKind.CLASS_PROBABILITIES),
            ),
        )

    def accepted_points(self, packet: Packet) -> list:
        return [p for p in packet.points if (p.survey, p.band) in ACCEPTED]

    def level(self, packet: Packet) -> float:
        points = self.accepted_points(packet)
        return sum(p.flux * 10 ** (-0.4 * (p.zero_point - 27.5)) for p in points) / len(
            points
        )

    def caveats(self, packet: Packet) -> tuple[Caveat, ...]:
        foreign = sorted(
            {(p.survey, p.band) for p in packet.points} - ACCEPTED, key=str
        )
        if not foreign:
            return ()
        n = sum((p.survey, p.band) not in ACCEPTED for p in packet.points)
        return (
            Caveat(
                "excluded_points", {"pairs": [list(p) for p in foreign], "n_points": n}
            ),
        )

    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int):
        if not self.accepted_points(packet):
            foreign = sorted({(p.survey, p.band) for p in packet.points}, key=str)
            return Refusal(
                "unknown_band",
                "no accepted points",
                {"pairs": [list(p) for p in foreign]},
            )
        level = self.level(packet)
        if request.head == "classification":
            return Product(
                OutputKind.CLASS_PROBABILITIES,
                {"probabilities": {"SNIa": 0.7, "SNII": 0.3}},
                self.caveats(packet),
            )
        inputs = request.for_object(packet.object_id)
        times = inputs[InputKind.TIMES]
        bands = inputs[InputKind.BANDS]
        grid = [(t, b) for t in times for b in bands]
        return Product(
            OutputKind.FLUX_SERIES,
            {
                "times": [t for t, _ in grid],
                "bands": [list(b) for _, b in grid],
                "flux": [level for _ in grid],
                "flux_err": [0.1 * level for _ in grid],
                "zero_point": 27.5,
            },
            self.caveats(packet),
        )

    def predict(
        self, packets: Sequence[Packet], requests: Sequence[HeadRequest]
    ) -> list[ObjectResult]:
        return [
            ObjectResult(
                p.object_id,
                {r.head: self.outcome(p, r, len(packets)) for r in requests},
            )
            for p in packets
        ]


class ZtfAsLsstStub(ConformingStub):
    """Reads every point as if its band were LSST, ignoring the survey."""

    def accepted_points(self, packet: Packet) -> list:
        return [p for p in packet.points if ("lsst", p.band) in ACCEPTED]

    def caveats(self, packet: Packet) -> tuple[Caveat, ...]:
        return ()


class UnknownCaveatStub(ConformingStub):
    def caveats(self, packet: Packet) -> tuple[Caveat, ...]:
        return (Caveat("made_up_caveat"),) + super().caveats(packet)


class BatchDependentStub(ConformingStub):
    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int):
        outcome = super().outcome(packet, request, batch_size)
        if (
            isinstance(outcome, Product)
            and outcome.kind is OutputKind.CLASS_PROBABILITIES
        ):
            share = 1.0 / (1 + batch_size)
            return Product(
                outcome.kind,
                {"probabilities": {"SNIa": 1 - share, "SNII": share}},
                outcome.caveats,
            )
        return outcome


class MissingHeadStub(ConformingStub):
    def predict(self, packets, requests):  # noqa: ANN001, ANN201
        results = super().predict(packets, requests)
        first = results[0]
        results[0] = ObjectResult(
            first.object_id,
            {h: o for h, o in first.outcomes.items() if h != "classification"},
        )
        return results


class DropsAtBatchSizeStub(ConformingStub):
    """Loses every result once a batch reaches eight objects."""

    def predict(self, packets, requests):  # noqa: ANN001, ANN201
        return [] if len(packets) >= 8 else super().predict(packets, requests)


class RefuseMixedStub(ConformingStub):
    """Refuses any object carrying an unaccepted point, even with accepted ones."""

    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int):
        if any((p.survey, p.band) not in ACCEPTED for p in packet.points):
            return Refusal("unknown_band", "foreign points", {"pairs": []})
        return super().outcome(packet, request, batch_size)


class UnnamedRefusalStub(ConformingStub):
    """Refuses objects with no accepted points without naming the pairs."""

    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int):
        outcome = super().outcome(packet, request, batch_size)
        if isinstance(outcome, Refusal):
            return Refusal(outcome.code, outcome.message, {"pairs": []})
        return outcome


class MiscountedExclusionStub(ConformingStub):
    def caveats(self, packet: Packet) -> tuple[Caveat, ...]:
        return tuple(
            Caveat(c.code, {**c.detail, "n_points": 1}) for c in super().caveats(packet)
        )


class NondeterministicStub(ConformingStub):
    def __init__(self) -> None:
        self.calls = 0

    def predict(self, packets, requests):  # noqa: ANN001, ANN201
        self.calls += 1
        results = super().predict(packets, requests)
        share = 0.3 + 0.01 * self.calls
        return [
            ObjectResult(
                r.object_id,
                {
                    head: (
                        Product(
                            OutputKind.CLASS_PROBABILITIES,
                            {"probabilities": {"SNIa": 1 - share, "SNII": share}},
                            o.caveats,
                        )
                        if head == "classification" and isinstance(o, Product)
                        else o
                    )
                    for head, o in r.outcomes.items()
                },
            )
            for r in results
        ]


class NonJsonPayloadStub(ConformingStub):
    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int):
        outcome = super().outcome(packet, request, batch_size)
        if isinstance(outcome, Product) and request.head == "classification":
            return Product(
                outcome.kind,
                {"probabilities": {"SNIa": 1.0}, "labels": {"SNIa"}},
                outcome.caveats,
            )
        return outcome


class RaisingDescribeStub(ConformingStub):
    def describe(self) -> Declaration:
        raise RuntimeError("checkpoint missing")


class Accepts1_0Unregistered(ConformingStub):
    """A 1.0 package naming a survey contract 1.1 does not register."""

    accepted = ACCEPTED | {("hst", "F606W")}
    version = "1.0"

    def describe(self) -> Declaration:
        declaration = super().describe()
        return Declaration(
            declaration.package_name,
            declaration.package_version,
            self.version,
            self.accepted,
            declaration.heads,
        )


class Accepts1_1Unregistered(Accepts1_0Unregistered):
    version = "1.1"


class RangeOn1_0Stub(ConformingStub):
    """Declares 1.0 but sets a field contract 1.1 added."""

    def describe(self) -> Declaration:
        declaration = super().describe()
        flux, classification = declaration.heads
        return Declaration(
            declaration.package_name,
            declaration.package_version,
            "1.0",
            declaration.accepted,
            (
                flux,
                HeadDeclaration(
                    classification.name,
                    classification.output_kind,
                    validated_range=ValidatedRange(min_points=4),
                ),
            ),
        )


class UnsupportedRequestStub(ConformingStub):
    """Refuses classification with the 1.1 code while declaring 1.0."""

    version = "1.0"

    def describe(self) -> Declaration:
        declaration = super().describe()
        return Declaration(
            declaration.package_name,
            declaration.package_version,
            self.version,
            declaration.accepted,
            declaration.heads,
        )

    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int) -> Outcome:
        if request.head == "classification" and self.accepted_points(packet):
            return Refusal("unsupported_request", "no classifier", {})
        return super().outcome(packet, request, batch_size)


class UnsupportedRequest1_1Stub(UnsupportedRequestStub):
    version = "1.1"


PRODUCIBLE = frozenset(("lsst", b) for b in "ugrizy")
RANGE = ValidatedRange(min_points=4, max_points=60, max_eval_span_days=200.0)


class Conforming1_1Stub(ConformingStub):
    """A 1.1 package: producible LSST bands and a validated range on both heads.

    It thins an over-long curve to evenly spaced points in time order, so the
    result does not depend on the order points arrive in.
    """

    producible = PRODUCIBLE
    defaults = (("lsst", "g"), ("lsst", "r"))
    range = RANGE

    def describe(self) -> Declaration:
        return Declaration(
            package_name="conforming-stub-1-1",
            package_version="0.2.0",
            contract_version="1.1",
            accepted=ACCEPTED,
            heads=(
                HeadDeclaration(
                    "flux_forecast",
                    OutputKind.FLUX_SERIES,
                    {
                        InputKind.TIMES: TimeGrid(0.0, 10.0, 5.0),
                        InputKind.BANDS: self.defaults,
                    },
                    validated_range=self.range,
                    producible=self.producible,
                ),
                HeadDeclaration(
                    "classification",
                    OutputKind.CLASS_PROBABILITIES,
                    validated_range=self.range,
                ),
            ),
        )

    def used_points(self, packet: Packet) -> list:
        points = sorted(
            self.accepted_points(packet), key=lambda p: (p.time, p.band, p.flux)
        )
        limit = self.range.max_points
        if len(points) <= limit:
            return points
        step = (len(points) - 1) / (limit - 1)
        return [points[round(i * step)] for i in range(limit)]

    def level(self, packet: Packet) -> float:
        points = self.used_points(packet)
        return sum(p.flux * 10 ** (-0.4 * (p.zero_point - 27.5)) for p in points) / len(
            points
        )

    def range_caveats(self, packet: Packet, request: HeadRequest) -> list[Caveat]:
        points = self.accepted_points(packet)
        n = len(points)
        caveats = []
        if n < self.range.min_points:
            caveats.append(
                Caveat(
                    "sparse_light_curve",
                    {"n_observations": n, "min_points": self.range.min_points},
                )
            )
        if n > self.range.max_points:
            caveats.append(
                Caveat(
                    "truncated_light_curve",
                    {"n_observations": n, "max_points": self.range.max_points},
                )
            )
        times = request.for_object(packet.object_id).get(InputKind.TIMES)
        if times:
            span = max(times) - min(p.time for p in points)
            if span > self.range.max_eval_span_days:
                caveats.append(
                    Caveat("eval_span_beyond_training", {"eval_span_days": span})
                )
        return caveats

    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int) -> Outcome:
        outcome = super().outcome(packet, request, batch_size)
        if isinstance(outcome, Refusal):
            return outcome
        bands = request.for_object(packet.object_id).get(InputKind.BANDS, ())
        if any(tuple(b) not in self.producible for b in bands):
            return Refusal("unsupported_request", "band not producible", {})
        return Product(
            outcome.kind,
            outcome.payload,
            outcome.caveats + tuple(self.range_caveats(packet, request)),
        )


class Unregistered1_1Stub(Conforming1_1Stub):
    producible = PRODUCIBLE | {("lsst", "Y")}


class DefaultsNotProducibleStub(Conforming1_1Stub):
    defaults = (("lsst", "g"), ("roman", "F062"))


class UnproducibleAsUnknownBandStub(Conforming1_1Stub):
    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int) -> Outcome:
        outcome = super().outcome(packet, request, batch_size)
        if isinstance(outcome, Refusal) and outcome.code == "unsupported_request":
            return Refusal("unknown_band", "band not producible", {"pairs": []})
        return outcome


class ProducibleNotAcceptedStub(Conforming1_1Stub):
    producible = PRODUCIBLE | {("ztf", "g")}


class ProductForUnproducibleBandStub(Conforming1_1Stub):
    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int) -> Outcome:
        outcome = super().outcome(packet, request, batch_size)
        if isinstance(outcome, Refusal) and outcome.code == "unsupported_request":
            return ConformingStub.outcome(self, packet, request, batch_size)
        return outcome


class ZeroPointRefusalStub(Conforming1_1Stub):
    """Refuses every object that has a point without a zero point."""

    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int) -> Outcome:
        if any(p.zero_point is None for p in packet.points):
            return Refusal("missing_zero_point", "no zero point", {})
        return super().outcome(packet, request, batch_size)


class NoTruncationCaveatStub(Conforming1_1Stub):
    def range_caveats(self, packet: Packet, request: HeadRequest) -> list[Caveat]:
        return [
            c
            for c in super().range_caveats(packet, request)
            if c.code != "truncated_light_curve"
        ]


class MiscountedTruncationStub(Conforming1_1Stub):
    def range_caveats(self, packet: Packet, request: HeadRequest) -> list[Caveat]:
        return [
            (
                Caveat(c.code, {**c.detail, "n_observations": self.range.max_points})
                if c.code == "truncated_light_curve"
                else c
            )
            for c in super().range_caveats(packet, request)
        ]


class RefusesOverRangeStub(Conforming1_1Stub):
    def outcome(self, packet: Packet, request: HeadRequest, batch_size: int) -> Outcome:
        if len(self.accepted_points(packet)) > self.range.max_points:
            return Refusal("incompatible_checkpoint", "too many points", {})
        return super().outcome(packet, request, batch_size)


class NoSparseCaveatStub(Conforming1_1Stub):
    def range_caveats(self, packet: Packet, request: HeadRequest) -> list[Caveat]:
        return [
            c
            for c in super().range_caveats(packet, request)
            if c.code != "sparse_light_curve"
        ]


class NoSpanCaveatStub(Conforming1_1Stub):
    def range_caveats(self, packet: Packet, request: HeadRequest) -> list[Caveat]:
        return [
            c
            for c in super().range_caveats(packet, request)
            if c.code != "eval_span_beyond_training"
        ]


class OrderDependentTruncationStub(Conforming1_1Stub):
    """Keeps the first points it is given instead of thinning them in time order."""

    def used_points(self, packet: Packet) -> list:
        return self.accepted_points(packet)[: self.range.max_points]


def failed_checks(package: object) -> set[str]:
    return {
        r.name
        for r in check_package(package, "stub", max_batch=12).results
        if not r.passed
    }


class ConformanceKitTests(unittest.TestCase):
    def test_conforming_stub_passes_every_check(self) -> None:
        report = check_package(ConformingStub(), "stub", max_batch=12)
        self.assertTrue(report.passed, report.render())
        self.assertEqual(
            [r.name for r in report.results],
            [
                "declaration",
                "completeness",
                "vocabulary",
                "exclusion",
                "registry",
                "producible",
                "ranges",
                "batch_independence",
                "json_round_trip",
                "determinism",
            ],
        )

    def test_reading_ztf_g_as_lsst_g_fails_exclusion(self) -> None:
        self.assertIn("exclusion", failed_checks(ZtfAsLsstStub()))

    def test_unknown_caveat_code_fails_vocabulary(self) -> None:
        self.assertEqual(failed_checks(UnknownCaveatStub()), {"vocabulary"})

    def test_batch_dependent_output_fails_batch_independence(self) -> None:
        self.assertEqual(failed_checks(BatchDependentStub()), {"batch_independence"})

    def test_omitted_head_fails_completeness(self) -> None:
        self.assertIn("completeness", failed_checks(MissingHeadStub()))

    def test_dropping_results_at_larger_batches_fails(self) -> None:
        self.assertIn("batch_independence", failed_checks(DropsAtBatchSizeStub()))

    def test_refusing_objects_that_still_have_accepted_points_fails_exclusion(
        self,
    ) -> None:
        self.assertEqual(failed_checks(RefuseMixedStub()), {"exclusion"})

    def test_refusal_that_does_not_name_the_pairs_fails_exclusion(self) -> None:
        self.assertEqual(failed_checks(UnnamedRefusalStub()), {"exclusion"})

    def test_wrong_excluded_point_count_fails_exclusion(self) -> None:
        self.assertEqual(failed_checks(MiscountedExclusionStub()), {"exclusion"})

    def test_nondeterministic_output_fails_determinism(self) -> None:
        self.assertIn("determinism", failed_checks(NondeterministicStub()))

    def test_payload_that_is_not_json_fails_round_trip(self) -> None:
        self.assertEqual(failed_checks(NonJsonPayloadStub()), {"json_round_trip"})

    def test_describe_that_raises_is_a_failed_declaration(self) -> None:
        report = check_package(RaisingDescribeStub(), "stub")
        self.assertEqual(
            [(r.name, r.passed) for r in report.results], [("declaration", False)]
        )
        self.assertIn("RuntimeError: checkpoint missing", report.results[0].message)

    def test_unsupported_contract_major_stops_at_the_declaration(self) -> None:
        stub = ConformingStub()
        declaration = stub.describe()
        stub.describe = lambda: Declaration(  # type: ignore[method-assign]
            declaration.package_name,
            declaration.package_version,
            "2.0",
            declaration.accepted,
            declaration.heads,
        )
        report = check_package(stub, "stub")
        self.assertEqual(
            [(r.name, r.passed) for r in report.results], [("declaration", False)]
        )


class Contract1_1Tests(unittest.TestCase):
    """The kit judges each package by the contract version it declares."""

    def test_conforming_1_1_stub_passes_every_check(self) -> None:
        report = check_package(Conforming1_1Stub(), "stub", max_batch=12)
        self.assertTrue(report.passed, report.render())

    def test_unregistered_pair_passes_at_1_0_and_fails_registry_at_1_1(self) -> None:
        self.assertEqual(failed_checks(Accepts1_0Unregistered()), set())
        report = check_package(Accepts1_1Unregistered(), "stub", max_batch=12)
        failures = {r.name: r.message for r in report.results if not r.passed}
        self.assertEqual(set(failures), {"registry"})
        self.assertIn("hst F606W", failures["registry"])

    def test_unregistered_producible_band_fails_registry(self) -> None:
        self.assertIn("registry", failed_checks(Unregistered1_1Stub()))

    def test_a_1_1_field_in_a_1_0_declaration_fails_the_declaration(self) -> None:
        report = check_package(RangeOn1_0Stub(), "stub")
        self.assertEqual(
            [(r.name, r.passed) for r in report.results], [("declaration", False)]
        )
        self.assertIn("validated_range", report.results[0].message)

    def test_1_1_code_fails_vocabulary_at_1_0_and_passes_at_1_1(self) -> None:
        self.assertIn("vocabulary", failed_checks(UnsupportedRequestStub()))
        self.assertNotIn("vocabulary", failed_checks(UnsupportedRequest1_1Stub()))

    def test_defaults_outside_producible_fail_producible(self) -> None:
        self.assertIn("producible", failed_checks(DefaultsNotProducibleStub()))

    def test_unproducible_band_refused_with_unknown_band_fails_producible(
        self,
    ) -> None:
        self.assertEqual(failed_checks(UnproducibleAsUnknownBandStub()), {"producible"})

    def test_producible_pair_outside_accepted_fails_producible(self) -> None:
        report = check_package(ProducibleNotAcceptedStub(), "stub", max_batch=12)
        failures = {r.name: r.message for r in report.results if not r.passed}
        self.assertEqual(set(failures), {"producible"})
        self.assertIn("not accepted", failures["producible"])

    def test_a_product_for_an_unproducible_band_fails_producible(self) -> None:
        report = check_package(ProductForUnproducibleBandStub(), "stub", max_batch=12)
        failures = {r.name: r.message for r in report.results if not r.passed}
        self.assertEqual(set(failures), {"producible"})
        self.assertIn("got a product", failures["producible"])

    def test_the_data_refusal_the_object_earns_satisfies_producible(self) -> None:
        stub = ZeroPointRefusalStub()
        samples = [
            replace(
                p,
                points=tuple(replace(pt, zero_point=None) for pt in p.points),
            )
            for p in load_samples()
        ]
        with mock.patch(
            "seldon_model_contract.conformance.checks.load_samples",
            return_value=samples,
        ):
            report = check_package(stub, "stub", max_batch=12)
        results = {r.name: r for r in report.results}
        self.assertTrue(results["producible"].passed, results["producible"].message)

    def test_1_1_checks_are_not_applicable_to_a_1_0_package(self) -> None:
        report = check_package(ConformingStub(), "stub", max_batch=12)
        results = {r.name: r for r in report.results}
        for name in ("registry", "producible", "ranges"):
            with self.subTest(check=name):
                self.assertTrue(results[name].passed)
                self.assertTrue(results[name].message.startswith("not applicable"))

    def test_missing_truncation_caveat_fails_ranges(self) -> None:
        self.assertEqual(failed_checks(NoTruncationCaveatStub()), {"ranges"})

    def test_wrong_truncation_count_fails_ranges(self) -> None:
        self.assertEqual(failed_checks(MiscountedTruncationStub()), {"ranges"})

    def test_refusing_an_over_range_object_passes(self) -> None:
        self.assertEqual(failed_checks(RefusesOverRangeStub()), set())

    def test_missing_sparse_caveat_fails_ranges(self) -> None:
        self.assertEqual(failed_checks(NoSparseCaveatStub()), {"ranges"})

    def test_missing_span_caveat_fails_ranges(self) -> None:
        self.assertEqual(failed_checks(NoSpanCaveatStub()), {"ranges"})

    def test_truncation_that_depends_on_point_order_fails_ranges(self) -> None:
        self.assertIn("ranges", failed_checks(OrderDependentTruncationStub()))


class CommandLineTests(unittest.TestCase):
    def test_exit_codes_follow_the_report(self) -> None:
        with mock.patch(
            "seldon_model_contract.conformance.__main__.load_package",
            side_effect=[ConformingStub(), UnknownCaveatStub()],
        ):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["good", "--max-batch", "8"]), 0)
                self.assertEqual(main(["bad", "--max-batch", "8"]), 1)
        self.assertIn("FAIL  vocabulary", out.getvalue())

    def test_package_that_fails_to_import_exits_two(self) -> None:
        with mock.patch(
            "seldon_model_contract.conformance.__main__.load_package",
            side_effect=ImportError("No module named 'torch'"),
        ):
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(["broken"]), 2)
        self.assertIn("No module named 'torch'", err.getvalue())

    def test_unloadable_package_exits_two(self) -> None:
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["no-such-package"]), 2)
        self.assertIn("no-such-package", err.getvalue())


if __name__ == "__main__":
    unittest.main()
