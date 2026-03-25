#!/usr/bin/env python3
"""
m3_search.py — Chandrayaan-1 Moon Mineralogy Mapper (M3) Data Search & Download
================================================================================

A lightweight script to search and download Chandrayaan-1 M3 products
from NASA's PDS ODE (Orbital Data Explorer) REST API.

Optionally filters products by solar incidence angle using ROI-specific
pixels.  For each candidate product, uses the LOC (geolocation) file to
identify which pixels actually fall within the user's bounding box, then
reads the OBS geometry file's Band 2 (incidence angle) for those pixels
only — avoiding the scientifically meaningless strip-wide mean.

Usage examples:
    # Search M3 reflectance products around Apollo 11 landing site
    python m3_search.py --minlat 0.0 --maxlat 2.0 --westlon 22.0 --eastlon 25.0

    # Search with incidence angle filtering (e.g., 20°–60°)
    python m3_search.py --minlat 0.0 --maxlat 2.0 --westlon 22.0 --eastlon 25.0 \
                        --min-incidence 20 --max-incidence 60

    # Download first 2 products to a local directory
    python m3_search.py --minlat 0.0 --maxlat 2.0 --westlon 22.0 --eastlon 25.0 \
                        --download --max-download 2 --output-dir ./m3_data

API Reference:
    - ODE Web Interface : https://ode.rsl.wustl.edu/moon/
    - ODE REST API      : https://oderest.rsl.wustl.edu/live2
    - M3 PDS Archive    : https://pds-imaging.jpl.nasa.gov/volumes/m3.html

Author : Eugene (adapted from LUMOS pipeline M0 module)
Date   : 2026-03-12
"""

import argparse
import json
import os
import re
import struct
import sys
import time
from pathlib import Path
from typing import Optional

import requests

# numpy is optional — only needed for incidence angle filtering.
# If not installed, filtering will fall back to stdlib struct module.
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

# =============================================================================
# Constants — ODE REST API configuration
# =============================================================================

# ODE REST API endpoint (serves all planetary bodies, not just Moon)
ODE_API_URL = "https://oderest.rsl.wustl.edu/live2"

# Chandrayaan-1 M3 instrument identifiers for the ODE API
# These are the exact IDs recognized by the ODE system.
#   ihid = Instrument Host ID   → "CH1-ORB" (Chandrayaan-1 Orbiter)
#   iid  = Instrument ID        → "M3"      (Moon Mineralogy Mapper)
M3_IHID = "CH1-ORB"
M3_IID = "M3"

# Available M3 product types in the PDS archive.
# Choose based on what level of processing you need:
#   RAWIMG  — Raw detector images (Level 0, DN values)
#   CALIMG  — Calibrated radiance (Level 1B, W/m²/sr/µm)
#   CALIV2  — Calibrated radiance version 2 (reprocessed)
#   CALIV3  — Calibrated radiance version 3 (latest reprocessing)
#   REFIMG  — Reflectance (Level 2, thermal & photometry corrected)
M3_PRODUCT_TYPES = ["RAWIMG", "CALIMG", "CALIV2", "CALIV3", "REFIMG"]
DEFAULT_PRODUCT_TYPE = "REFIMG"

# Product types whose file lists include OBS (observation geometry) files.
# REFIMG (Level 2) does NOT include OBS — it has SUP files instead.
PRODUCT_TYPES_WITH_OBS = {"CALIMG", "CALIV2", "CALIV3"}

# HTTP settings
DEFAULT_TIMEOUT_S = 60
USER_AGENT = "M3-Search-Script/1.0 (PDS ODE REST Client)"

# Maximum number of products to request from ODE in a single query.
# The ODE default limit is ~100, which silently truncates results.
# Always set this explicitly to avoid missing products.
DEFAULT_QUERY_LIMIT = 500

# =============================================================================
# OBS geometry file constants
# =============================================================================
#
# M3 OBS files contain per-pixel observation geometry in ENVI BSQ format.
# 10 bands, each pixel is float32 (4 bytes):
#
#   Band 1: To-Sun Azimuth (deg)
#   Band 2: To-Sun Zenith (deg)  ← SOLAR INCIDENCE ANGLE
#   Band 3: To-M3 Azimuth (deg)
#   Band 4: To-M3 Zenith (deg)   ← EMISSION ANGLE
#   Band 5: Phase Angle (deg)
#   Band 6: To-Sun Path Length (AU, offset)
#   Band 7: To-M3 Path Length (m) — spacecraft altitude
#   Band 8: Facet Slope (deg)
#   Band 9: Facet Aspect (deg)
#   Band 10: Facet Cos(i) (unitless)
#
# The HDR companion file (ENVI header) tells us the image dimensions.

OBS_BAND_INDEX_INCIDENCE = 1   # 0-based index for Band 2 (solar incidence)
OBS_BYTES_PER_PIXEL = 4        # float32 = 4 bytes


# =============================================================================
# LOC geolocation file constants
# =============================================================================
#
# M3 LOC files contain per-pixel geolocation in ENVI BSQ format.
# 3 bands, each pixel is float32 (4 bytes):
#
#   Band 1: Longitude (degrees, 0–360 positive east)
#   Band 2: Latitude  (degrees, -90 to +90)
#   Band 3: Radius    (meters from Moon center)
#
# LOC files are co-registered with OBS files (same dimensions).
# They allow us to determine which pixels fall within a given
# geographic bounding box, enabling ROI-specific incidence filtering.

LOC_BAND_INDEX_LONGITUDE = 0   # 0-based index for Band 1
LOC_BAND_INDEX_LATITUDE = 1    # 0-based index for Band 2
LOC_BYTES_PER_PIXEL = 4        # float32 = 4 bytes


# =============================================================================
# Core functions — Search
# =============================================================================

