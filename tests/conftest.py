from pathlib import Path

import pytest

from markcad.drawing.markup import build_markup, load_views_profile
from markcad.jsonio import read_json

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "CAD重建与设计语言" / "01_FH8277-01重建案例"
EVIDENCE = CASE / "输出" / "FH 8277-01.evidence.json"
VIEWS = ROOT / "designs" / "fh-8277-01.views.json"
DESIGN = ROOT / "designs" / "fh-8277-01.nominal.json"
DETAILED = ROOT / "designs" / "fh-8277-01.detailed.json"
MANIFEST = CASE / "档案清单.json"


@pytest.fixture(scope="session")
def root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def evidence() -> dict:
    return read_json(EVIDENCE)


@pytest.fixture(scope="session")
def views_profile() -> dict:
    return load_views_profile(VIEWS)


@pytest.fixture(scope="session")
def markup(evidence, views_profile) -> dict:
    return build_markup(evidence, views_profile)


@pytest.fixture(scope="session")
def design() -> dict:
    return read_json(DESIGN)


@pytest.fixture(scope="session")
def detailed() -> dict:
    return read_json(DETAILED)


@pytest.fixture
def sleeve_evidence() -> dict:
    return read_json(ROOT / "tests" / "fixtures" / "fh-7128-06.evidence.json")


@pytest.fixture
def sleeve_views() -> dict:
    return load_views_profile(ROOT / "designs" / "fh-7128-06.views.json")


@pytest.fixture
def sleeve_design() -> dict:
    return read_json(ROOT / "designs" / "fh-7128-06.design.json")
