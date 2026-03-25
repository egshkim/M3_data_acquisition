#!/usr/bin/env python3
"""
m3_simple.py — Search & download Chandrayaan-1 M3 data from PDS ODE REST API.

A minimal script showing how to:
  1. Query the PDS ODE REST API for M3 products by geographic region
  2. Display the results (with observation mode and approximate resolution)
  3. Download selected files

Usage:
    python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25
    python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 --download
    python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 --save-json out.json

Product types:
    RAWIMG  — Raw image (Level 0)
    CALIMG  — Calibrated radiance (Level 1B), includes OBS/LOC geometry files
    REFIMG  — Reflectance (Level 2, default)

M3 observation modes and resolution (IFOV × orbit altitude):
    M3G... — Global mode (2×2 binning, 85 bands):
               ~140 m/pixel (100 km orbit, before ~orbit 3400)
               ~280 m/pixel (200 km orbit, after ~orbit 3400)
    M3T... — Target mode (no binning, 260 bands):
                ~70 m/pixel (100 km orbit)
               ~140 m/pixel (200 km orbit)

Next steps — filtering by illumination or resolution:
    This script searches and downloads M3 products.  To filter by illumination
    conditions (incidence angle, emission angle, etc.), download the PDS label
    (.LBL) or the OBS geometry file from CALIMG products.  The OBS file
    contains per-pixel solar incidence angle (Band 2), emission angle (Band 4),
    and phase angle (Band 5).  See m3_search.py for an automated implementation.

API docs: https://ode.rsl.wustl.edu/moon/
"""

import argparse
import json
import requests
from pathlib import Path

# ── ODE REST API configuration ──────────────────────────────────────
ODE_URL = "https://oderest.rsl.wustl.edu/live2"
IHID = "CH1-ORB"   # Chandrayaan-1 Orbiter
IID = "M3"          # Moon Mineralogy Mapper
PRODUCT_TYPES = ["RAWIMG", "CALIMG", "CALIV2", "CALIV3", "REFIMG"]

# M3 orbit altitude changed mid-mission (~orbit 3400): 100 km → 200 km.
# This halves the spatial resolution for both Global and Target modes.
# Nominal orbit altitude is 100 ± 20 km (pre-3400) / 200 ± 20 km (post-3400),
# so actual resolution varies ±20% due to mascon gravity anomalies.
ORBIT_ALTITUDE_CHANGE = 3400


def search(minlat, maxlat, westlon, eastlon, product_type="REFIMG", limit=100):
    """Search M3 products within a lat/lon bounding box.

    Returns a list of product dicts with id, coordinates, mode, resolution,
    label_url, and file list.
    """
    params = {
        "query": "product", "results": "fmpc", "output": "JSON",
        "target": "Moon", "ihid": IHID, "iid": IID, "pt": product_type,
        "minlat": minlat, "maxlat": maxlat,
        "westlon": westlon % 360, "eastlon": eastlon % 360,  # ODE needs 0-360
        "limit": limit,
    }

    print(f"Searching M3 {product_type}...")
    print(f"  Lat: [{minlat:.2f}, {maxlat:.2f}]  "
          f"Lon: [{westlon % 360:.2f}, {eastlon % 360:.2f}]")

    try:
        resp = requests.get(ODE_URL, params=params, timeout=60)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"  Connection failed: {e}")
        return []

    data = resp.json()

    # ODE returns HTTP 200 even on errors — check JSON body
    ode = data.get("ODEResults", {})
    if "Error" in ode:
        print(f"  API error: {ode['Error']}")
        return []

    count = int(ode.get("Count", 0))
    print(f"  Found {count} product(s).")
    if count == 0:
        return []

    # ODE returns a dict (not list) when there's exactly one product
    raw = ode.get("Products", {}).get("Product", [])
    if isinstance(raw, dict):
        raw = [raw]

    products = []
    for p in raw:
        pid = p.get("pdsid", "").strip()
        if not pid:
            continue

        # Determine observation mode and approximate resolution from product ID:
        #   M3G... = Global (2×2 binning): ~140 m/px @100km, ~280 m/px @200km
        #   M3T... = Target (no binning):   ~70 m/px @100km, ~140 m/px @200km
        mode, resolution, resolution_m = _parse_mode(
            pid, p.get("Start_orbit_number", ""))

        # Parse file list (ODE returns dict instead of list for single files)
        files_raw = p.get("Product_files", {}).get("Product_file", [])
        if isinstance(files_raw, dict):
            files_raw = [files_raw]
        files = [
            {"name": f.get("FileName", ""), "url": f.get("URL", ""),
             # ODE may return "" or None for KBytes — the `or 0` handles both
             "kb": float(f.get("KBytes", 0) or 0), "type": f.get("Type", "")}
            for f in files_raw if isinstance(f, dict)
        ]

        products.append({
            "id": pid,
            "lat": float(p.get("Center_latitude", 0) or 0),
            "lon": float(p.get("Center_longitude", 0) or 0),
            "time": p.get("Observation_time", ""),
            "orbit": p.get("Start_orbit_number", ""),
            "mode": mode,
            "resolution": resolution,
            "resolution_m": resolution_m,
            "label_url": p.get("LabelURL", ""),
            "files": files,
        })

    return products