def search_m3_products(
    minlat: float,
    maxlat: float,
    westlon: float,
    eastlon: float,
    product_type: str = DEFAULT_PRODUCT_TYPE,
    limit: int = DEFAULT_QUERY_LIMIT,
) -> list[dict]:
    """
    Search for Chandrayaan-1 M3 products within a geographic bounding box.

    Queries the PDS ODE REST API and returns a list of product metadata
    dictionaries. Each dictionary contains product ID, coordinates,
    observation time, file URLs, and file sizes.

    Args:
        minlat:       Southern boundary latitude in degrees (-90 to 90).
        maxlat:       Northern boundary latitude in degrees (-90 to 90).
        westlon:      Western boundary longitude in degrees.
                      Will be normalized to 0–360 (positive east).
        eastlon:      Eastern boundary longitude in degrees.
                      Will be normalized to 0–360 (positive east).
        product_type: M3 product type code. One of:
                      RAWIMG, CALIMG, CALIV2, CALIV3, REFIMG.
        limit:        Maximum number of products to return.

    Returns:
        List of product dictionaries with keys:
            product_id, center_lat, center_lon, min_lat, max_lat,
            west_lon, east_lon, observation_time, utc_start, utc_stop,
            label_url, product_url, files
    """
    # --- Validate product type ---
    if product_type not in M3_PRODUCT_TYPES:
        print(f"[WARNING] Unknown product type '{product_type}'. "
              f"Valid types: {M3_PRODUCT_TYPES}")

    # --- Normalize longitudes to 0–360 range ---
    # The ODE API requires positive east longitude in 0–360 range.
    # Python's modulo operator handles negative values correctly:
    #   -10° % 360 = 350°,  23° % 360 = 23°,  370° % 360 = 10°
    westlon_norm = westlon % 360
    eastlon_norm = eastlon % 360

    # --- Build ODE REST API query parameters ---
    params = {
        "query": "product",     # We want product-level search
        "results": "fmpc",      # f=files, m=metadata, p=footprints, c=count
        "output": "JSON",       # Response format (also supports XML)
        "target": "Moon",       # Target body
        "ihid": M3_IHID,        # Instrument Host: Chandrayaan-1
        "iid": M3_IID,          # Instrument: M3 (Moon Mineralogy Mapper)
        "pt": product_type,     # Product type (e.g., REFIMG)
        "minlat": minlat,       # Bounding box — southern boundary
        "maxlat": maxlat,       # Bounding box — northern boundary
        "westlon": westlon_norm,  # Bounding box — western boundary (0-360)
        "eastlon": eastlon_norm,  # Bounding box — eastern boundary (0-360)
        "limit": limit,         # Override default ~100 limit
    }

    print(f"[INFO] Querying ODE REST API for M3 {product_type} products...")
    print(f"       Latitude:  [{minlat:.2f}, {maxlat:.2f}]")
    print(f"       Longitude: [{westlon_norm:.2f}, {eastlon_norm:.2f}] (0-360)")
    print(f"       Endpoint:  {ODE_API_URL}")

    # --- Send HTTP GET request ---
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    try:
        response = session.get(ODE_API_URL, params=params, timeout=DEFAULT_TIMEOUT_S)
        response.raise_for_status()
    except requests.RequestException as e:
        print(f"[ERROR] API request failed: {e}")
        return []

    data = response.json()

    # --- Check for ODE-level errors ---
    # IMPORTANT: The ODE API returns HTTP 200 even when there's an error.
    # Errors are reported inside the JSON response body, not via HTTP status.
    ode_root = data.get("ODEResults", {})
    if "Error" in ode_root or ode_root.get("Status") == "ERROR":
        error_msg = ode_root.get("Error", ode_root.get("Status", "Unknown error"))
        print(f"[ERROR] ODE API returned an error: {error_msg}")
        return []

    # --- Parse product count ---
    count = int(ode_root.get("Count", 0))
    print(f"[INFO] ODE returned {count} product(s).")

    if count == 0:
        return []

    # --- Extract product list ---
    # The ODE response nests products as: ODEResults → Products → Product
    products_raw = ode_root.get("Products", {}).get("Product", [])

    # Handle single-product responses (ODE returns a dict instead of a list)
    if isinstance(products_raw, dict):
        products_raw = [products_raw]

    # --- Parse each product into a clean dictionary ---
    products = []
    for p in products_raw:
        parsed = _parse_product(p)
        if parsed is not None:
            products.append(parsed)

    print(f"[INFO] Successfully parsed {len(products)} product(s).")
    return products


# =============================================================================
# Core functions — Incidence angle filtering
# =============================================================================

