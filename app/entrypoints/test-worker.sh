#!/bin/bash

# Runs a forecaster image's model-package tests: the forecast worker tests and
# the image checks, then the package's own tests against its installed wheel,
# then the conformance kit on the package named by SELDON_WORKER_PACKAGE. Needs
# the database. run/seldonctl and .github/workflows/tests.yml both call this.

set -eo pipefail

cd "$(dirname "$0")/.."

python manage.py test seldon.tests --pattern "test_forecast_worker*.py" -v 2
python manage.py test seldon.tests.test_packaging -v 2
(cd /opt/seldon/model && python -m pytest /opt/seldon/model/tests -v)
python -m seldon_model_contract.conformance "${SELDON_WORKER_PACKAGE}"
