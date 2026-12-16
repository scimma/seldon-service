"""Results, declarations, and head requests survive JSON round trips."""

import json
import unittest

from seldon_model_contract import (
    Caveat,
    Declaration,
    HeadDeclaration,
    HeadRequest,
    InputKind,
    ObjectResult,
    OutputKind,
    Product,
    Refusal,
    TimeGrid,
    ValidatedRange,
)


def round_trip(data: dict) -> dict:
    return json.loads(json.dumps(data))


class ObjectResultTests(unittest.TestCase):
    def test_product_refusal_and_caveats_round_trip(self) -> None:
        result = ObjectResult(
            object_id="obj-1",
            outcomes={
                "flux_forecast": Product(
                    kind=OutputKind.FLUX_SERIES,
                    payload={
                        "times": [61000.0, 61001.0],
                        "bands": [["lsst", "g"], ["lsst", "r"]],
                        "flux": [1.0, 2.0],
                        "flux_err": [0.1, 0.2],
                        "zero_point": 27.5,
                    },
                    caveats=(
                        Caveat(
                            "sparse_light_curve",
                            {"n_observations": 3, "min_points": 5},
                        ),
                    ),
                ),
                "redshift": Refusal("unknown_band", "no accepted band", {"pairs": []}),
            },
        )
        again = ObjectResult.from_dict(round_trip(result.to_dict()))
        self.assertEqual(again.to_dict(), result.to_dict())
        self.assertEqual(
            again.outcomes["flux_forecast"].caveats[0].code, "sparse_light_curve"
        )
        self.assertIsInstance(again.outcomes["redshift"], Refusal)

    def test_unknown_codes_load_and_report_unknown(self) -> None:
        caveat = Caveat.from_dict({"code": "brand_new_caveat"})
        refusal = Refusal("brand_new_refusal", "")
        self.assertFalse(caveat.is_known)
        self.assertFalse(refusal.is_known)
        self.assertTrue(Caveat("excluded_points").is_known)
        self.assertTrue(Refusal("unknown_band", "").is_known)

    def test_misaligned_flux_series_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "must align"):
            Product(
                kind=OutputKind.FLUX_SERIES,
                payload={
                    "times": [1.0, 2.0],
                    "bands": [["lsst", "g"]],
                    "flux": [1.0, 2.0],
                    "flux_err": [0.1, 0.2],
                    "zero_point": 27.5,
                },
            )

    def test_class_probabilities_need_numbers(self) -> None:
        with self.assertRaisesRegex(
            ValueError, r"probabilities\.SNIa must be a number"
        ):
            Product(OutputKind.CLASS_PROBABILITIES, {"probabilities": {"SNIa": "high"}})


class ScalarAndNamedValuesTests(unittest.TestCase):
    def test_scalar_and_named_values_round_trip(self) -> None:
        for product in (
            Product(
                OutputKind.SCALAR, {"value": 0.12, "uncertainty": 0.03, "unit": "z"}
            ),
            Product(OutputKind.NAMED_VALUES, {"values": {"t_peak": 12.5, "amp": 3.1}}),
        ):
            with self.subTest(kind=product.kind):
                result = ObjectResult("obj", {"head": product})
                again = ObjectResult.from_dict(round_trip(result.to_dict()))
                self.assertEqual(again.to_dict(), result.to_dict())

    def test_scalar_needs_an_uncertainty(self) -> None:
        with self.assertRaisesRegex(ValueError, "uncertainty is required"):
            Product(OutputKind.SCALAR, {"value": 1.0})

    def test_named_values_need_numbers(self) -> None:
        with self.assertRaisesRegex(ValueError, r"values\.a must be a number"):
            Product(OutputKind.NAMED_VALUES, {"values": {"a": "x"}})


class DeclarationTests(unittest.TestCase):
    def declaration(self) -> Declaration:
        return Declaration(
            package_name="stub",
            package_version="0.1.0",
            contract_version="1.0",
            accepted=frozenset({("lsst", "g"), ("lsst", "r")}),
            heads=(
                HeadDeclaration(
                    "flux_forecast",
                    OutputKind.FLUX_SERIES,
                    {
                        InputKind.TIMES: TimeGrid(0.0, 60.0, 1.0),
                        InputKind.BANDS: (("lsst", "g"), ("lsst", "r")),
                    },
                ),
                HeadDeclaration("classification", OutputKind.CLASS_PROBABILITIES),
            ),
        )

    def test_declaration_round_trips(self) -> None:
        declaration = self.declaration()
        again = Declaration.from_dict(round_trip(declaration.to_dict()))
        self.assertEqual(again.to_dict(), declaration.to_dict())
        self.assertEqual(
            again.head("flux_forecast").inputs[InputKind.TIMES].step_days, 1.0
        )

    def test_string_kinds_are_coerced(self) -> None:
        head = HeadDeclaration("x", "flux_series", {"bands": (("lsst", "g"),)})
        self.assertIs(head.output_kind, OutputKind.FLUX_SERIES)
        self.assertEqual(head.to_dict()["inputs"], {"bands": [["lsst", "g"]]})

    def test_duplicate_head_names_are_rejected(self) -> None:
        data = self.declaration().to_dict()
        data["heads"].append(data["heads"][0])
        with self.assertRaisesRegex(ValueError, "unique names"):
            Declaration.from_dict(data)

    def test_unknown_output_kind_is_rejected(self) -> None:
        data = self.declaration().to_dict()
        data["heads"][1]["output_kind"] = "hologram"
        with self.assertRaisesRegex(ValueError, "output_kind is not a known kind"):
            Declaration.from_dict(data)


