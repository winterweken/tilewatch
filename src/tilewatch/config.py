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