def _parse_mode(product_id, orbit_str):
    """Determine M3 observation mode and approximate spatial resolution.

    M3 IFOV is ~0.7 mrad (Target, no binning) or ~1.4 mrad (Global, 2×2 binning).
    Resolution = IFOV × altitude:
        Target  @ 100 km → ~70 m/px    Target  @ 200 km → ~140 m/px
        Global  @ 100 km → ~140 m/px   Global  @ 200 km → ~280 m/px

    Returns (mode_string, resolution_string, resolution_meters).
    resolution_meters is the nominal value in meters (int), or 0 if unknown.
    """
    orbit = int(orbit_str) if orbit_str and orbit_str.isdigit() else 0
    high_orbit = orbit > 0 and orbit >= ORBIT_ALTITUDE_CHANGE

    if product_id.startswith("M3T"):
        if high_orbit:
            return "Target", "~140 m/px", 140
        return "Target", "~70 m/px", 70
    elif product_id.startswith("M3G"):
        if high_orbit:
            return "Global", "~280 m/px", 280
        return "Global", "~140 m/px", 140
    else:
        return "Unknown", "?", 0


def display(products):
    """Print search results in a readable format."""
    if not products:
        print("\nNo products found.")
        return

    print(f"\n{'='*60}")
    print(f"  {len(products)} M3 product(s)")
    print(f"{'='*60}")

    for i, p in enumerate(products, 1):
        total_mb = sum(f["kb"] for f in p["files"]) / 1024
        print(f"\n  [{i}] {p['id']}")
        print(f"      Center : ({p['lat']:.3f}N, {p['lon']:.3f}E)")
        print(f"      Time   : {p['time']}")
        print(f"      Orbit  : {p['orbit']}")
        print(f"      Mode   : {p['mode']} ({p['resolution']})")
        print(f"      Label  : {p['label_url']}")
        print(f"      Files  : {len(p['files'])} ({total_mb:.1f} MB)")


