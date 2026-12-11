from __future__ import annotations

import pytest

from tests.support import FakePhoton


@pytest.fixture
def photon() -> FakePhoton:
    return FakePhoton()