class HeadFieldsAddedIn1_1Tests(unittest.TestCase):
    """The optional head fields contract 1.1 added."""

    def flux_head(self, **fields) -> HeadDeclaration:
        return HeadDeclaration(
            "flux_forecast",
            OutputKind.FLUX_SERIES,
            {
                InputKind.TIMES: TimeGrid(0.0, 60.0, 1.0),
                InputKind.BANDS: (("lsst", "g"),),
            },
            **fields,
        )

    def test_a_1_0_head_serializes_without_new_keys(self) -> None:
        self.assertEqual(
            set(self.flux_head().to_dict()),
            {"name", "output_kind", "inputs", "description"},
        )
        self.assertEqual(self.flux_head().fields_added_in_1_1(), ())

    def test_all_three_fields_round_trip(self) -> None:
        flux = self.flux_head(
            validated_range=ValidatedRange(
                min_points=8, max_points=256, max_eval_span_days=1104.0
            ),
            producible=frozenset({("lsst", "g"), ("lsst", "r")}),
        )
        redshift = HeadDeclaration(
            "redshift", OutputKind.SCALAR, uncertainty_calibrated=False
        )
        for head in (flux, redshift):
            again = HeadDeclaration.from_dict(round_trip(head.to_dict()))
            self.assertEqual(again, head)
            self.assertEqual(again.to_dict(), head.to_dict())
        self.assertEqual(
            flux.to_dict()["validated_range"],
            {"min_points": 8, "max_points": 256, "max_eval_span_days": 1104.0},
        )
        self.assertEqual(flux.to_dict()["producible"], [["lsst", "g"], ["lsst", "r"]])
        self.assertIs(redshift.to_dict()["uncertainty_calibrated"], False)
        self.assertEqual(flux.fields_added_in_1_1(), ("validated_range", "producible"))
        self.assertEqual(redshift.fields_added_in_1_1(), ("uncertainty_calibrated",))

    def test_a_range_may_set_only_some_bounds(self) -> None:
        head = self.flux_head(validated_range=ValidatedRange(max_eval_span_days=400.0))
        self.assertEqual(
            head.to_dict()["validated_range"], {"max_eval_span_days": 400.0}
        )
        again = HeadDeclaration.from_dict(round_trip(head.to_dict()))
        self.assertIsNone(again.validated_range.min_points)

    def test_calibration_is_only_for_scalar_heads(self) -> None:
        with self.assertRaisesRegex(
            ValueError, r"head\[flux_forecast\]\.uncertainty_calibrated"
        ):
            self.flux_head(uncertainty_calibrated=True)

    def test_calibration_must_be_true_or_false(self) -> None:
        data = HeadDeclaration("z", OutputKind.SCALAR).to_dict()
        data["uncertainty_calibrated"] = "yes"
        with self.assertRaisesRegex(ValueError, r"head\[z\]\.uncertainty_calibrated"):
            HeadDeclaration.from_dict(data)

    def test_producible_needs_a_bands_input(self) -> None:
        with self.assertRaisesRegex(ValueError, r"head\[c\]\.producible"):
            HeadDeclaration(
                "c",
                OutputKind.CLASS_PROBABILITIES,
                producible=frozenset({("lsst", "g")}),
            )

    def test_range_bounds_are_checked(self) -> None:
        with self.assertRaisesRegex(ValueError, "min_points"):
            ValidatedRange(min_points=40, max_points=30)
        with self.assertRaisesRegex(ValueError, "max_points"):
            ValidatedRange(max_points=0)
        with self.assertRaisesRegex(ValueError, "max_eval_span_days"):
            ValidatedRange(max_eval_span_days=-1.0)
        with self.assertRaisesRegex(ValueError, "at least one"):
            ValidatedRange()

    def test_a_stored_1_0_head_parses_with_new_fields_absent(self) -> None:
        head = HeadDeclaration.from_dict(
            {"name": "c", "output_kind": "class_probabilities", "inputs": {}}
        )
        self.assertIsNone(head.validated_range)
        self.assertIsNone(head.uncertainty_calibrated)
        self.assertIsNone(head.producible)


class HeadRequestTests(unittest.TestCase):
    def test_request_round_trips_with_per_object_inputs(self) -> None:
        request = HeadRequest(
            "flux_forecast",
            {
                "a": {InputKind.TIMES: (1.0, 2.0), InputKind.BANDS: (("lsst", "g"),)},
                "b": {InputKind.TIMES: (5.0,), InputKind.BANDS: (("lsst", "r"),)},
            },
        )
        again = HeadRequest.from_dict(round_trip(request.to_dict()))
        self.assertEqual(again.to_dict(), request.to_dict())
        self.assertEqual(again.for_object("b")[InputKind.TIMES], (5.0,))
        self.assertEqual(dict(again.for_object("missing")), {})


class TimeGridTests(unittest.TestCase):
    def test_grid_runs_from_first_observation_to_days_past_last(self) -> None:
        grid = TimeGrid(start_days=0.0, days_past_last=3.0, step_days=1.0)
        self.assertEqual(
            grid.resolve(100.0, 101.5), (100.0, 101.0, 102.0, 103.0, 104.0)
        )

    def test_two_objects_get_different_grids(self) -> None:
        grid = TimeGrid(0.0, 2.0, 1.0)
        self.assertNotEqual(grid.resolve(10.0, 11.0), grid.resolve(10.0, 15.0))

    def test_non_positive_step_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TimeGrid(0.0, 1.0, 0.0)


if __name__ == "__main__":
    unittest.main()
