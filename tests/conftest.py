"""Shared fixtures. Everything runs against the mock backend - no model needed."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FIXTURES = ROOT / "tests" / "fixtures"
SAMPLE_PDF = Path("C:/Users/345/Desktop/Postanovlenie-Pravitelstva-RF-ot-8-fevralya-2018-g.pdf")


@pytest.fixture(scope="session", autouse=True)
def isolated_appdata():
    """Keep the developer's real settings and glossary out of the test run."""
    directory = tempfile.mkdtemp(prefix="localtr_tests_")
    old_appdata, old_xdg = os.environ.get("APPDATA"), os.environ.get("XDG_CONFIG_HOME")
    os.environ["APPDATA"] = directory
    os.environ["XDG_CONFIG_HOME"] = directory
    yield Path(directory)
    if old_appdata is not None:
        os.environ["APPDATA"] = old_appdata
    if old_xdg is not None:
        os.environ["XDG_CONFIG_HOME"] = old_xdg


@pytest.fixture
def config(tmp_path):
    from localtr.config import Config

    cfg = Config(path=tmp_path / "settings.json")
    cfg.set("model.backend", "mock")
    return cfg


@pytest.fixture
def glossary(tmp_path):
    from localtr.engine.glossary import Glossary

    return Glossary(tmp_path / "glossary.sqlite3")


@pytest.fixture
def translator(config, glossary):
    from localtr.engine.backends.mock import MockBackend
    from localtr.engine.pipeline import Translator

    backend = MockBackend()
    backend.load()
    return Translator(backend, config, glossary)


@pytest.fixture(scope="session")
def rich_docx(tmp_path_factory):
    """The feature-complete Word fixture, rebuilt for every session."""
    from tests.make_fixture_docx import build

    target = tmp_path_factory.mktemp("fixtures") / "rich_sample.docx"
    return build(target)


@pytest.fixture(scope="session")
def sample_pdf():
    if not SAMPLE_PDF.exists():
        pytest.skip(f"sample decree not available at {SAMPLE_PDF}")
    return SAMPLE_PDF
