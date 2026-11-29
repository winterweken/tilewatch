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


from datetime import UTC, datetime

from tilewatch.sources.tile_files import FileObs
from tilewatch.sources.tile_index import TileRecord

BASE = "https://opendata.toronto.ca/city.planning/3d-massing"
SQUARE = {"type": "Polygon", "coordinates": [[[-79.4, 43.6], [-79.3, 43.6], [-79.3, 43.7], [-79.4, 43.6]]]}


def tile(name, year=2025):
    return TileRecord(name, SQUARE, f"{BASE}/{year}/SketchUp/{name}.skp", f"{BASE}/{year}/AutoCAD/{name}.dwg")


def obs(url, when=datetime(2021, 11, 19, 19, 51, 56, tzinfo=UTC), size=100, etag='"a"',
        present=True, error=None, status=None):
    if not present:
        return FileObs(url, status or 302, False, None, None, None, error)
    return FileObs(url, 200, True, when, size, etag, None)
