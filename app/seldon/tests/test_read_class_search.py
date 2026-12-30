"""Tests for the ranking of objects by class.

These need the compose ``db`` service; run them with ``run/seldonctl
slim_dev test``.
"""

from datetime import date, datetime, timedelta
from typing import Any
from unittest import mock

from django.test import TestCase

from seldon.api.errors import ApiError
from seldon.models import (
    HeadRevision,
    ModelDeployment,
    Product,
    RubinObject,
    night_of,
)
from seldon.read import class_store
from seldon.read.class_search import class_search
from seldon.read.class_store import refresh_class_scores
from seldon.tests.test_alert_report import (
    CLASSES,
    EPOCH,
    FLUX,
    REFERENCE,
    at,
    make_delivery,
    make_deployment,
    make_detection,
    make_outcome,
)
from seldon.tests.test_read_forecasts import flux_payload

NOW = at("2026-11-22 18:00:00")
FIRST, LAST = date(2026, 11, 9), date(2026, 11, 22)
MODULAR = "seldon-modular-model"


class ClassSearchTests(TestCase):
    """Rankings on 22 November from two live models."""

    def setUp(self) -> None:
        """The reference model, the modular one, and the clock."""
        self.reference = make_deployment("2.0.0")
        self.modular = make_deployment("1.0.0", name=MODULAR)
        clock = mock.patch("seldon.read.class_search.timezone.now", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def score(
        self,
        number: int,
        deployment: ModelDeployment | None = None,
        observed: datetime = at("2026-11-20 04:00:00"),
        sparse: bool = False,
        negative: bool = False,
        **probabilities: float,
    ) -> Product:
        """Store one class product for a new detection of an object.

        Args:
            number: The ``diaObjectId``.
            deployment: The model; the reference by default.
            observed: When the detection was observed.
            sparse: Whether the product has the sparse caveat.
            negative: Whether it has the negative-flux caveat.
            **probabilities: The class probabilities.

        Returns:
            The product.
        """
        obj, _ = RubinObject.objects.get_or_create(dia_object_id=number)
        source = number * 100 + obj.detections.count()
        detection = make_detection(obj, source, observed)
        make_delivery(detection, "fink", observed, observed)
        return make_outcome(
            detection,
            deployment or self.reference,
            CLASSES,
            "product",
            observed + timedelta(minutes=5),
            payload={"probabilities": probabilities},
            caveats=("sparse_light_curve",) * sparse
            + ("negative_flux_only",) * negative,
        ).product

    def search(self, name: str = "SNIIn", **kwargs: Any) -> dict[str, Any]:
        """Refresh the scores and search the last 14 nights.

        Args:
            name: The class.
            **kwargs: Replacements for the other arguments.

        Returns:
            The answer.
        """
        refresh_class_scores(NOW, timedelta(seconds=60))
        options = {"from_night": FIRST, "to_night": LAST, "limit": 10, **kwargs}
        return class_search(name, **options)

    def ranked(self, found: dict[str, Any], position: int = 0) -> list[int]:
        """Name the objects on one list.

        Args:
            found: The answer.
            position: The list.

        Returns:
            Their ``diaObjectId`` values, in order.
        """
        return [o["dia_object_id"] for o in found["lists"][position]["objects"]]

    def refusal(self, *args: Any, **kwargs: Any) -> ApiError:
        """Search and catch the refusal.

        Args:
            *args: Passed to ``search``.
            **kwargs: Passed to ``search``.

        Returns:
            The error.
        """
        with self.assertRaises(ApiError) as caught:
            self.search(*args, **kwargs)
        return caught.exception

    def test_one_labeled_list_per_model_with_forecasts(self) -> None:
        """Two models give two lists. Object 1, on both, is named and its
        forecast answer, with its flux summary, is given once."""
        self.score(1, SNIIn=0.6, SNIa=0.4)
        self.score(2, SNIIn=0.7, SNIa=0.3)
        self.score(1, self.modular, SNIIn=0.5, SNIa=0.5)
        detection = RubinObject.objects.get(dia_object_id=1).detections.first()
        make_outcome(
            detection,
            self.reference,
            FLUX,
            "product",
            NOW,
            payload=flux_payload(r=[1.0, 3.0, 2.0]),
        )

        found = self.search()

        self.assertEqual(
            [ranked["model"] for ranked in found["lists"]],
            [
                {"name": REFERENCE, "version": "2.0.0"},
                {"name": MODULAR, "version": "1.0.0"},
            ],
        )
        self.assertEqual((self.ranked(found, 0), self.ranked(found, 1)), ([2, 1], [1]))
        self.assertEqual(found["on_several_lists"], [{"dia_object_id": 1}])
        self.assertEqual([f["dia_object_id"] for f in found["forecasts"]], ["2", "1"])
        (flux,) = found["forecasts"][1]["flux_forecasts"]
        self.assertEqual(flux["bands"][0]["peak"]["flux"], 3.0)
        self.assertEqual(found["caveats"][0]["code"], "uncalibrated_ranking")
        self.assertEqual(found["scores_refreshed_at"], NOW.isoformat())

    def test_entry_shows_the_most_probable_class_too(self) -> None:
        """An object at 0.40 for SNIIn and 0.55 for SNIa shows both, with
        what they were computed from."""
        product = self.score(1, SNIIn=0.40, SNIa=0.55, SLSN=0.05)
        Product.objects.filter(pk=product.pk).update(light_curve={"points": [{}] * 9})

        (entry,) = self.search()["lists"][0]["objects"]

        self.assertEqual((entry["rank"], entry["probability"]), (1, 0.40))
        self.assertEqual(
            (entry["predicted_class"], entry["predicted_probability"]), ("SNIa", 0.55)
        )
        self.assertEqual(entry["calibration"], "uncalibrated")
        self.assertEqual(entry["n_points"], 9)
        self.assertEqual(entry["night"], "2026-11-19")
        self.assertEqual(
            entry["input"],
            {"source": "alert_stream", "detection_id": 100, "brokers": ["fink"]},
        )

    def test_object_is_ranked_by_its_latest_scores(self) -> None:
        """An object at 0.9 and later 0.2 ranks below one at 0.5."""
        self.score(1, observed=at("2026-11-18 04:00:00"), SNIIn=0.9, SNIa=0.1)
        self.score(1, observed=at("2026-11-20 04:00:00"), SNIIn=0.2, SNIa=0.8)
        self.score(2, SNIIn=0.5, SNIa=0.5)

        self.assertEqual(self.ranked(self.search()), [2, 1])

    def test_model_without_the_class_is_named(self) -> None:
        """Only the reference knows TDE; the modular model is named with
        its own classes, and gets no list."""
        self.score(1, TDE=0.6, SNIa=0.4)
        self.score(1, self.modular, SNIa=1.0)

        found = self.search("TDE")

        self.assertEqual(len(found["lists"]), 1)
        (other,) = found["not_offering"]
        self.assertEqual(other["model"]["name"], MODULAR)
        self.assertEqual(other["classes"], ["SNIa"])

    def test_unknown_class_is_refused_with_the_known_ones(self) -> None:
        """The refusal names the parameter and lists every live model's
        classes."""
        self.score(1, TDE=0.6, SNIa=0.4)
        self.score(1, self.modular, SNIIn=1.0)

        error = self.refusal("kilonova")

        body = error.body()
        self.assertEqual((body["code"], body["param"]), ("invalid_parameter", "class"))
        self.assertEqual(body["known_classes"], ["SNIIn", "SNIa", "TDE"])

    def test_letter_case_does_not_matter(self) -> None:
        """``sniin`` finds SNIIn, spelled as the model does."""
        self.score(1, SNIIn=0.6, SNIa=0.4)

        self.assertEqual(self.search("sniin")["lists"][0]["class"], "SNIIn")

    def test_fewer_objects_than_asked_for(self) -> None:
        """Three objects for a limit of 10 give three entries and the
        count."""
        for number in (1, 2, 3):
            self.score(number, SNIIn=0.1 * number, SNIa=1 - 0.1 * number)

        (ranked,) = self.search()["lists"]

        self.assertEqual((len(ranked["objects"]), ranked["considered"]), (3, 3))
        self.assertEqual(ranked["most_probable"], 0)

    def test_negative_flux_is_left_out_and_counted(self) -> None:
        """An object with only negative flux is not ranked unless asked for.
        One that is sparse too is counted once, as sparse, and as negative
        when sparse ones are asked for, so the counts always add up."""
        self.score(1, negative=True, SNIIn=0.9, SNIa=0.1)
        self.score(2, SNIIn=0.8, SNIa=0.2)
        self.score(3, negative=True, sparse=True, SNIIn=0.7, SNIa=0.3)

        names = (
            "objects_in_period",
            "sparse_left_out",
            "negative_flux_left_out",
            "considered",
            "most_probable",
        )
        for options, counts, listed in (
            ({}, [3, 1, 1, 1, 1], [2]),
            ({"include_sparse": True}, [3, 0, 2, 1, 1], [2]),
            ({"include_negative_flux": True}, [3, 1, 0, 2, 2], [1, 2]),
            (
                {"include_sparse": True, "include_negative_flux": True},
                [3, 0, 0, 3, 3],
                [1, 2, 3],
            ),
        ):
            with self.subTest(options=options):
                (ranked,) = self.search(**options)["lists"]
                self.assertEqual([ranked[n] for n in names], counts)
                self.assertEqual(
                    [o["dia_object_id"] for o in ranked["objects"]], listed
                )

    def test_sparse_scores_are_left_out_and_counted(self) -> None:
        """Of two dense and one sparse object, the sparse one is left out
        unless asked for; the most-probable count follows the same set."""
        self.score(1, sparse=True, SNIIn=0.9, SNIa=0.1)
        self.score(2, SNIIn=0.8, SNIa=0.2)
        self.score(3, SNIIn=0.3, SNIa=0.7)

        left_out = self.search()["lists"][0]
        included = self.search(include_sparse=True)["lists"][0]

        self.assertEqual([o["dia_object_id"] for o in left_out["objects"]], [2, 3])
        names = ("objects_in_period", "sparse_left_out", "considered", "most_probable")
        self.assertEqual([left_out[n] for n in names], [3, 1, 2, 1])
        self.assertEqual([o["dia_object_id"] for o in included["objects"]], [1, 2, 3])
        self.assertEqual([included[n] for n in names], [3, 0, 3, 2])
        self.assertEqual(
            included["objects"][0]["caveats"][0]["code"], "sparse_light_curve"
        )

    def test_recently_enabled_model_says_what_it_covers(self) -> None:
        """A head enabled two nights ago covers only from then; one enabled
        from the epoch has no such caveat."""
        self.score(1, SNIIn=0.6, SNIa=0.4)
        self.score(1, self.modular, SNIIn=0.6, SNIa=0.4)
        HeadRevision.objects.filter(deployment=self.modular).update(
            effective_at=at("2026-11-20 13:00:00")
        )

        old, new = self.search()["lists"]

        self.assertEqual(old["caveats"], [])
        self.assertEqual(old["covers_from_night"], night_of(EPOCH).isoformat())
        self.assertEqual(new["covers_from_night"], "2026-11-20")
        self.assertEqual(new["caveats"][0]["code"], "partial_coverage")

    def test_past_period_says_later_scores_are_missing(self) -> None:
        """An object scored inside a past period and again after it is not
        listed, and the answer says why; a current period says nothing."""
        self.score(1, observed=at("2026-11-12 04:00:00"), SNIIn=0.9, SNIa=0.1)
        self.score(1, observed=at("2026-11-20 04:00:00"), SNIIn=0.8, SNIa=0.2)
        self.score(2, observed=at("2026-11-12 04:00:00"), SNIIn=0.5, SNIa=0.5)

        past = self.search(to_night=date(2026, 11, 15))
        current = self.search()

        self.assertEqual(self.ranked(past), [2])
        self.assertIn("latest_scores_only", [c["code"] for c in past["caveats"]])
        self.assertNotIn("latest_scores_only", [c["code"] for c in current["caveats"]])

    def test_period_ends_are_nights(self) -> None:
        """A detection at 11:59 UTC on 10 November is of the night of the
        9th; one at 12:01 is of the 10th."""
        self.score(1, observed=at("2026-11-10 11:59:00"), SNIIn=0.6, SNIa=0.4)
        self.score(2, observed=at("2026-11-10 12:01:00"), SNIIn=0.5, SNIa=0.5)
        night = {"from_night": date(2026, 11, 10), "to_night": date(2026, 11, 10)}

        self.assertEqual(self.ranked(self.search(**night)), [2])

    def test_retired_model_is_absent_and_live_one_without_scores_named(self) -> None:
        """A retired release's scores never appear. A live model that
        declares class probabilities but has none yet is named."""
        self.score(1, SNIIn=0.6, SNIa=0.4)
        retired = make_deployment("0.9.0", retired=True)
        self.score(2, retired, SNIIn=0.9, SNIa=0.1)
        self.declare_classes(self.modular)

        found = self.search()

        self.assertEqual(self.ranked(found), [1])
        self.assertEqual(len(found["lists"]), 1)
        (waiting,) = found["without_scores"]
        self.assertEqual(waiting["model"]["name"], MODULAR)

    def test_named_model_gives_only_its_list(self) -> None:
        """Naming a model leaves the others out; naming one that is not
        live is refused with those that are."""
        self.score(1, SNIIn=0.6, SNIa=0.4)
        self.score(1, self.modular, SNIIn=0.6, SNIa=0.4)

        (only,) = self.search(package_name=MODULAR)["lists"]
        body = self.refusal(package_name="nonesuch").body()

        self.assertEqual(only["model"]["name"], MODULAR)
        self.assertEqual(body["param"], "package_name")
        self.assertEqual(len(body["live_models"]), 2)

    def test_unfinished_build_is_unavailable(self) -> None:
        """Until every product has been read once, no ranking is given."""
        self.score(1, SNIIn=0.6, SNIa=0.4)
        with self.assertRaises(ApiError) as caught:
            class_search("SNIIn", FIRST, LAST, 10)

        body = caught.exception.body()
        self.assertEqual(body["code"], "service_unavailable")
        self.assertIs(body["retryable"], True)
        self.assertEqual(body["retry_after_seconds"], 300)

    def test_partly_built_scores_are_unavailable(self) -> None:
        """A first build stopped by its time cap gives no ranking either."""
        self.score(1, SNIIn=0.6, SNIa=0.4)
        self.score(2, SNIIn=0.7, SNIa=0.3)
        with mock.patch.object(class_store, "BATCH_PRODUCTS", 1):
            refresh_class_scores(NOW, timedelta(0))
        with self.assertRaises(ApiError) as caught:
            class_search("SNIIn", FIRST, LAST, 10)

        self.assertEqual(caught.exception.code, "service_unavailable")

    def declare_classes(self, deployment: ModelDeployment) -> None:
        """Make a deployment declare a class head.

        Args:
            deployment: The deployment.
        """
        ModelDeployment.objects.filter(pk=deployment.pk).update(
            declaration={
                "heads": [{"name": CLASSES, "output_kind": "class_probabilities"}]
            }
        )

    def test_class_is_not_refused_when_no_model_has_scores(self) -> None:
        """With only unscored models, all live ones or the one named, the
        answer is empty, names them and says the class is unchecked."""
        self.declare_classes(self.modular)

        everyone = self.search()
        self.score(1, SNIIn=0.6, SNIa=0.4)
        named = self.search(package_name=MODULAR)

        for found in (everyone, named):
            self.assertEqual((found["lists"], found["forecasts"]), ([], []))
            (waiting,) = found["without_scores"]
            self.assertEqual(waiting["model"]["name"], MODULAR)
            self.assertEqual(found["caveats"][0]["code"], "no_scores_yet")

    def test_refusal_names_the_models_without_scores(self) -> None:
        """A class the scored model lacks is refused, and the message says
        whose classes are not known yet."""
        self.score(1, SNIIn=0.6, SNIa=0.4)
        self.declare_classes(self.modular)

        self.assertIn(f"without scores: {MODULAR} 1.0.0", str(self.refusal("TDE")))

    def test_ties_keep_one_order_across_pages(self) -> None:
        """Equal scores go by later observation, then by identifier, so
        pages of two neither repeat nor skip an object."""
        self.score(5, SNIIn=0.5, SNIa=0.5)
        self.score(3, SNIIn=0.5, SNIa=0.5)
        self.score(4, observed=at("2026-11-21 04:00:00"), SNIIn=0.5, SNIa=0.5)

        first = self.search(limit=2)
        second = self.search(limit=2, offset=2)

        self.assertEqual((self.ranked(first), self.ranked(second)), ([4, 3], [5]))
        self.assertEqual(second["lists"][0]["objects"][0]["rank"], 3)
