"""The registry of survey names and band spellings."""

import unittest

from seldon_model_contract import is_registered, registered_surveys


class RegistryTests(unittest.TestCase):
    def test_surveys_are_the_six_named_by_contract_1_1(self) -> None:
        self.assertEqual(
            set(registered_surveys("1.1")),
            {"lsst", "ztf", "roman", "ps1", "des", "jwst"},
        )

    def test_spellings_are_exact_and_case_sensitive(self) -> None:
        self.assertTrue(is_registered("des", "y", "1.1"))
        self.assertFalse(is_registered("des", "Y", "1.1"))
        self.assertTrue(is_registered("roman", "F146", "1.1"))
        self.assertFalse(is_registered("roman", "f146", "1.1"))
        self.assertTrue(is_registered("jwst", "F444W", "1.1"))

    def test_bands_are_registered_per_survey(self) -> None:
        self.assertTrue(is_registered("lsst", "u", "1.1"))
        self.assertFalse(is_registered("ztf", "u", "1.1"))
        self.assertTrue(is_registered("ps1", "g", "1.1"))
        self.assertFalse(is_registered("ps1", "u", "1.1"))

    def test_unknown_survey_is_not_registered(self) -> None:
        self.assertFalse(is_registered("conformance-kit", "unknown", "1.1"))
        self.assertFalse(is_registered("hst", "F606W", "1.1"))

    def test_registry_starts_in_1_1(self) -> None:
        self.assertFalse(is_registered("lsst", "g", "1.0"))
        self.assertEqual(registered_surveys("1.0"), ())

    def test_jwst_has_the_29_nircam_filters(self) -> None:
        nircam = (
            "F070W F090W F115W F140M F150W F150W2 F162M F164N F182M F187N F200W "
            "F210M F212N F250M F277W F300M F322W2 F323N F335M F356W F360M F405N "
            "F410M F430M F444W F460M F466N F470N F480M"
        ).split()
        self.assertEqual(len(nircam), 29)
        for band in nircam:
            self.assertTrue(is_registered("jwst", band, "1.1"), band)


if __name__ == "__main__":
    unittest.main()
