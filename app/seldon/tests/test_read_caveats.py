"""Tests for the messages the service gives caveats."""

from django.test import SimpleTestCase
from seldon_model_contract.vocabulary import CaveatCode

from seldon.read.caveats import MESSAGES, UNKNOWN_MESSAGE, describe_caveats


class DescribeCaveatsTests(SimpleTestCase):
    """Every caveat gets a message; its code and detail are kept."""

    def message(self, code: str, detail: dict | None) -> str:
        """Describe one caveat.

        Args:
            code: Its code.
            detail: Its detail.

        Returns:
            Its message.
        """
        (found,) = describe_caveats([{"code": code, "detail": detail}])
        self.assertEqual(found["code"], code)
        self.assertEqual(found["detail"], detail or {})
        return found["message"]

    def test_each_code_uses_its_details(self) -> None:
        """The figures and bands in the detail appear in the message."""
        for code, detail, expected in (
            ("sparse_light_curve", {"n_observations": 3, "min_points": 8}, ("3", "8")),
            ("negative_flux_only", {"n_points": 59}, ("59", "negative")),
            (
                "untrained_band",
                {"bands": [["lsst", "u"], ["lsst", "y"]]},
                ("lsst u, lsst y",),
            ),
            ("eval_span_beyond_training", {"eval_span_days": 1200.25}, ("1200.2",)),
            (
                "excluded_points",
                {"n_points": 4, "pairs": [["ztf", "g"]]},
                ("4", "ztf g"),
            ),
            (
                "truncated_light_curve",
                {"n_observations": 300, "max_points": 256},
                ("300", "256"),
            ),
        ):
            with self.subTest(code=code):
                message = self.message(code, detail)
                for text in expected:
                    self.assertIn(text, message)

    def test_every_code_of_the_model_contract_has_a_message(self) -> None:
        """A code added to the vocabulary needs a message here, as does the
        one the service adds to products itself."""
        self.assertEqual(
            set(MESSAGES),
            {code.value for code in CaveatCode} | {"negative_flux_only"},
        )

    def test_missing_detail_still_gives_a_message(self) -> None:
        """Without its details a known caveat keeps a plain sentence with no
        unfilled placeholder."""
        for code in MESSAGES:
            for detail in ({}, None, {"unexpected": 1}):
                with self.subTest(code=code, detail=detail):
                    message = self.message(code, detail)
                    self.assertTrue(message)
                    self.assertNotIn("{", message)
                    self.assertNotEqual(message, UNKNOWN_MESSAGE)

    def test_unknown_code_is_kept_with_a_general_message(self) -> None:
        """A code outside the vocabulary is passed on unchanged."""
        self.assertEqual(self.message("cosmic_ray", {"n": 1}), UNKNOWN_MESSAGE)
