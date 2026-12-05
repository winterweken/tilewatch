# /// script
# requires-python = ">=3.12"
# dependencies = ["pyogrio>=0.13", "pyproj>=3.7", "shapely>=2.2", "numpy>=2"]
# ///
"""One-off: cut Toronto's dissemination areas out of Statistics Canada's 2021 cartographic boundary file.

The 2021 boundaries never change, and StatCan's server refuses scripted downloads, so the file is downloaded once by
hand from
  https://www12.statcan.gc.ca/census-recensement/2021/geo/sip-pis/boundary-limites/files-fichiers/lda_000b21a_e.zip
and this script writes the small GeoJSON the pipeline reads (src/tilewatch/data/toronto_das_2021.geojson).

    uv run scripts/extract_toronto_das.py ~/Downloads/lda_000b21a_e.zip

Census division 3520 is the City of Toronto, so its DAs are those whose DAUID starts with 3520.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pyogrio.raw
import pyproj
import shapely

OUT = Path(__file__).resolve().parent.parent / "src/tilewatch/data/toronto_das_2021.geojson"
SIMPLIFY_M = 2.0  # in EPSG:3347 metres; well under a pixel at the zooms the layer is drawn


def main(zip_path: str) -> None:
    meta, _, geoms, (dauids,) = pyogrio.raw.read(f"/vsizip/{zip_path}/lda_000b21a_e.shp", columns=["DAUID"],
                                                 where="DAUID LIKE '3520%'")
    crs = pyproj.CRS.from_user_input(meta["crs"])
    to_lonlat = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    shapes = shapely.simplify(shapely.from_wkb(geoms), SIMPLIFY_M, preserve_topology=True)
    shapes = shapely.transform(shapes, lambda c: np.round(np.column_stack(to_lonlat.transform(c[:, 0], c[:, 1])), 6))
    order = np.argsort(dauids)
    features = [{"type": "Feature", "properties": {"dauid": str(dauids[i])},
                 "geometry": json.loads(shapely.to_geojson(shapes[i]))} for i in order]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")) + "\n")
    print(f"{len(features)} DAs → {OUT} ({OUT.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main(sys.argv[1])
