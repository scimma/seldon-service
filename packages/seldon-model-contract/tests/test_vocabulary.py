"""The vocabularies, the minor version each code arrived in, and the version rule."""

import unittest

from seldon_model_contract import (
    CaveatCode,
    RefusalCode,
    caveat_known_at,
    is_supported,
    refusal_known_at,
)
from seldon_model_contract.results import Caveat, Refusal
from seldon_model_contract.version import ContractVersion


class VocabularyTests(unittest.TestCase):
    def test_refusal_codes_are_the_four_from_1_0_and_unsupported_request(self) -> None:
        self.assertEqual(
            {c.value for c in RefusalCode},
            {
                "missing_zero_point",
                "unknown_band",
                "no_usable_observations",
                "incompatible_checkpoint",
                "unsupported_request",
            },
        )

    def test_caveat_codes_add_truncated_light_curve(self) -> None:
        self.assertEqual(
            {c.value for c in CaveatCode},
            {
                "sparse_light_curve",
                "untrained_band",
                "eval_span_beyond_training",
                "excluded_points",
                "truncated_light_curve",
            },
        )


class KnownAtVersionTests(unittest.TestCase):
    def test_codes_from_1_0_are_known_at_1_0_and_1_1(self) -> None:
        for version in ("1.0", "1.1"):
            self.assertTrue(refusal_known_at("unknown_band", version))
            self.assertTrue(caveat_known_at("sparse_light_curve", version))

    def test_codes_added_in_1_1_are_not_known_at_1_0(self) -> None:
        self.assertFalse(refusal_known_at("unsupported_request", "1.0"))
        self.assertTrue(refusal_known_at("unsupported_request", "1.1"))
        self.assertFalse(caveat_known_at("truncated_light_curve", "1.0"))
        self.assertTrue(caveat_known_at("truncated_light_curve", "1.1"))

    def test_invented_codes_are_known_at_no_version(self) -> None:
        self.assertFalse(refusal_known_at("made_up", "1.1"))
        self.assertFalse(caveat_known_at("made_up", "1.1"))

    def test_a_reader_knows_every_code_it_ships_with(self) -> None:
        # The service reads is_known as "known to this reader", whatever minor
        # version the package declared.
        self.assertTrue(Refusal("unsupported_request", "m").is_known)
        self.assertTrue(Caveat("truncated_light_curve", {}).is_known)


class VersionTests(unittest.TestCase):
    def test_same_major_older_minor_is_supported(self) -> None:
        self.assertTrue(is_supported("1.0", "1.2"))

    def test_newer_minor_is_not_supported(self) -> None:
        self.assertFalse(is_supported("1.3", "1.2"))

    def test_other_major_is_not_supported(self) -> None:
        self.assertFalse(is_supported("2.0", "1.0"))

    def test_malformed_version_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ContractVersion.parse("one")

    def test_a_1_0_package_is_supported_by_a_1_1_service(self) -> None:
        self.assertTrue(is_supported("1.0"))
        self.assertTrue(is_supported("1.1"))


if __name__ == "__main__":
    unittest.main()