def filter_by_incidence_angle(
    products: list[dict],
    min_incidence: float,
    max_incidence: float,
    bbox: dict,
    product_type: str,
) -> list[dict]:
    """
    Filter M3 products by mean solar incidence angle within the user's ROI.

    For each candidate product, uses the LOC (geolocation) file to identify
    which pixels fall within the user's bounding box, then reads the OBS
    geometry Band 2 (To-Sun Zenith = incidence angle) for only those pixels.

    This is scientifically critical because M3 strips are pole-to-pole
    push-broom scans (~145° latitude).  The incidence angle ranges from
    0° to 180° across a single strip, making the strip-wide mean
    meaningless for a small ROI.

    If LOC files are unavailable (or numpy is not installed), falls back
    to the strip-wide mean with a warning.

    The workflow depends on the requested product type:
      - CALIMG / CALIV2 / CALIV3: OBS + LOC files are in the product's
        own file list.  No extra API query is needed.
      - REFIMG: Level 2 products ship with SUP files, NOT OBS/LOC.
        This function automatically queries CALIMG products in the same
        bounding box and matches them by observation timestamp.

    Args:
        products:      List of product dicts returned by search_m3_products().
        min_incidence: Minimum acceptable mean incidence angle (degrees).
        max_incidence: Maximum acceptable mean incidence angle (degrees).
        bbox:          Bounding box dict with keys minlat, maxlat, westlon, eastlon.
        product_type:  Product type used in the original search.

    Returns:
        Filtered list of product dicts.  Each passing product gains extra
        keys: ``mean_incidence_angle``, ``incidence_std``, ``roi_pixels``.
    """
    print(f"\n{'─'*60}")
    print(f" Incidence angle filtering: [{min_incidence:.1f}°, {max_incidence:.1f}°]")
    print(f" ROI: lat [{bbox['minlat']:.2f}, {bbox['maxlat']:.2f}], "
          f"lon [{bbox['westlon']:.2f}, {bbox['eastlon']:.2f}]")
    print(f"{'─'*60}")

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    # --- Step 1: Build observation-ID → geometry URL mapping (OBS + LOC) ---
    if product_type in PRODUCT_TYPES_WITH_OBS:
        geo_map = _build_geometry_url_map(products)
        n_obs = sum(1 for v in geo_map.values() if "obs_hdr_url" in v)
        n_loc = sum(1 for v in geo_map.values() if "loc_hdr_url" in v)
        print(f"[INFO] Geometry files: {n_obs} OBS + {n_loc} LOC "
              f"for {len(products)} products.")
    else:
        print(f"[INFO] {product_type} products do not include OBS/LOC files.")
        print(f"       Searching CALIMG products in the same area...")
        calimg_products = search_m3_products(
            minlat=bbox["minlat"],
            maxlat=bbox["maxlat"],
            westlon=bbox["westlon"],
            eastlon=bbox["eastlon"],
            product_type="CALIMG",
            limit=DEFAULT_QUERY_LIMIT,
        )
        geo_map = _build_geometry_url_map(calimg_products)
        n_obs = sum(1 for v in geo_map.values() if "obs_hdr_url" in v)
        n_loc = sum(1 for v in geo_map.values() if "loc_hdr_url" in v)
        print(f"[INFO] Cross-referenced geometry: {n_obs} OBS + {n_loc} LOC "
              f"from {len(calimg_products)} CALIMG product(s).")

    # --- Step 2: For each product, compute ROI incidence and filter ---
    filtered = []

    for i, p in enumerate(products, 1):
        obs_id = extract_observation_id(p["product_id"])
        geo_info = geo_map.get(obs_id)

        prefix = f"  [{i}/{len(products)}] {p['product_id']}"

        if not geo_info or "obs_hdr_url" not in geo_info:
            print(f"{prefix}: no matching OBS file — SKIP")
            continue

        has_loc = ("loc_hdr_url" in geo_info and "loc_img_url" in geo_info)

        # --- Try ROI-specific filtering first (requires LOC + numpy) ---
        result = None
        method = None

        if has_loc and HAS_NUMPY:
            print(f"{prefix}: ROI filtering (LOC+OBS)...", end=" ", flush=True)
            result = _read_roi_incidence(
                geo_info["obs_hdr_url"], geo_info["obs_img_url"],
                geo_info["loc_hdr_url"], geo_info["loc_img_url"],
                bbox, session,
            )
            if result is not None:
                method = "roi"

        # --- Fallback: strip-wide mean (no LOC or ROI read failed) ---
        if result is None:
            if has_loc and HAS_NUMPY:
                print("ROI failed, ", end="", flush=True)
            reason = "no LOC" if not has_loc else ("no numpy" if not HAS_NUMPY else "fallback")
            print(f"{prefix}: strip-wide mean ({reason})...", end=" ", flush=True)
            mean_inc = _read_incidence_from_obs(
                geo_info["obs_hdr_url"], geo_info["obs_img_url"], session
            )
            if mean_inc is not None:
                result = (mean_inc, None, None)
                method = "strip_mean"

        if result is None:
            print("failed — SKIP")
            continue

        mean_inc, std_inc, n_pixels = result
        p["mean_incidence_angle"] = mean_inc
        if std_inc is not None:
            p["incidence_std"] = std_inc
        if n_pixels is not None:
            p["roi_pixels"] = n_pixels
        if method:
            p["incidence_method"] = method

        # --- Apply filter ---
        if min_incidence <= mean_inc <= max_incidence:
            filtered.append(p)
            detail = f"mean={mean_inc:.1f}°"
            if std_inc is not None:
                detail += f" ±{std_inc:.1f}°"
            if n_pixels is not None:
                detail += f" ({n_pixels} px)"
            print(f"{detail} — PASS")
        else:
            detail = f"mean={mean_inc:.1f}°"
            if std_inc is not None:
                detail += f" ±{std_inc:.1f}°"
            print(f"{detail} — outside range, EXCLUDED")

    print(f"\n[INFO] Incidence filter result: "
          f"{len(filtered)}/{len(products)} product(s) passed.\n")
    return filtered


def _build_obs_url_map(products: list[dict]) -> dict:
    """
    Scan product file lists and build a mapping from observation ID
    to OBS file URLs (HDR + IMG).

    Note: This function is superseded by _build_geometry_url_map for the
    ROI-based filtering workflow, but is retained as a simpler utility
    for cases where only OBS URLs are needed (and for test coverage).

    Args:
        products: List of parsed product dicts (must include 'files').

    Returns:
        Dict mapping observation_id → {"hdr_url": str, "img_url": str}.
    """
    obs_map: dict[str, dict] = {}

    for p in products:
        obs_id = extract_observation_id(p["product_id"])
        hdr_url = None
        img_url = None

        for f in p["files"]:
            fname_upper = f["filename"].upper()
            url = f["url"]
            if fname_upper.endswith("_OBS.HDR") and url:
                hdr_url = url
            elif fname_upper.endswith("_OBS.IMG") and url:
                img_url = url

        if hdr_url and img_url:
            obs_map[obs_id] = {"hdr_url": hdr_url, "img_url": img_url}

    return obs_map


def _build_geometry_url_map(products: list[dict]) -> dict:
    """
    Scan product file lists and build a mapping from observation ID
    to geometry file URLs (OBS HDR/IMG + LOC HDR/IMG).

    This extends _build_obs_url_map by also extracting LOC (geolocation)
    file URLs, which are needed for ROI-specific incidence filtering.

    Args:
        products: List of parsed product dicts (must include 'files').

    Returns:
        Dict mapping observation_id → {
            "obs_hdr_url": str, "obs_img_url": str,   (if OBS found)
            "loc_hdr_url": str, "loc_img_url": str,   (if LOC found)
        }.
    """
    geo_map: dict[str, dict] = {}

    for p in products:
        obs_id = extract_observation_id(p["product_id"])
        obs_hdr = obs_img = loc_hdr = loc_img = None

        for f in p["files"]:
            fname_upper = f["filename"].upper()
            url = f["url"]
            if fname_upper.endswith("_OBS.HDR") and url:
                obs_hdr = url
            elif fname_upper.endswith("_OBS.IMG") and url:
                obs_img = url
            elif fname_upper.endswith("_LOC.HDR") and url:
                loc_hdr = url
            elif fname_upper.endswith("_LOC.IMG") and url:
                loc_img = url

        entry: dict[str, str] = {}
        if obs_hdr and obs_img:
            entry["obs_hdr_url"] = obs_hdr
            entry["obs_img_url"] = obs_img
        if loc_hdr and loc_img:
            entry["loc_hdr_url"] = loc_hdr
            entry["loc_img_url"] = loc_img
        if entry:
            geo_map[obs_id] = entry

    return geo_map


