# M3 Data Acquisition

**Search and download Chandrayaan-1 Moon Mineralogy Mapper (M3) satellite imagery from NASA's PDS Orbital Data Explorer (ODE) REST API.**

This toolkit provides two Python scripts for querying M3 hyperspectral data by geographic bounding box, with optional filtering by solar incidence angle and spatial resolution. It supports efficient partial downloads via HTTP Range requests, enabling per-pixel ROI-based analysis without fetching entire multi-gigabyte data files.

Originally adapted from the LUMOS pipeline's M0 (Data Acquisition) module for independent use with the M3 instrument.

---

## Table of Contents

- [Features](#features)
- [Repository Structure](#repository-structure)
- [Prerequisites](#prerequisites)
- [Quick Start](#quick-start)
- [Scripts Overview](#scripts-overview)
  - [m3_simple.py — Lightweight Search & Download](#m3_simplepy--lightweight-search--download)
  - [m3_search.py — Advanced Search with ROI Incidence Filtering](#m3_searchpy--advanced-search-with-roi-incidence-filtering)
- [M3 Background](#m3-background)
  - [Instrument Overview](#instrument-overview)
  - [Observation Modes and Spatial Resolution](#observation-modes-and-spatial-resolution)
  - [Product Types](#product-types)
  - [Product ID Structure](#product-id-structure)
  - [Companion Files — OBS, LOC, SUP](#companion-files--obs-loc-sup)
- [Why ROI-Based Filtering Matters](#why-roi-based-filtering-matters)
- [Incidence Angle Filtering — 7-Step Workflow](#incidence-angle-filtering--7-step-workflow)
- [ODE REST API Reference](#ode-rest-api-reference)
- [ENVI BSQ Binary Format](#envi-bsq-binary-format)
- [CLI Reference](#cli-reference)
  - [m3_simple.py Options](#m3_simplepy-options)
  - [m3_search.py Options](#m3_searchpy-options)
- [Usage Examples](#usage-examples)
- [JSON Output Schema](#json-output-schema)
- [Testing](#testing)
- [Links](#links)
- [License](#license)

---

## Features

- **Geographic search** — Query M3 products by latitude/longitude bounding box via the PDS ODE REST API
- **Multiple product types** — Support for all M3 processing levels: RAWIMG (L0), CALIMG (L1B), CALIV2, CALIV3, REFIMG (L2)
- **ROI-specific incidence angle filtering** — Uses LOC + OBS geometry files with HTTP Range requests to evaluate solar incidence angle for only the pixels within your region of interest, avoiding the scientifically meaningless strip-wide average
- **Spatial resolution filtering** — Filter by estimated ground resolution (70 / 140 / 280 m/px) based on observation mode and orbit altitude
- **Sorting** — Sort results by observation time, orbit number, or file size
- **Selective download** — Download full products or specific file types (`.IMG`, `.LBL`, `.JPG`, etc.) with streaming support for multi-GB files
- **Idempotent downloads** — Already-downloaded files are automatically skipped on re-run
- **Automatic longitude normalization** — Input longitudes in any range; they are auto-converted to the ODE-required 0-360 positive east format
- **Cross-referencing** — For REFIMG (Level 2) products that lack geometry files, automatically cross-references with corresponding CALIMG products by observation timestamp
- **Minimal dependencies** — Core search/download needs only `requests`; advanced filtering adds optional `numpy`

---

## Repository Structure

```
M3_data_acquisition/
├── m3_search.py                # Advanced script (search + ROI incidence filtering + download)
├── m3_simple.py                # Lightweight script (search + resolution filter + download)
├── test_m3_search.py           # Unit + integration tests for m3_search.py (74 tests)
├── test_m3_comprehensive.py    # CLI argument combination tests (41 tests)
├── test_m3_simple.py           # Unit + integration tests for m3_simple.py (31 tests)
├── apollo11_m3_results.json    # Example: M3 search results for Apollo 11 landing site
├── m3_data/                    # Downloaded product files (created on first download)
│   ├── M3G20090731T092152_V01_RDN/
│   │   ├── M3G20090731T092152_V01_L1B.LBL
│   │   └── *.JPG
│   └── M3G20090731T092152_V01_RFL/
│       └── ...
└── README.md
```

---

## Prerequisites

**Python 3.10+** is required.

```bash
# Core dependency (required for both scripts)
pip install requests

# Optional — enables ROI-based incidence filtering with numpy arrays
# Without numpy, m3_search.py falls back to stdlib struct module (slower)
pip install numpy

# For running tests
pip install pytest
```

---

## Quick Start

### 1. Basic Search

Search for M3 reflectance (Level 2) products near the Apollo 11 landing site (0.67°N, 23.47°E):

```bash
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25
```

### 2. Download Browse Images

```bash
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --download --file-filter .JPG
```

### 3. Search with Incidence Angle Filtering

```bash
python m3_search.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --min-incidence 30 --max-incidence 60
```

### 4. Save Results to JSON

```bash
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --save-json results.json
```

---

## Scripts Overview

### m3_simple.py — Lightweight Search & Download

A concise single-file script (~300 lines) focused on the core workflow: **search, display, and download**. Ideal for quick data exploration.

**Key capabilities:**
- Geographic bounding box search via ODE REST API
- Observation mode and spatial resolution classification (Global/Target x 100km/200km orbit)
- Resolution filtering (`--max-resolution`)
- Result sorting (`--sort-by time|orbit|size`)
- Streaming file downloads with skip-if-exists logic
- JSON export

**Dependencies:** `requests` only (no numpy required).

**Functions:**
| Function | Description |
|----------|-------------|
| `search()` | Query ODE API, parse products with mode/resolution info |
| `_parse_mode()` | Classify observation mode and resolution from product ID + orbit |
| `display()` | Print human-readable results table |
| `download()` | Download product files with streaming and deduplication |

### m3_search.py — Advanced Search with ROI Incidence Filtering

A full-featured script (~1400 lines) that extends the basic workflow with **per-pixel ROI-based solar incidence angle filtering**. Essential for scientifically rigorous data selection.

**Key capabilities:**
- Everything in `m3_simple.py`, plus:
- ROI-specific incidence angle filtering using LOC (geolocation) + OBS (geometry) files
- ENVI BSQ binary header parsing
- HTTP Range requests for partial file downloads (only fetch the rows you need)
- Automatic REFIMG → CALIMG cross-referencing for geometry files
- Graceful fallback to strip-wide mean when LOC files are unavailable

**Dependencies:** `requests` (required), `numpy` (optional but recommended for array operations).

**Core functions:**
| Function | Description |
|----------|-------------|
| `search_m3_products()` | Query ODE API with full metadata extraction |
| `filter_by_incidence_angle()` | ROI-based incidence filtering orchestrator |
| `_read_roi_incidence()` | 7-step ROI incidence computation (LOC+OBS) |
| `_read_band_rows()` | HTTP Range download for specific BSQ band rows |
| `parse_envi_hdr()` | Parse ENVI header files for image dimensions |
| `extract_observation_id()` | Extract timestamp for cross-product matching |
| `display_results()` | Print detailed results with incidence statistics |
| `download_products()` | Download with file filtering and idempotency |

---

## M3 Background

### Instrument Overview

The **Moon Mineralogy Mapper (M3)** is a visible and near-infrared (VIS-NIR) imaging spectrometer that flew aboard India's Chandrayaan-1 lunar orbiter (2008-2009). It was a NASA-contributed guest instrument designed to characterize lunar surface mineralogy through hyperspectral imaging.

M3 operates as a **push-broom scanner**, capturing one cross-track line of 304 pixels at a time as the spacecraft orbits. A single observation strip extends from near one pole to the other, spanning approximately **145° of latitude** and containing roughly **304 × 4,500 pixels**.

### Observation Modes and Spatial Resolution

M3's spatial resolution depends on two factors: **observation mode** and **orbit altitude**.

**Observation mode** — identified by the 4th character of the product ID (`G` or `T`):

| Mode | ID Prefix | Spectral Bands | Spatial Binning | IFOV |
|------|-----------|----------------|-----------------|------|
| **Global** | `M3G...` | 85 bands | 2×2 binning | ~1.4 mrad |
| **Target** | `M3T...` | 260 bands | None | ~0.7 mrad |

**Orbit altitude** — changed mid-mission around orbit #3400 (May 20, 2009):

| Period | Orbit Altitude | Orbit Numbers |
|--------|---------------|---------------|
| OP1 (early) | 100 ± 20 km | < 3400 |
| OP2 (late) | 200 ± 20 km | ≥ 3400 |

Resolution = IFOV × altitude, yielding **4 combinations**:

| Mode | Orbit | Resolution | `resolution_m` |
|------|-------|-----------|-----------------|
| Target | 100 km (OP1) | **~70 m/px** | 70 |
| Target | 200 km (OP2) | **~140 m/px** | 140 |
| Global | 100 km (OP1) | **~140 m/px** | 140 |
| Global | 200 km (OP2) | **~280 m/px** | 280 |

The scripts automatically classify each product into one of these four categories using the product ID prefix and orbit number.

### Product Types

| Code | Processing Level | Description | Default |
|------|-----------------|-------------|---------|
| `RAWIMG` | Level 0 | Raw detector images (DN values) | |
| `CALIMG` | Level 1B | Calibrated radiance (W/m²/sr/µm) | |
| `CALIV2` | Level 1B v2 | Reprocessed calibrated radiance | |
| `CALIV3` | Level 1B v3 | Latest reprocessed calibrated radiance | |
| `REFIMG` | Level 2 | **Reflectance** (thermal + photometric correction) | **Default** |

**Which product type to choose:**
- **Mineral analysis, spectral comparisons** → `REFIMG` (reflectance, fully corrected)
- **Radiative transfer modeling, custom calibration** → `CALIMG` (radiance, includes OBS/LOC geometry files)
- **Raw data inspection** → `RAWIMG` (uncalibrated DN values)

### Product ID Structure

```
M3G20090107T130225_V01_RFL
│ │ │              │   │
│ │ │              │   └── Product suffix: RFL=reflectance, RDN=radiance, etc.
│ │ │              └── Processing version
│ │ └── Observation timestamp (UTC): 2009-01-07T13:02:25
│ └── Observation mode: G=Global, T=Target
└── Instrument: M3 (Moon Mineralogy Mapper)
```

The observation timestamp portion (before `_V`) is shared across all processing levels of the same observation, enabling cross-referencing between products.

### Companion Files — OBS, LOC, SUP

M3 products include companion files that vary by processing level:

#### OBS File (Level 1B companion — 10-band float32 BSQ)

Per-pixel observation geometry. This is the key file for incidence angle filtering.

| Band | Content | Usage |
|------|---------|-------|
| 1 | To-Sun Azimuth (°) | Solar azimuth angle |
| **2** | **To-Sun Zenith (°)** | **= Solar incidence angle** |
| 3 | To-M3 Azimuth (°) | Sensor azimuth angle |
| 4 | To-M3 Zenith (°) | = Emission angle |
| 5 | Phase Angle (°) | Sun-surface-sensor angle |
| 6 | To-Sun Path Length (AU) | Sun distance |
| 7 | To-M3 Path Length (m) | Spacecraft altitude |
| 8 | Facet Slope (°) | Local terrain slope |
| 9 | Facet Aspect (°) | Terrain slope direction |
| 10 | Facet Cos(i) | Local incidence cosine |

#### LOC File (Level 1B companion — 3-band float32 BSQ)

Per-pixel geolocation. Used to determine which pixels fall within a geographic ROI.

| Band | Content | Usage |
|------|---------|-------|
| **1** | **Longitude (°, 0-360)** | **ROI longitude matching** |
| **2** | **Latitude (°, -90 to +90)** | **ROI latitude matching** |
| 3 | Radius (m, from Moon center) | Topographic elevation |

#### SUP File (Level 2 companion — 3-band float32)

Supplemental science data for reflectance products. **Does not contain geometry information.**

| Band | Content |
|------|---------|
| 1 | 1489 nm reflectance (with spherical photometric correction) |
| 2 | Estimated surface temperature (K) |
| 3 | Band 84 radiance |

---

## Why ROI-Based Filtering Matters

### The Problem with Strip-Wide Averages

M3 is a push-broom sensor that captures strips spanning **~145° of latitude** — from near one pole to the other. Within a single strip, the solar incidence angle varies from near **0° to 180°** with a standard deviation of approximately **48°**.

```
      +---- 304 pixels (cross-track) ----+
      |                                   |
      |  o  North Pole (lat ~ +87°)       |  <- strip start
      |  |                                |
      |  |  incidence ~ 80°-90°           |    (low sun angle)
      |  |                                |
      |  |  ...~2,000 lines...            |
      |  |                                |
      |  |  incidence ~ 30°-50°           |    (moderate sun)
      |  *  User ROI (lat ~ 0.7°)         |  <- actual region of interest
      |  |                                |
      |  |  ...~2,000 lines...            |
      |  |                                |
      |  |  incidence ~ 60°-170°          |    (opposite side)
      |  o  South Pole (lat ~ -58°)       |  <- strip end
      |                                   |
      +-----------------------------------+
```

If you compute the strip-wide mean of all ~1.3 million pixels, you get a number like **~46°** regardless of what the actual illumination conditions are at your small ROI. A user filtering for `--min-incidence 30 --max-incidence 50` would incorrectly accept a strip where the ROI incidence is actually **70°**.

### The Solution: LOC-Based Pixel Identification

The LOC file provides exact latitude/longitude for every pixel. The workflow:

1. **Identify** which pixels fall within the user's bounding box using LOC coordinates
2. **Extract** incidence angles for only those pixels from OBS Band 2
3. **Compute** ROI-specific mean and standard deviation

**Comparison:**
```
Strip-wide mean: 45.9° ± 48.2°  (all ~1.3M pixels, 0°-180° range)
ROI mean:        38.7° ± 2.1°   (842 ROI pixels, 36°-42° range)
```

The strip-wide standard deviation of 48° is nearly meaningless, while the ROI standard deviation of 2° accurately reflects uniform illumination conditions.

---

## Incidence Angle Filtering — 7-Step Workflow

The following workflow is implemented in `m3_search.py` and is triggered when `--min-incidence` and/or `--max-incidence` are specified.

```
+-----------------------------------------------------+
| 1. ODE API Search (lat/lon bounding box)             |
|    -> candidate product list                         |
+-------------------------+---------------------------+
                          |
          --min-incidence or --max-incidence specified?
                          |
            +-------------+-------------+
            | No                        | Yes
            v                           v
      Show results     +-------------------------------------+
      immediately      | 2. Obtain geometry files (OBS + LOC) |
                       |    CALIMG: OBS+LOC included directly  |
                       |    REFIMG: cross-reference with CALIMG|
                       +------------------+------------------+
                                          |
                       +------------------v------------------+
                       | 3. Parse LOC+OBS headers (~2 KB)     |
                       |    -> image dimensions (samples x    |
                       |       lines)                         |
                       +------------------+------------------+
                                          |
                       +------------------v------------------+
                       | 4. Probe LOC latitude (~2.4 KB)      |
                       |    -> first/last row latitude        |
                       |    -> estimate ROI row range         |
                       +------------------+------------------+
                                          |
                       +------------------v------------------+
                       | 5. Download LOC latitude (est. rows) |
                       |    -> latitude mask                  |
                       |    -> refine to exact matching rows  |
                       +------------------+------------------+
                                          |
                       +------------------v------------------+
                       | 6. Download LOC longitude (refined)  |
                       |    -> lat + lon mask = ROI mask      |
                       +------------------+------------------+
                                          |
                       +------------------v------------------+
                       | 7. Download OBS incidence (refined)  |
                       |    -> apply ROI mask                 |
                       |    -> compute (mean, std, n_pixels)  |
                       |    -> accept or reject               |
                       +------------------+------------------+
                                          |
                       +------------------v------------------+
                       | 8. Display/download passing products |
                       +-------------------------------------+
```

### Download Efficiency

| Step | Download Size | Cumulative |
|------|--------------|------------|
| Step 3: LOC+OBS headers | ~2 KB | ~2 KB |
| Step 4: Latitude probe (first/last row) | ~2.4 KB | ~4.4 KB |
| Step 5: Latitude band (estimated rows) | ~1.2 MB | ~1.2 MB |
| Step 6: Longitude band (refined rows) | ~78 KB | ~1.3 MB |
| Step 7: Incidence band (refined rows) | ~78 KB | ~1.4 MB |
| **Total** | | **~1.4 MB** |

Comparison:
- Full OBS file: ~43 MB
- OBS Band 2 (full): ~5.3 MB
- **ROI approach: ~1.4 MB** (3% of full OBS, 26% of full band)

### Fallback Behavior

| Scenario | Fallback |
|----------|----------|
| LOC file unavailable | Strip-wide mean + warning |
| numpy not installed | Strip-wide mean via `struct` module |
| No valid ROI pixels found | Retry with strip-wide mean |
| Network error / timeout | Skip product |

Output indicators:
```
[1/3] M3G20090107T130225_V01_RDN: ROI filtering (LOC+OBS)... mean=38.7° ±2.1° (842 px) — PASS
[2/3] M3G20090203T175131_V01_RDN: strip-wide mean (no LOC)... mean=45.9° — EXCLUDED
[3/3] M3G20090317T205012_V01_RDN: ROI filtering (LOC+OBS)... mean=52.3° ±1.8° (910 px) — PASS
```

---

## ODE REST API Reference

### Endpoint

```
https://oderest.rsl.wustl.edu/live2
```

This single endpoint serves all planetary bodies (Moon, Mars, etc.). The `target` parameter selects the body.

### Chandrayaan-1 M3 Identifiers

| Parameter | Value | Description |
|-----------|-------|-------------|
| `target` | `Moon` | Target body |
| `ihid` | `CH1-ORB` | Instrument Host ID (Chandrayaan-1 Orbiter) |
| `iid` | `M3` | Instrument ID (Moon Mineralogy Mapper) |
| `pt` | `REFIMG` etc. | Product Type |

### Query Parameters

```python
params = {
    "query": "product",       # Product search mode
    "results": "fmpc",        # f=files, m=metadata, p=footprints, c=count
    "output": "JSON",         # Response format
    "target": "Moon",
    "ihid": "CH1-ORB",
    "iid": "M3",
    "pt": "REFIMG",           # Product type
    "minlat": 0.0,            # Southern latitude boundary
    "maxlat": 2.0,            # Northern latitude boundary
    "westlon": 22.0,          # Western longitude boundary (0-360)
    "eastlon": 25.0,          # Eastern longitude boundary (0-360)
    "limit": 500,             # Max results (default ~100 silently truncates)
}
```

### Important Caveats

| Issue | Detail |
|-------|--------|
| **Longitude range** | Must be 0-360 (positive east). Scripts auto-convert via `% 360`. |
| **Error responses** | ODE returns **HTTP 200 even on errors**. Errors are in the JSON body (`Error` / `Status` fields). |
| **Single result** | When exactly 1 product matches, ODE returns a `dict` instead of a `list`. Scripts handle this automatically. |
| **Limit parameter** | If omitted, results silently truncate at ~100. Always set explicitly. |
| **KBytes field** | May return `""` or `None`. Scripts use `float(val or 0)` for safety. |
| **No illumination metadata** | Incidence angle information is NOT in the API response. It exists only as per-pixel data in OBS files. |

---

## ENVI BSQ Binary Format

M3 OBS, LOC, and RDN files use **ENVI BSQ (Band Sequential)** format — a flat binary layout where each band's pixels are stored contiguously.

```
File layout:
  [header_offset bytes]                   <- usually 0
  [Band 0: samples x lines x 4 bytes]    <- all rows of Band 0
  [Band 1: samples x lines x 4 bytes]    <- all rows of Band 1
  ...
  [Band N: samples x lines x 4 bytes]
```

**Byte offset calculation for a specific band and row range:**

```python
bytes_per_pixel = 4                           # float32
bytes_per_band  = samples * lines * 4
band_offset     = header_offset + band_index * bytes_per_band
row_offset      = band_offset + row_index * samples * 4
row_size        = samples * 4                 # bytes per row
```

**HTTP Range request for partial download:**

```
GET /LOC.IMG HTTP/1.1
Range: bytes=8237984-9424191

-> Server returns HTTP 206 (Partial Content) with only the requested bytes
-> No need to download the entire multi-MB file
```

---

## CLI Reference

### m3_simple.py Options

```
Required:
  --minlat FLOAT          Southern latitude boundary (-90 to 90)
  --maxlat FLOAT          Northern latitude boundary
  --westlon FLOAT         Western longitude (auto-normalized to 0-360)
  --eastlon FLOAT         Eastern longitude

Search options:
  --product-type TYPE     RAWIMG | CALIMG | CALIV2 | CALIV3 | REFIMG (default: REFIMG)
  --limit INT             Max products to return (default: 100)
  --max-resolution METERS Only keep products with resolution <= this (e.g., 70, 140, 280)
  --sort-by FIELD         Sort results: time (newest first) | orbit | size (smallest first)

Download options:
  --download              Download files after search
  --max-download INT      Max products to download (default: 1, 0=all)
  --file-filter STR       Only download files containing this substring
  --output-dir PATH       Download directory (default: ./m3_data)

Output:
  --save-json PATH        Save results to JSON file
```

### m3_search.py Options

```
Required:
  --minlat FLOAT          Southern latitude boundary (-90 to 90)
  --maxlat FLOAT          Northern latitude boundary
  --westlon FLOAT         Western longitude (auto-normalized to 0-360)
  --eastlon FLOAT         Eastern longitude

Product type:
  --product-type TYPE     RAWIMG | CALIMG | CALIV2 | CALIV3 | REFIMG (default: REFIMG)

Incidence angle filtering (optional, ROI-specific):
  --min-incidence FLOAT   Minimum mean ROI incidence angle (degrees)
  --max-incidence FLOAT   Maximum mean ROI incidence angle (degrees)

Display options:
  --show-files            Show individual file details for each product
  --limit INT             Max products to query (default: 500)

Download options:
  --download              Download product files after search
  --max-download INT      Max products to download (0=all, default: 0)
  --output-dir PATH       Download directory (default: ./m3_data)
  --file-filter STR       Only download files containing this substring
                          (e.g., '.IMG', '.LBL', '_OBS', '.JPG')

Output:
  --save-json PATH        Save results to JSON file
```

---

## Usage Examples

### Basic Search

```bash
# Search M3 reflectance products around the Apollo 11 landing site
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25

# Search calibrated radiance (Level 1B) products
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --product-type CALIMG
```

### Resolution Filtering

```bash
# Only high-resolution products (Target@100km = ~70 m/px)
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --max-resolution 70

# Exclude lowest resolution (Global@200km = ~280 m/px)
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --max-resolution 140
```

### Sorting

```bash
# Sort by newest observation first
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --sort-by time

# Sort by smallest file size (download lighter products first)
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --sort-by size
```

### Incidence Angle Filtering

```bash
# Keep only products where the ROI mean incidence is 30°-60°
python m3_search.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --min-incidence 30 --max-incidence 60

# CALIMG products with incidence filter + detailed file listing
python m3_search.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --product-type CALIMG --min-incidence 30 --max-incidence 60 \
                    --show-files
```

### Downloading

```bash
# Download only label files (.LBL) for metadata inspection
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --download --file-filter .LBL

# Download browse images (.JPG) for all matching products
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --download --max-download 0 --file-filter .JPG

# Download full data files for first 2 products
python m3_search.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --download --max-download 2 --file-filter .IMG
```

### Combined Workflows

```bash
# High-res CALIMG, newest first, save JSON, download top 3 labels
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --product-type CALIMG --max-resolution 140 --sort-by time \
                    --save-json calimg_hires.json \
                    --download --file-filter .LBL --max-download 3

# South Pole-Aitken Basin: calibrated radiance with incidence 40°-70°
python m3_search.py --minlat -60 --maxlat -50 --westlon 150 --eastlon 180 \
                    --product-type CALIMG --min-incidence 40 --max-incidence 70

# Aristarchus Crater region reflectance data
python m3_search.py --minlat 23 --maxlat 24 --westlon 312 --eastlon 313
```

---

## JSON Output Schema

When using `--save-json`, results are saved with the following structure.

**m3_simple.py:**

```json
[
  {
    "id": "M3G20090107T130225_V01_RFL",
    "lat": 1.247,
    "lon": 24.913,
    "time": "2009-01-07T13:02:25",
    "orbit": "629",
    "mode": "Global",
    "resolution": "~140 m/px",
    "resolution_m": 140,
    "label_url": "https://...",
    "files": [
      {
        "name": "M3G20090107T130225_V01_RFL.IMG",
        "url": "https://...",
        "kb": 240230.4,
        "type": "Product"
      }
    ]
  }
]
```

**m3_search.py** (with incidence filtering):

```json
[
  {
    "product_id": "M3G20090731T092152_V01_RDN",
    "center_lat": 14.636,
    "center_lon": 33.789,
    "min_lat": -57.772,
    "max_lat": 87.044,
    "west_lon": 348.347,
    "east_lon": 33.798,
    "observation_time": "2009-07-31T09:47:26.000",
    "utc_start": "2009-07-31T09:21:52.000",
    "utc_stop": "2009-07-31T10:13:00.000",
    "start_orbit": "3157",
    "stop_orbit": "3157",
    "label_url": "https://...",
    "mean_incidence_angle": 38.7,
    "incidence_std": 2.1,
    "roi_pixels": 842,
    "incidence_method": "roi",
    "files": [...]
  }
]
```

---

## Testing

The project includes **146 tests** across three test files.

```bash
# Run all tests for all scripts
python -m pytest -v

# ─── m3_search.py tests ───

# All unit + integration tests (74 tests)
python -m pytest test_m3_search.py -v

# Offline unit tests only (no network required, 62 tests)
python -m pytest test_m3_search.py -v -k "not integration"

# Online integration tests only (requires ODE API, 12 tests)
python -m pytest test_m3_search.py -v -k "integration"

# ─── m3_simple.py tests ───

# All tests (31 tests)
python -m pytest test_m3_simple.py -v

# Offline only (24 tests)
python -m pytest test_m3_simple.py -v -k "not integration"

# ─── CLI argument combination tests ───

# Exhaustive CLI argument combinations (41 tests, ~10-20 min)
python -m pytest test_m3_comprehensive.py -v --tb=short
```

### Test Coverage

| Category | Count | Description |
|----------|-------|-------------|
| **m3_search.py unit tests** | | |
| Constants | 11 | API identifiers, OBS/LOC parameter verification |
| Longitude normalization | 6 | 0-360 conversion for negative, positive, >360 values |
| SafeFloat | 5 | Safe type conversion from various input types |
| Observation ID extraction | 7 | Timestamp extraction from product IDs |
| ENVI header parsing | 12 | Dimensions, byte order, multiline values, edge cases |
| OBS URL mapping | 4 | OBS file URL extraction from product file lists |
| Geometry URL mapping | 4 | Combined OBS+LOC URL extraction |
| Product parsing | 8 | ODE JSON response parsing |
| File parsing | 4 | File list parsing (list and dict formats) |
| JSON save/load | 1 | Results serialization round-trip |
| **m3_search.py integration tests** | | |
| API connectivity | 2 | ODE server accessibility, M3 identifier validation |
| Search | 3 | Apollo 11 REFIMG/CALIMG search, file verification |
| LOC file presence | 1 | CALIMG products include LOC files |
| Download | 2 | URL accessibility, LBL file download |
| Incidence filtering | 3 | CALIMG ROI filter, REFIMG cross-reference, narrow range exclusion |
| **m3_simple.py tests** | | |
| Constants | 3 | ODE URL, instrument IDs, product type list |
| Longitude | 3 | Negative, positive, >360 normalization |
| ParseMode | 7 | All mode/orbit combinations, boundary values, edge cases |
| Resolution filter | 4 | 70m/140m/280m filtering, unknown exclusion |
| Sort | 3 | time, orbit, size sorting |
| Display | 2 | Empty list, single product rendering |
| CLI | 2 | Missing argument error, help output |
| Integration | 7 | API connectivity, search, download, JSON, CLI |
| **CLI combination tests** | | |
| Coordinates | 7 | Various bounding boxes, negative longitudes, polar regions |
| Product types | 5 | All 5 product types |
| Incidence filtering | 7 | Range combinations, CALIMG/REFIMG cross-reference |
| Download | 6 | File filters, max download, output directories |
| Output | 4 | JSON save, show-files, display formatting |
| Limit | 3 | Various limit values |
| Combined | 4 | Multi-option combinations |
| Error handling | 5 | Invalid inputs, missing arguments |

---

## Links

- **ODE Web Interface:** https://ode.rsl.wustl.edu/moon/
- **ODE REST API Endpoint:** https://oderest.rsl.wustl.edu/live2
- **M3 PDS Archive:** https://pds-imaging.jpl.nasa.gov/volumes/m3.html
- **Chandrayaan-1 Mission Info:** https://nssdc.gsfc.nasa.gov/nmc/spacecraft/display.action?id=2008-052A

---

## License

This project is provided as-is for research and educational purposes.
