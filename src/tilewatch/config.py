"""Fixed addresses and settings. Values come from the design (docs/superpowers/specs)."""
from dataclasses import dataclass
from pathlib import Path

USER_AGENT = "tilewatch/1.0"
INDEX_URL = (
    "https://services6.arcgis.com/MTZInRnED7jgMJ39/arcgis/rest/services/"
    "3D_Massing_Context_Tile/FeatureServer/0"
)
FILE_BASE = "https://opendata.toronto.ca/city.planning/3d-massing"

HEAD_WORKERS = 4
HEAD_ATTEMPTS = 3
HEAD_BACKOFF_S = (1.0, 2.0, 4.0)
# Wall-clock budget for one night's release downloads; what is left waits for the next run. The systemd unit gives the
# whole run (observe, releases, export, site build) an hour.
DOWNLOAD_BUDGET_S = 20 * 60
TIMEOUT_S = 20.0
STALE_AFTER_HOURS = 48


@dataclass(frozen=True)
class Paths:
    home: Path

    @property
    def db(self) -> Path:
        return self.home / "tilewatch.db"

    @property
    def raw(self) -> Path:
        return self.home / "raw"

    @property
    def lock(self) -> Path:
        return self.home / "tilewatch.lock"

APPLICATIONS_URL = "https://gis.toronto.ca/arcgis/rest/services/cot_geospatial11/FeatureServer/60"
APPLICATIONS_PAGE = 2000
MIN_APPLICATIONS = 5000

LOTS_PACKAGE = "property-boundaries"
LOTS_RESOURCE_NAME = "Property Boundaries - 4326.gpkg"
LOTS_REFRESH_DAYS = 30
LOTS_KEEP = 2
# The lot file is checked nightly but replaced monthly; it reads as stale only after this long.
STALE_AFTER_HOURS_BY_SOURCE = {"lots": 45 * 24}

# Building permits: the City's two CKAN datastore tables, filtered on the server by work type.
PERMITS_ACTIVE_RESOURCE = "6d0229af-bc54-46de-9c2b-26759b01dd05"
PERMITS_CLEARED_RESOURCE = "a96c0ba4-3026-402b-b09d-5b1268b8f810"
# Every spelling the City uses: "Addition(s) " carries a trailing space in some rows.
PERMIT_WORK_FILTER = ["New Building", "Addition(s)", "Addition(s) ", "Addition"]
PERMITS_PAGE = 32000
MIN_ACTIVE_PERMIT_ROWS = 5000
MIN_CLEARED_PERMIT_ROWS = 10000

# The City's address points (One Address Repository), to place permits; refreshed like the lot file.
ADDRESS_PACKAGE = "address-points-municipal-toronto-one-address-repository"
ADDRESS_RESOURCE_NAME = "Address Points - 4326.gpkg"
ADDRESS_REFRESH_DAYS = 30
ADDRESS_KEEP = 2