def extract_observation_id(product_id: str) -> str:
    """
    Extract the observation timestamp portion from an M3 product ID.

    M3 product IDs follow the pattern:
        M3{G|T}YYYYMMDDTHHMMSS_V##_XXX
    where XXX = RFL, RDN, OBS, SUP, LOC, etc.

    The observation ID (everything before ``_V``) is shared across
    all processing levels of the same observation, so it can be used
    to cross-reference products.

    Examples:
        "M3G20090107T130225_V01_RFL"  → "M3G20090107T130225"
        "M3G20090107T130225_V01_RDN"  → "M3G20090107T130225"
        "M3T20090420T105458_V02_RFL"  → "M3T20090420T105458"

    Args:
        product_id: Full M3 product ID string.

    Returns:
        Observation timestamp string (e.g., "M3G20090107T130225").
    """
    # Split on '_V' which separates timestamp from version+suffix
    idx = product_id.find("_V")
    if idx > 0:
        return product_id[:idx]
    return product_id


def _read_incidence_from_obs(
    hdr_url: str,
    img_url: str,
    session: requests.Session,
) -> Optional[float]:
    """
    Download OBS Band 2 (solar incidence angle) and compute its mean value.

    Strategy:
      1. Download the ENVI HDR file (~1 KB) to learn image dimensions.
      2. Compute the byte offset and size of Band 2 in the BSQ binary.
      3. Use an HTTP Range request to download ONLY Band 2 (~4 MB),
         avoiding the full OBS file (~40 MB for all 10 bands).
      4. Parse the raw bytes as float32 and compute the mean,
         excluding fill/invalid pixels.

    Args:
        hdr_url:  URL of the OBS ENVI header file (*.HDR).
        img_url:  URL of the OBS binary image file (*.IMG).
        session:  Reusable requests.Session for connection pooling.

    Returns:
        Mean solar incidence angle in degrees, or None on failure.
    """
    try:
        # ----- 1. Download and parse ENVI HDR -----
        resp = session.get(hdr_url, timeout=DEFAULT_TIMEOUT_S)
        resp.raise_for_status()
        hdr = parse_envi_hdr(resp.text)

        samples = hdr["samples"]
        lines = hdr["lines"]
        if samples <= 0 or lines <= 0:
            return None

        # ----- 2. Calculate byte range for Band 2 (BSQ layout) -----
        # BSQ (Band Sequential) stores all pixels of Band 1, then Band 2, etc.
        bytes_per_band = samples * lines * OBS_BYTES_PER_PIXEL
        band2_start = hdr["header_offset"] + (OBS_BAND_INDEX_INCIDENCE * bytes_per_band)
        band2_end = band2_start + bytes_per_band - 1

        # ----- 3. HTTP Range request for Band 2 only -----
        resp = session.get(
            img_url,
            headers={"Range": f"bytes={band2_start}-{band2_end}"},
            timeout=120,
        )

        if resp.status_code == 206:
            # Partial content — server honoured the Range request
            raw_bytes = resp.content
        elif resp.status_code == 200:
            # Server returned the entire file — slice out Band 2
            raw_bytes = resp.content[band2_start:band2_end + 1]
        else:
            return None

        expected_size = bytes_per_band
        if len(raw_bytes) < expected_size:
            # Incomplete data — use what we got
            expected_size = len(raw_bytes)

        # ----- 4. Parse binary → float32 array -----
        # ENVI byte_order: 0 = little-endian, 1 = big-endian (network order)
        big_endian = (hdr["byte_order"] == 1)

        if HAS_NUMPY:
            # Fast path with numpy
            dtype = np.dtype(">f4") if big_endian else np.dtype("<f4")
            data = np.frombuffer(raw_bytes[:expected_size], dtype=dtype)

            # Filter out invalid pixels:
            #   - fill values (often -999, 0, or very large)
            #   - NaN / Inf
            #   - physically impossible angles (< 0° or > 180°)
            valid_mask = np.isfinite(data) & (data > 0.0) & (data <= 180.0)
            valid = data[valid_mask]

            if len(valid) == 0:
                return None
            return float(np.mean(valid))
        else:
            # Fallback: pure Python with struct module (slower but no deps)
            endian = ">" if big_endian else "<"
            n_pixels = expected_size // OBS_BYTES_PER_PIXEL
            values = struct.unpack(f"{endian}{n_pixels}f", raw_bytes[:n_pixels * 4])

            valid = [v for v in values if 0.0 < v <= 180.0 and v == v]  # v==v filters NaN
            if not valid:
                return None
            return sum(valid) / len(valid)

    except Exception as e:
        print(f"\n  [WARNING] Failed to read OBS: {e}")
        return None


def _read_band_rows(
    img_url: str,
    hdr_info: dict,
    band_index: int,
    row_start: int,
    row_end: int,
    session: requests.Session,
):
    """
    Download specific rows of a specific band via HTTP Range request.

    For a BSQ (Band Sequential) file, each band's data is contiguous.
    Within a band, rows are stored sequentially.  This function computes
    the exact byte range for the requested rows and issues a single
    HTTP Range request.

    Args:
        img_url:    URL of the BSQ binary image file.
        hdr_info:   Parsed ENVI header dict (from parse_envi_hdr).
        band_index: 0-based band index.
        row_start:  First row to read (0-based, inclusive).
        row_end:    Last row to read (0-based, inclusive).
        session:    Reusable requests.Session.

    Returns:
        numpy ndarray of shape (n_rows, samples) with float32 values,
        or None on failure.
    """
    samples = hdr_info["samples"]
    lines = hdr_info["lines"]
    bpp = 4  # float32

    # BSQ layout: [header_offset][Band0: lines*samples*bpp][Band1: ...][...]
    bytes_per_band = samples * lines * bpp
    band_offset = hdr_info["header_offset"] + band_index * bytes_per_band

    # Byte range for the requested rows within this band
    row_byte_start = band_offset + row_start * samples * bpp
    n_rows = row_end - row_start + 1
    n_bytes = n_rows * samples * bpp
    row_byte_end = row_byte_start + n_bytes - 1

    resp = session.get(
        img_url,
        headers={"Range": f"bytes={row_byte_start}-{row_byte_end}"},
        timeout=120,
    )

    if resp.status_code == 206:
        raw = resp.content
    elif resp.status_code == 200:
        # Server ignored Range — slice from full response
        raw = resp.content[row_byte_start:row_byte_end + 1]
    else:
        return None

    if len(raw) < n_bytes:
        return None

    big_endian = (hdr_info["byte_order"] == 1)
    dtype = np.dtype(">f4") if big_endian else np.dtype("<f4")
    return np.frombuffer(raw[:n_bytes], dtype=dtype).reshape(n_rows, samples)