def download(products, output_dir="./m3_data", max_products=1, file_filter=None):
    """Download product files to a local directory.

    Uses streaming to handle large files (M3 images can be 2+ GB).
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    to_download = products[:max_products] if max_products > 0 else products

    for i, p in enumerate(to_download, 1):
        pdir = out / p["id"]
        pdir.mkdir(parents=True, exist_ok=True)
        print(f"\n[{i}/{len(to_download)}] {p['id']}")

        for f in p["files"]:
            if not f["url"]:
                continue
            if file_filter and file_filter.upper() not in f["name"].upper():
                continue

            path = pdir / f["name"]
            if path.exists():
                print(f"  SKIP {f['name']}")
                continue

            print(f"  GET  {f['name']} ({f['kb']/1024:.1f} MB)...", end=" ", flush=True)
            try:
                r = requests.get(f["url"], timeout=300, stream=True)
                r.raise_for_status()
                with open(path, "wb") as fout:
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        fout.write(chunk)
                print("OK")
            except requests.RequestException as e:
                print(f"FAIL ({e})")

    print(f"\nFiles saved to {out}/")


def main():
    ap = argparse.ArgumentParser(
        description="Search & download Chandrayaan-1 M3 data from PDS ODE.",
        epilog="Examples:\n"
               "  python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25\n"
               "  python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 "
               "--download --file-filter .LBL\n\n"
               "M3 resolution (IFOV x altitude):\n"
               "  Target @100km ~70m | Target @200km ~140m\n"
               "  Global @100km ~140m | Global @200km ~280m\n"
               "  Orbit altitude changed ~orbit 3400 (100km -> 200km)\n\n"
               "Tip: --max-resolution 140 filters by spatial resolution (meters).\n"
               "Tip: --sort-by time sorts newest first (affects --max-download selection).\n"
               "Tip: download .LBL files to see detailed metadata (illumination, geometry).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--minlat", type=float, required=True, help="Southern latitude (-90 to 90)")
    ap.add_argument("--maxlat", type=float, required=True, help="Northern latitude")
    ap.add_argument("--westlon", type=float, required=True, help="Western longitude (auto-normalized to 0-360)")
    ap.add_argument("--eastlon", type=float, required=True, help="Eastern longitude")
    ap.add_argument("--product-type", default="REFIMG", choices=PRODUCT_TYPES,
                    help="Product type (default: REFIMG)")
    ap.add_argument("--limit", type=int, default=100,
                    help="Max products to return (default: 100). "
                         "ODE silently truncates beyond this.")
    ap.add_argument("--sort-by", default=None, choices=["time", "orbit", "size"],
                    help="Sort results before display/download: "
                         "time = newest first, orbit = highest orbit first, "
                         "size = smallest total file size first.")
    ap.add_argument("--download", action="store_true", help="Download files after search")
    ap.add_argument("--max-download", type=int, default=1, help="Max products to download (0=all)")
    ap.add_argument("--file-filter", type=str, default=None,
                    help="Only download files containing this string (e.g. .LBL, .JPG, .IMG)")
    ap.add_argument("--output-dir", default="./m3_data", help="Download directory")
    ap.add_argument("--max-resolution", type=int, default=None, metavar="METERS",
                    help="Keep only products with resolution ≤ this value (meters). "
                         "E.g. 70 = Target@100km only, "
                         "140 = Target@100km + Global@100km + Target@200km, "
                         "280 = all.")
    ap.add_argument("--save-json", type=str, default=None, help="Save results to JSON file")
    args = ap.parse_args()

    products = search(args.minlat, args.maxlat, args.westlon, args.eastlon,
                      args.product_type, args.limit)

    if args.max_resolution is not None and products:
        before = len(products)
        products = [p for p in products if 0 < p["resolution_m"] <= args.max_resolution]
        excluded = before - len(products)
        if excluded:
            print(f"  Resolution filter (≤{args.max_resolution} m): "
                  f"kept {len(products)}, excluded {excluded}")

    if args.sort_by and products:
        if args.sort_by == "time":
            products.sort(key=lambda p: p["time"], reverse=True)
        elif args.sort_by == "orbit":
            products.sort(key=lambda p: int(p["orbit"]) if p["orbit"].isdigit() else 0,
                          reverse=True)
        elif args.sort_by == "size":
            products.sort(key=lambda p: sum(f["kb"] for f in p["files"]))
        print(f"  Sorted by {args.sort_by}.")

    display(products)

    if args.save_json and products:
        with open(args.save_json, "w", encoding="utf-8") as f:
            json.dump(products, f, indent=2, ensure_ascii=False)
        print(f"\nSaved to {args.save_json}")

    if args.download and products:
        download(products, args.output_dir, args.max_download, args.file_filter)


if __name__ == "__main__":
    main()
