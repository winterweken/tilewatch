import json
from pathlib import Path

import httpx
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def index_geojson():
    return json.loads((FIXTURES / "tile_index_page1.geojson").read_text())


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))