def _read_roi_incidence(
    obs_hdr_url: str,
    obs_img_url: str,
    loc_hdr_url: str,
    loc_img_url: str,
    bbox: dict,
    session: requests.Session,
) -> Optional[tuple]:
    """
    Compute mean solar incidence angle for ROI pixels only.

    M3 strips are pole-to-pole push-broom scans covering ~145° of latitude.
    Within a single strip, the incidence angle varies from near 0° to 180°,
    with a standard deviation of ~48°.  Computing the strip-wide mean is
    scientifically meaningless for a small region of interest.

    This function uses the LOC (geolocation) file to identify which pixels
    fall within the user's bounding box, then reads the OBS file's Band 2
    (solar incidence) for only those pixels.

    Strategy (7 steps, optimized to minimize HTTP downloads):
      1. Parse LOC + OBS ENVI headers (~2 KB total)
      2. Probe first/last row of LOC latitude band (~2.4 KB total)
      3. Linear interpolation → estimate row range for ROI
      4. Download LOC latitude for estimated rows → identify matching rows
      5. Download LOC longitude for refined rows → build full ROI mask
      6. Download OBS incidence (Band 2) for the same rows
      7. Apply ROI mask → compute (mean, std, n_pixels)

    Total download per product: ~0.5–2 MB (vs ~5.5 MB for strip-wide).

    Args:
        obs_hdr_url: URL of OBS ENVI header (.HDR).
        obs_img_url: URL of OBS binary data (.IMG).
        loc_hdr_url: URL of LOC ENVI header (.HDR).
        loc_img_url: URL of LOC binary data (.IMG).
        bbox:        Bounding box dict {minlat, maxlat, westlon, eastlon}.
        session:     Reusable requests.Session.

    Returns:
        Tuple (mean_incidence, std_incidence, n_roi_pixels) or None.
    """
    try:
        # ── Step 1: Parse headers to get image dimensions ──
        loc_resp = session.get(loc_hdr_url, timeout=DEFAULT_TIMEOUT_S)
        loc_resp.raise_for_status()
        loc_hdr = parse_envi_hdr(loc_resp.text)

        obs_resp = session.get(obs_hdr_url, timeout=DEFAULT_TIMEOUT_S)
        obs_resp.raise_for_status()
        obs_hdr = parse_envi_hdr(obs_resp.text)

        samples = loc_hdr["samples"]
        lines = loc_hdr["lines"]
        if samples <= 0 or lines <= 0:
            return None

        # LOC and OBS must have matching dimensions
        if obs_hdr["samples"] != samples or obs_hdr["lines"] != lines:
            print(f"\n  [WARNING] LOC/OBS dimension mismatch: "
                  f"LOC={samples}x{lines}, OBS={obs_hdr['samples']}x{obs_hdr['lines']}")
            return None

        # ── Step 2: Probe first and last row of LOC latitude ──
        big_endian = (loc_hdr["byte_order"] == 1)
        dtype = np.dtype(">f4") if big_endian else np.dtype("<f4")
        bpp = LOC_BYTES_PER_PIXEL

        lat_band_offset = (loc_hdr["header_offset"]
                           + LOC_BAND_INDEX_LATITUDE * samples * lines * bpp)

        # Read first row
        row0_start = lat_band_offset
        row0_end = row0_start + samples * bpp - 1
        resp = session.get(
            loc_img_url,
            headers={"Range": f"bytes={row0_start}-{row0_end}"},
            timeout=60,
        )
        if resp.status_code not in (200, 206):
            return None
        raw = resp.content if resp.status_code == 206 else resp.content[row0_start:row0_end + 1]
        if len(raw) < samples * bpp:
            return None
        first_row_lat = np.frombuffer(raw[:samples * bpp], dtype=dtype)

        # Read last row
        last_row_offset = lat_band_offset + (lines - 1) * samples * bpp
        last_row_end = last_row_offset + samples * bpp - 1
        resp = session.get(
            loc_img_url,
            headers={"Range": f"bytes={last_row_offset}-{last_row_end}"},
            timeout=60,
        )
        if resp.status_code not in (200, 206):
            return None
        raw = resp.content if resp.status_code == 206 else resp.content[last_row_offset:last_row_end + 1]
        if len(raw) < samples * bpp:
            return None
        last_row_lat = np.frombuffer(raw[:samples * bpp], dtype=dtype)

        # Median latitude of valid pixels in first/last row
        valid_first = first_row_lat[np.isfinite(first_row_lat) & (np.abs(first_row_lat) <= 90)]
        valid_last = last_row_lat[np.isfinite(last_row_lat) & (np.abs(last_row_lat) <= 90)]
        if len(valid_first) == 0 or len(valid_last) == 0:
            return None

        lat_row0 = float(np.median(valid_first))
        lat_rowN = float(np.median(valid_last))

        # ── Step 3: Estimate ROI row range via linear interpolation ──
        minlat = bbox["minlat"]
        maxlat = bbox["maxlat"]

        if abs(lat_rowN - lat_row0) < 0.1:
            # Strip barely spans any latitude — download everything
            est_row_start = 0
            est_row_end = lines - 1
        else:
            # Linear interpolation — assumes latitude varies roughly linearly
            # along the push-broom track.  This holds well for standard M3
            # orbits but may be slightly off during orbital manoeuvres.
            # The generous buffer below (10% + 100 rows) compensates for
            # any non-linearity, and Step 4 then refines to exact matches.
            #   row ≈ (target_lat - lat_row0) / (lat_rowN - lat_row0) * (lines - 1)
            frac_min = (minlat - lat_row0) / (lat_rowN - lat_row0)
            frac_max = (maxlat - lat_row0) / (lat_rowN - lat_row0)

            row_a = int(frac_min * (lines - 1))
            row_b = int(frac_max * (lines - 1))

            # Sort and add generous buffer (10% of strip + 100 rows)
            buffer = max(int(lines * 0.1), 100)
            est_row_start = max(0, min(row_a, row_b) - buffer)
            est_row_end = min(lines - 1, max(row_a, row_b) + buffer)

        # ── Step 4: Download LOC latitude for estimated rows ──
        lat_data = _read_band_rows(
            loc_img_url, loc_hdr, LOC_BAND_INDEX_LATITUDE,
            est_row_start, est_row_end, session,
        )
        if lat_data is None:
            return None

        # Build latitude mask
        lat_mask = np.isfinite(lat_data) & (lat_data >= minlat) & (lat_data <= maxlat)

        if not np.any(lat_mask):
            return None

        # Find contiguous row range containing lat-matching pixels
        rows_with_match = np.where(lat_mask.any(axis=1))[0]
        refined_start = int(rows_with_match[0])
        refined_end = int(rows_with_match[-1])

        # Absolute row indices in the full image
        abs_row_start = est_row_start + refined_start
        abs_row_end = est_row_start + refined_end

        # Slice to refined range
        lat_refined = lat_data[refined_start:refined_end + 1]
        lat_mask_refined = lat_mask[refined_start:refined_end + 1]

        # ── Step 5: Download LOC longitude for refined rows ──
        lon_data = _read_band_rows(
            loc_img_url, loc_hdr, LOC_BAND_INDEX_LONGITUDE,
            abs_row_start, abs_row_end, session,
        )
        if lon_data is None:
            return None

        # Normalize bbox longitudes to 0–360
        westlon = bbox["westlon"] % 360
        eastlon = bbox["eastlon"] % 360

        # Normalize LOC longitudes to 0–360
        lon_norm = lon_data % 360

        if westlon <= eastlon:
            lon_mask = np.isfinite(lon_data) & (lon_norm >= westlon) & (lon_norm <= eastlon)
        else:
            # Longitude wraps around 0° (e.g., westlon=350°, eastlon=10°)
            lon_mask = np.isfinite(lon_data) & ((lon_norm >= westlon) | (lon_norm <= eastlon))

        # Full ROI mask: latitude AND longitude
        roi_mask = lat_mask_refined & lon_mask

        n_roi = int(np.sum(roi_mask))
        if n_roi == 0:
            return None

        # ── Step 6: Download OBS incidence (Band 2) for refined rows ──
        inc_data = _read_band_rows(
            obs_img_url, obs_hdr, OBS_BAND_INDEX_INCIDENCE,
            abs_row_start, abs_row_end, session,
        )
        if inc_data is None:
            return None

        # ── Step 7: Apply ROI mask and compute statistics ──
        roi_incidence = inc_data[roi_mask]

        # Filter physically valid angles (0° < angle ≤ 180°, finite)
        valid = roi_incidence[
            np.isfinite(roi_incidence) & (roi_incidence > 0.0) & (roi_incidence <= 180.0)
        ]

        if len(valid) == 0:
            return None

        return (float(np.mean(valid)), float(np.std(valid)), int(len(valid)))

    except Exception as e:
        print(f"\n  [WARNING] ROI incidence read failed: {e}")
        return None


