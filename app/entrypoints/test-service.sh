#!/bin/bash

# Runs the service suite in the service image, with a coverage report. The image
# has no model package; tests that need one skip. Needs the database.
# run/seldonctl and .github/workflows/tests.yml both call this.

set -eo pipefail

cd "$(dirname "$0")/.."

coverage run manage.py test seldon.tests -v 2
coverage report -i --omit=seldon/tests/*,seldon_project/*,manage.py
