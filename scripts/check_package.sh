#!/usr/bin/env bash
# Run with Python 3.14 and a clean dist/ from python -m build.
set -euo pipefail
wheelhouse=$(mktemp -d)
trap 'rm -rf "$wheelhouse"' EXIT
python -m pip download --only-binary=:all: --dest "$wheelhouse" \
  'hatchling>=1.27' 'pytest>=8' dist/*.whl

# Each installation starts offline, with no checkout on its import path.
for archive in dist/*.whl dist/*.tar.gz; do
  docker run --rm --network none \
    --mount "type=bind,src=$wheelhouse,dst=/wheels,readonly" \
    --mount "type=bind,src=$PWD/dist,dst=/dist,readonly" \
    --mount "type=bind,src=$PWD/tests,dst=/tests,readonly" \
    -e PIP_NO_INDEX=1 -e PIP_FIND_LINKS=/wheels -e PYTHONDONTWRITEBYTECODE=1 \
    python:3.14-slim sh -ec '
      python -m pip install --quiet "$1" pytest
      cd /tmp
      python -I -c "
import yoomly
from pathlib import Path
import sysconfig
assert Path(yoomly.__file__).is_relative_to(sysconfig.get_path(\"purelib\"))
with yoomly.Yoomly() as engine:
    assert engine.transliterate(\"keef\") == \"كيف\"
    assert engine.suggest(\"nroo7\").words[0] == \"نروح\"
"
      test "$(yoomly transliterate keef)" = كيف
      python -I -m pytest -p no:cacheprovider -q /tests/test_reference.py /tests/test_public.py
    ' offline "/$archive"
done