def parse_envi_hdr(hdr_text: str) -> dict:
    """
    Parse an ENVI header file (.HDR) to extract image dimensions and format.

    ENVI headers are plain text with key = value pairs.  Multi-line values
    are enclosed in curly braces ``{ ... }``.

    The critical fields for reading M3 OBS binary data:
      - samples:       Number of pixels per line (columns)
      - lines:         Number of lines (rows)
      - bands:         Number of spectral bands (10 for OBS)
      - data_type:     4 = float32
      - byte_order:    0 = little-endian, 1 = big-endian
      - interleave:    bsq (Band Sequential) for M3 OBS
      - header_offset: Bytes to skip before binary data starts

    Args:
        hdr_text: Full text content of the ENVI .HDR file.

    Returns:
        Dict with integer values for samples, lines, bands, data_type,
        byte_order, header_offset, and string for interleave.
    """
    info: dict[str, str] = {}

    # Remove the "ENVI" marker line if present
    clean = hdr_text.replace("\r\n", "\n")
    clean = re.sub(r"^ENVI\s*\n", "", clean)

    # Parse key = value pairs, handling multi-line {…} values
    current_key: Optional[str] = None
    current_val: list[str] = []
    in_braces = False

    for line in clean.split("\n"):
        if in_braces:
            current_val.append(line.strip())
            if "}" in line:
                in_braces = False
                if current_key:
                    info[current_key] = " ".join(current_val)
                current_key = None
                current_val = []
            continue

        if "=" in line:
            key, _, val = line.partition("=")
            key = key.strip().lower().replace(" ", "_")
            val = val.strip()

            if "{" in val and "}" not in val:
                # Start of a multi-line value
                in_braces = True
                current_key = key
                current_val = [val]
            else:
                info[key] = val

    return {
        "samples": int(info.get("samples", "0")),
        "lines": int(info.get("lines", "0")),
        "bands": int(info.get("bands", "0")),
        "data_type": int(info.get("data_type", "4")),
        "byte_order": int(info.get("byte_order", "1")),
        "header_offset": int(info.get("header_offset", "0")),
        "interleave": info.get("interleave", "bsq").strip().lower(),
    }


# =============================================================================
# Core functions — Display & Download
# =============================================================================

def display_results(products: list[dict], show_files: bool = False) -> None:
    """
    Print search results in a human-readable table format.

    Args:
        products:   List of parsed product dictionaries.
        show_files: If True, also list all downloadable files for each product.
    """
    if not products:
        print("\nNo products found.")
        return

    print(f"\n{'='*80}")
    print(f" M3 Search Results — {len(products)} product(s) found")
    print(f"{'='*80}\n")

    for i, p in enumerate(products, 1):
        # --- Calculate total file size ---
        total_kb = sum(f["size_kb"] for f in p["files"] if f["size_kb"])
        total_mb = total_kb / 1024

        print(f"  [{i:3d}] {p['product_id']}")
        print(f"        Center    : ({p['center_lat']:.4f}°N, {p['center_lon']:.4f}°E)")
        print(f"        Lat range : [{p['min_lat']:.4f}, {p['max_lat']:.4f}]")
        print(f"        Lon range : [{p['west_lon']:.4f}, {p['east_lon']:.4f}]")
        print(f"        Obs. time : {p['observation_time']}")
        print(f"        Orbit     : {p['start_orbit']}")
        print(f"        Files     : {len(p['files'])} file(s), ~{total_mb:.1f} MB total")

        # Show incidence angle if it was computed by the filter
        if "mean_incidence_angle" in p:
            inc_str = f"{p['mean_incidence_angle']:.1f}°"
            if "incidence_std" in p:
                inc_str += f" ±{p['incidence_std']:.1f}°"
            if "roi_pixels" in p:
                inc_str += f" ({p['roi_pixels']} ROI pixels)"
            method = p.get("incidence_method", "")
            if method == "strip_mean":
                inc_str += " [strip-wide mean]"
            print(f"        Incidence : {inc_str}")

        if show_files:
            for f in p["files"]:
                size_str = f"{f['size_kb']/1024:.1f} MB" if f["size_kb"] else "? MB"
                print(f"           → {f['filename']:50s}  {size_str:>10s}  [{f['type']}]")

        if p.get("description"):
            # Truncate long descriptions
            desc = p["description"][:100]
            print(f"        Desc.     : {desc}")

        print()


def download_products(
    products: list[dict],
    output_dir: str = "./m3_data",
    max_download: int = 0,
    file_filter: Optional[str] = None,
) -> list[str]:
    """
    Download M3 product files to a local directory.

    Creates a subdirectory for each product and downloads all associated
    files (or only those matching the filter pattern).

    Args:
        products:     List of parsed product dictionaries from search_m3_products().
        output_dir:   Root directory for downloaded files.
        max_download: Maximum number of products to download (0 = all).
        file_filter:  Optional filename substring filter. Only files whose names
                      contain this string will be downloaded.
                      Examples: ".IMG" (data only), ".LBL" (labels only),
                                "_OBS" (observation geometry), "_SUP" (supplemental)

    Returns:
        List of paths to downloaded files.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    if max_download > 0:
        products = products[:max_download]

    downloaded_files = []
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    for i, product in enumerate(products, 1):
        pid = product["product_id"]
        print(f"\n[{i}/{len(products)}] Downloading {pid}...")

        # Create a subdirectory for each product
        product_dir = output_path / pid
        product_dir.mkdir(parents=True, exist_ok=True)

        for f in product["files"]:
            filename = f["filename"]
            url = f["url"]

            if not url:
                continue

            # Apply file filter if specified
            if file_filter and file_filter.upper() not in filename.upper():
                continue

            filepath = product_dir / filename

            # Skip if already downloaded (simple idempotency check)
            if filepath.exists():
                expected_kb = f["size_kb"]
                actual_kb = filepath.stat().st_size / 1024
                if expected_kb and abs(actual_kb - expected_kb) < 1:
                    print(f"  [SKIP] {filename} (already exists)")
                    downloaded_files.append(str(filepath))
                    continue

            # Download the file
            size_str = f"{f['size_kb']/1024:.1f} MB" if f["size_kb"] else "unknown size"
            print(f"  [GET]  {filename} ({size_str})...")

            try:
                resp = session.get(url, timeout=300, stream=True)
                resp.raise_for_status()

                # Stream download for large files
                with open(filepath, "wb") as fout:
                    for chunk in resp.iter_content(chunk_size=1024 * 1024):
                        fout.write(chunk)

                downloaded_files.append(str(filepath))
                print(f"  [OK]   Saved to {filepath}")

            except requests.RequestException as e:
                print(f"  [FAIL] {filename}: {e}")

    print(f"\n[INFO] Downloaded {len(downloaded_files)} file(s) to {output_path}")
    return downloaded_files


# =============================================================================
# Internal helpers — ODE response parsing
# =============================================================================

def _parse_product(product: dict) -> Optional[dict]:
    """
    Parse a single ODE product entry into a clean metadata dictionary.

    The ODE API returns deeply nested JSON. This function extracts the
    most useful fields and flattens them into a simple dictionary.

    Args:
        product: Raw product dictionary from ODE JSON response.

    Returns:
        Parsed product dictionary, or None if parsing fails.
    """
    try:
        # --- Basic identification ---
        product_id = product.get("pdsid", "").strip()
        if not product_id:
            return None

        # --- Geographic coordinates ---
        center_lat = _safe_float(product.get("Center_latitude"))
        center_lon = _safe_float(product.get("Center_longitude"))
        min_lat = _safe_float(product.get("Minimum_latitude"))
        max_lat = _safe_float(product.get("Maximum_latitude"))
        west_lon = _safe_float(product.get("Westernmost_longitude"))
        east_lon = _safe_float(product.get("Easternmost_longitude"))

        # --- Temporal information ---
        obs_time = product.get("Observation_time", "")
        utc_start = product.get("UTC_start_time", "")
        utc_stop = product.get("UTC_stop_time", "")

        # --- Orbit information ---
        start_orbit = product.get("Start_orbit_number", "")
        stop_orbit = product.get("Stop_orbit_number", "")

        # --- URLs ---
        label_url = product.get("LabelURL", "")
        product_url = product.get("ProductURL", "")      # ODE product page
        external_url = product.get("External_url", "")    # JPL PDS link

        # --- Footprint geometry (WKT format) ---
        footprint = product.get("Footprint_geometry", "")

        # --- Description ---
        description = product.get("Description", "")

        # --- File list ---
        # ODE nests files as: Product → Product_files → Product_file
        # Product_file can be either a list (multiple files) or a dict (single file).
        files = _parse_product_files(product)

        return {
            "product_id": product_id,
            "center_lat": center_lat,
            "center_lon": center_lon,
            "min_lat": min_lat,
            "max_lat": max_lat,
            "west_lon": west_lon,
            "east_lon": east_lon,
            "observation_time": obs_time,
            "utc_start": utc_start,
            "utc_stop": utc_stop,
            "start_orbit": start_orbit,
            "stop_orbit": stop_orbit,
            "label_url": label_url,
            "product_url": product_url,
            "external_url": external_url,
            "footprint_wkt": footprint,
            "description": description,
            "files": files,
        }

    except Exception as e:
        print(f"[WARNING] Failed to parse product: {e}")
        return None


def _parse_product_files(product: dict) -> list[dict]:
    """
    Extract downloadable file information from an ODE product entry.

    Each M3 product typically includes several files:
      - *.IMG  — Main image data (radiance or reflectance)
      - *.HDR  — ENVI header file
      - *.LBL  — PDS label with full metadata
      - *.KML  — Footprint for Google Earth
      - *_OBS.IMG / *_SUP.IMG — Observation geometry / supplemental data
        (Contains per-pixel solar incidence, emission, phase angles, etc.)

    Args:
        product: Raw ODE product dictionary.

    Returns:
        List of file dictionaries with keys: filename, url, size_kb, type
    """
    raw_files = product.get("Product_files", {}).get("Product_file", [])

    # Handle single-file case (ODE returns dict instead of list)
    if isinstance(raw_files, dict):
        raw_files = [raw_files]

    files = []
    for f in raw_files:
        if not isinstance(f, dict):
            continue
        files.append({
            "filename": f.get("FileName", ""),
            "url": f.get("URL", ""),
            "size_kb": _safe_float(f.get("KBytes")),
            "type": f.get("Type", ""),
        })

    return files


# =============================================================================
# Utility functions
# =============================================================================

def _safe_float(value) -> float:
    """Safely convert a value to float. Returns 0.0 on failure."""
    if value is None:
        return 0.0
    try:
        return float(value)
    except (ValueError, TypeError):
        return 0.0


def save_results_json(products: list[dict], filepath: str) -> None:
    """
    Save search results to a JSON file for later analysis.

    Args:
        products: List of parsed product dictionaries.
        filepath: Output JSON file path.
    """
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(products, f, indent=2, ensure_ascii=False, default=str)
    print(f"[INFO] Results saved to {filepath}")


# =============================================================================
# Command-line interface
# =============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Search & download Chandrayaan-1 M3 data from PDS ODE REST API.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Search reflectance (L2) products around Apollo 11 site
  python m3_search.py --minlat 0.0 --maxlat 2.0 --westlon 22.0 --eastlon 25.0

  # Filter by incidence angle (keep only 20°–60°)
  python m3_search.py --minlat 0.0 --maxlat 2.0 --westlon 22.0 --eastlon 25.0 \\
                      --min-incidence 20 --max-incidence 60

  # Calibrated (L1B) products with incidence filter + file details
  python m3_search.py --minlat 0.0 --maxlat 2.0 --westlon 22.0 --eastlon 25.0 \\
                      --product-type CALIMG --min-incidence 30 --max-incidence 50 \\
                      --show-files

  # Download first 2 products (label + data files only)
  python m3_search.py --minlat 0.0 --maxlat 2.0 --westlon 22.0 --eastlon 25.0 \\
                      --download --max-download 2 --file-filter .IMG

  # Save search results to JSON
  python m3_search.py --minlat 0.0 --maxlat 2.0 --westlon 22.0 --eastlon 25.0 \\
                      --save-json results.json

M3 Product Types:
  RAWIMG  — Raw image (Level 0)
  CALIMG  — Calibrated radiance (Level 1B)
  CALIV2  — Calibrated radiance v2
  CALIV3  — Calibrated radiance v3
  REFIMG  — Reflectance (Level 2, recommended)

Incidence angle filtering (ROI-specific):
  When --min-incidence and/or --max-incidence are specified, the script
  uses LOC (geolocation) files to identify which pixels fall within your
  bounding box, then reads OBS Band 2 (incidence angle) for only those
  pixels.  This avoids the scientifically meaningless strip-wide mean.

  M3 strips span ~145° of latitude.  The incidence angle varies from
  0° to 180° across a single strip (std ≈ 48°), so the strip-wide
  mean tells you nothing about conditions at your specific ROI.

  For CALIMG/CALIV2/CALIV3: OBS + LOC files are in the product.
  For REFIMG: the script auto-searches corresponding CALIMG products.

  If LOC files are unavailable, falls back to strip-wide mean with
  a warning.  If neither --min-incidence nor --max-incidence is given,
  no geometry files are downloaded and no filtering is applied.
        """,
    )

    # Geographic bounding box (required)
    parser.add_argument("--minlat", type=float, required=True,
                        help="Southern latitude boundary (degrees, -90 to 90)")
    parser.add_argument("--maxlat", type=float, required=True,
                        help="Northern latitude boundary (degrees, -90 to 90)")
    parser.add_argument("--westlon", type=float, required=True,
                        help="Western longitude boundary (degrees, auto-normalized to 0-360)")
    parser.add_argument("--eastlon", type=float, required=True,
                        help="Eastern longitude boundary (degrees, auto-normalized to 0-360)")

    # Product type
    parser.add_argument("--product-type", type=str, default=DEFAULT_PRODUCT_TYPE,
                        choices=M3_PRODUCT_TYPES,
                        help=f"M3 product type (default: {DEFAULT_PRODUCT_TYPE})")

    # Incidence angle filtering (optional — both are independent)
    parser.add_argument("--min-incidence", type=float, default=None,
                        help="Minimum mean incidence angle in degrees (optional). "
                             "Triggers OBS geometry download for filtering.")
    parser.add_argument("--max-incidence", type=float, default=None,
                        help="Maximum mean incidence angle in degrees (optional). "
                             "Triggers OBS geometry download for filtering.")

    # Display options
    parser.add_argument("--show-files", action="store_true",
                        help="Show individual file details for each product")
    parser.add_argument("--limit", type=int, default=DEFAULT_QUERY_LIMIT,
                        help=f"Max products to query (default: {DEFAULT_QUERY_LIMIT})")

    # Download options
    parser.add_argument("--download", action="store_true",
                        help="Download product files after search")
    parser.add_argument("--max-download", type=int, default=0,
                        help="Max products to download (0 = all, default: 0)")
    parser.add_argument("--output-dir", type=str, default="./m3_data",
                        help="Download directory (default: ./m3_data)")
    parser.add_argument("--file-filter", type=str, default=None,
                        help="Only download files containing this substring "
                             "(e.g., '.IMG', '_OBS', '.LBL')")

    # Output options
    parser.add_argument("--save-json", type=str, default=None,
                        help="Save results to JSON file")

    args = parser.parse_args()

    # --- Run search ---
    products = search_m3_products(
        minlat=args.minlat,
        maxlat=args.maxlat,
        westlon=args.westlon,
        eastlon=args.eastlon,
        product_type=args.product_type,
        limit=args.limit,
    )

    # --- Optional: filter by incidence angle ---
    # Only activates when at least one of the two flags is given.
    if products and (args.min_incidence is not None or args.max_incidence is not None):
        products = filter_by_incidence_angle(
            products,
            min_incidence=args.min_incidence if args.min_incidence is not None else 0.0,
            max_incidence=args.max_incidence if args.max_incidence is not None else 90.0,
            bbox={
                "minlat": args.minlat,
                "maxlat": args.maxlat,
                "westlon": args.westlon,
                "eastlon": args.eastlon,
            },
            product_type=args.product_type,
        )

    # --- Display results ---
    display_results(products, show_files=args.show_files)

    # --- Save JSON if requested ---
    if args.save_json:
        save_results_json(products, args.save_json)

    # --- Download if requested ---
    if args.download and products:
        download_products(
            products,
            output_dir=args.output_dir,
            max_download=args.max_download,
            file_filter=args.file_filter,
        )


if __name__ == "__main__":
    main()
