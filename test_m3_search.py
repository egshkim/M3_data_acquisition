#!/usr/bin/env python3
"""
test_m3_search.py — Tests for the M3 ODE REST API search script
================================================================

Three test suites:
  1. Unit tests (offline) — Validate parsing logic, longitude normalization,
     ENVI HDR parsing, observation ID extraction, etc.
  2. Integration tests (online) — Hit the live ODE API with Apollo 11 coords.
  3. Incidence filter integration test — Download real OBS Band 2 and filter.

Run all tests:
    python -m pytest test_m3_search.py -v

Run only offline tests (no network needed):
    python -m pytest test_m3_search.py -v -k "not integration"

Run only the Apollo 11 integration test:
    python -m pytest test_m3_search.py -v -k "apollo"
"""

import json
import os
import struct
import tempfile

import pytest
import requests

from m3_search import (
    DEFAULT_PRODUCT_TYPE,
    LOC_BAND_INDEX_LATITUDE,
    LOC_BAND_INDEX_LONGITUDE,
    LOC_BYTES_PER_PIXEL,
    M3_IHID,
    M3_IID,
    M3_PRODUCT_TYPES,
    OBS_BAND_INDEX_INCIDENCE,
    OBS_BYTES_PER_PIXEL,
    ODE_API_URL,
    PRODUCT_TYPES_WITH_OBS,
    _build_geometry_url_map,
    _build_obs_url_map,
    _parse_product,
    _parse_product_files,
    _safe_float,
    display_results,
    download_products,
    extract_observation_id,
    filter_by_incidence_angle,
    parse_envi_hdr,
    save_results_json,
    search_m3_products,
)


# =============================================================================
# Unit Tests — Offline (no network required)
# =============================================================================

class TestConstants:
    """Verify M3 ODE API identifiers are correct."""

    def test_m3_instrument_host_id(self):
        """Chandrayaan-1 orbiter IHID must be 'CH1-ORB'."""
        assert M3_IHID == "CH1-ORB"

    def test_m3_instrument_id(self):
        """Moon Mineralogy Mapper IID must be 'M3'."""
        assert M3_IID == "M3"

    def test_default_product_type(self):
        """Default product type should be REFIMG (Level 2 reflectance)."""
        assert DEFAULT_PRODUCT_TYPE == "REFIMG"

    def test_all_product_types_present(self):
        """All known M3 product types should be listed."""
        expected = {"RAWIMG", "CALIMG", "CALIV2", "CALIV3", "REFIMG"}
        assert set(M3_PRODUCT_TYPES) == expected

    def test_ode_api_url(self):
        """API URL should point to ODE REST live2 endpoint."""
        assert ODE_API_URL == "https://oderest.rsl.wustl.edu/live2"

    def test_product_types_with_obs(self):
        """Only calibrated product types include OBS geometry files."""
        assert PRODUCT_TYPES_WITH_OBS == {"CALIMG", "CALIV2", "CALIV3"}

    def test_obs_band_index(self):
        """Solar incidence angle is Band 2 (0-indexed = 1)."""
        assert OBS_BAND_INDEX_INCIDENCE == 1

    def test_obs_bytes_per_pixel(self):
        """OBS uses float32 = 4 bytes per pixel."""
        assert OBS_BYTES_PER_PIXEL == 4

    def test_loc_band_index_longitude(self):
        """LOC Band 1 (0-indexed = 0) is longitude."""
        assert LOC_BAND_INDEX_LONGITUDE == 0

    def test_loc_band_index_latitude(self):
        """LOC Band 2 (0-indexed = 1) is latitude."""
        assert LOC_BAND_INDEX_LATITUDE == 1

    def test_loc_bytes_per_pixel(self):
        """LOC uses float32 = 4 bytes per pixel."""
        assert LOC_BYTES_PER_PIXEL == 4


class TestLongitudeNormalization:
    """
    ODE API requires positive east longitude in 0-360 range.
    Verify that Python's modulo operator handles all cases.
    """

    def test_negative_longitude_normalized(self):
        assert (-10.0) % 360 == 350.0

    def test_positive_longitude_unchanged(self):
        assert 23.47 % 360 == pytest.approx(23.47)

    def test_zero_longitude(self):
        assert 0.0 % 360 == 0.0

    def test_360_wraps_to_zero(self):
        assert 360.0 % 360 == 0.0

    def test_large_positive_longitude(self):
        assert 370.0 % 360 == 10.0

    def test_large_negative_longitude(self):
        assert (-370.0) % 360 == pytest.approx(350.0)


class TestSafeFloat:
    """Test the _safe_float utility function."""

    def test_valid_string(self):
        assert _safe_float("123.45") == 123.45

    def test_valid_int(self):
        assert _safe_float(42) == 42.0

    def test_none(self):
        assert _safe_float(None) == 0.0

    def test_empty_string(self):
        assert _safe_float("") == 0.0

    def test_invalid_string(self):
        assert _safe_float("not_a_number") == 0.0


class TestExtractObservationId:
    """
    Verify observation ID extraction from M3 product IDs.
    The observation ID is the timestamp portion before '_V##_XXX'.
    """

    def test_refimg_product(self):
        assert extract_observation_id("M3G20090107T130225_V01_RFL") == "M3G20090107T130225"

    def test_calimg_product(self):
        assert extract_observation_id("M3G20090107T130225_V01_RDN") == "M3G20090107T130225"

    def test_obs_product(self):
        assert extract_observation_id("M3G20090107T130225_V01_OBS") == "M3G20090107T130225"

    def test_target_mode_prefix(self):
        """M3T prefix (target mode) should work the same way."""
        assert extract_observation_id("M3T20090420T105458_V02_RFL") == "M3T20090420T105458"

    def test_different_version(self):
        """Different version numbers should not affect the observation ID."""
        v1 = extract_observation_id("M3G20090107T130225_V01_RFL")
        v3 = extract_observation_id("M3G20090107T130225_V03_RFL")
        assert v1 == v3

    def test_same_obs_different_products(self):
        """RFL, RDN, OBS from the same observation share the same ID."""
        rfl = extract_observation_id("M3G20090107T130225_V01_RFL")
        rdn = extract_observation_id("M3G20090107T130225_V01_RDN")
        obs = extract_observation_id("M3G20090107T130225_V01_OBS")
        assert rfl == rdn == obs

    def test_no_version_separator(self):
        """Fallback: return entire string if no '_V' found."""
        assert extract_observation_id("UNUSUAL_ID") == "UNUSUAL_ID"


class TestParseEnviHdr:
    """Test ENVI header file parsing."""

    SAMPLE_HDR = """\
ENVI
description = {M3 OBS geometry file}
samples = 304
lines = 4556
bands = 10
header offset = 0
file type = ENVI Standard
data type = 4
interleave = bsq
byte order = 1
"""

    def test_parse_samples(self):
        hdr = parse_envi_hdr(self.SAMPLE_HDR)
        assert hdr["samples"] == 304

    def test_parse_lines(self):
        hdr = parse_envi_hdr(self.SAMPLE_HDR)
        assert hdr["lines"] == 4556

    def test_parse_bands(self):
        hdr = parse_envi_hdr(self.SAMPLE_HDR)
        assert hdr["bands"] == 10

    def test_parse_data_type(self):
        hdr = parse_envi_hdr(self.SAMPLE_HDR)
        assert hdr["data_type"] == 4  # float32

    def test_parse_byte_order_big_endian(self):
        hdr = parse_envi_hdr(self.SAMPLE_HDR)
        assert hdr["byte_order"] == 1  # big-endian

    def test_parse_interleave(self):
        hdr = parse_envi_hdr(self.SAMPLE_HDR)
        assert hdr["interleave"] == "bsq"

    def test_parse_header_offset(self):
        hdr = parse_envi_hdr(self.SAMPLE_HDR)
        assert hdr["header_offset"] == 0

    def test_little_endian(self):
        """Verify byte_order = 0 (little-endian) is parsed correctly."""
        hdr_text = "ENVI\nsamples = 100\nlines = 200\nbands = 3\nbyte order = 0\n"
        hdr = parse_envi_hdr(hdr_text)
        assert hdr["byte_order"] == 0

    def test_nonzero_header_offset(self):
        hdr_text = "ENVI\nsamples = 50\nlines = 50\nbands = 1\nheader offset = 256\n"
        hdr = parse_envi_hdr(hdr_text)
        assert hdr["header_offset"] == 256

    def test_multiline_description(self):
        """Multi-line values in braces should not break parsing."""
        hdr_text = """\
ENVI
description = {This is a
multi-line description
of the file}
samples = 128
lines = 256
bands = 5
data type = 4
byte order = 1
interleave = bsq
"""
        hdr = parse_envi_hdr(hdr_text)
        assert hdr["samples"] == 128
        assert hdr["lines"] == 256

    def test_windows_line_endings(self):
        """Windows \\r\\n line endings should be handled."""
        hdr_text = "ENVI\r\nsamples = 64\r\nlines = 128\r\nbands = 2\r\nbyte order = 1\r\n"
        hdr = parse_envi_hdr(hdr_text)
        assert hdr["samples"] == 64
        assert hdr["lines"] == 128

    def test_defaults_for_missing_fields(self):
        """Missing fields should get sensible defaults."""
        hdr = parse_envi_hdr("ENVI\nsamples = 10\nlines = 20\n")
        assert hdr["bands"] == 0
        assert hdr["data_type"] == 4
        assert hdr["byte_order"] == 1
        assert hdr["header_offset"] == 0
        assert hdr["interleave"] == "bsq"


class TestBuildObsUrlMap:
    """Test building the observation-ID → OBS-URL mapping."""

    def test_calimg_with_obs_files(self):
        """CALIMG products include OBS files in their file list."""
        products = [
            {
                "product_id": "M3G20090107T130225_V01_RDN",
                "files": [
                    {"filename": "M3G20090107T130225_V01_RDN.IMG", "url": "http://x/RDN.IMG"},
                    {"filename": "M3G20090107T130225_V01_OBS.HDR", "url": "http://x/OBS.HDR"},
                    {"filename": "M3G20090107T130225_V01_OBS.IMG", "url": "http://x/OBS.IMG"},
                ],
            }
        ]
        obs_map = _build_obs_url_map(products)
        assert "M3G20090107T130225" in obs_map
        assert obs_map["M3G20090107T130225"]["hdr_url"] == "http://x/OBS.HDR"
        assert obs_map["M3G20090107T130225"]["img_url"] == "http://x/OBS.IMG"

    def test_refimg_without_obs_files(self):
        """REFIMG products do NOT include OBS files (only SUP)."""
        products = [
            {
                "product_id": "M3G20090107T130225_V01_RFL",
                "files": [
                    {"filename": "M3G20090107T130225_V01_RFL.IMG", "url": "http://x/RFL.IMG"},
                    {"filename": "M3G20090107T130225_V01_SUP.IMG", "url": "http://x/SUP.IMG"},
                ],
            }
        ]
        obs_map = _build_obs_url_map(products)
        assert len(obs_map) == 0  # No OBS files found

    def test_missing_hdr_excluded(self):
        """If OBS.IMG exists but OBS.HDR is missing, skip it."""
        products = [
            {
                "product_id": "M3G20090107T130225_V01_RDN",
                "files": [
                    {"filename": "M3G20090107T130225_V01_OBS.IMG", "url": "http://x/OBS.IMG"},
                ],
            }
        ]
        obs_map = _build_obs_url_map(products)
        assert len(obs_map) == 0

    def test_multiple_observations(self):
        """Multiple observations should each get their own entry."""
        products = [
            {
                "product_id": "M3G20090107T130225_V01_RDN",
                "files": [
                    {"filename": "M3G20090107T130225_V01_OBS.HDR", "url": "http://x/1_OBS.HDR"},
                    {"filename": "M3G20090107T130225_V01_OBS.IMG", "url": "http://x/1_OBS.IMG"},
                ],
            },
            {
                "product_id": "M3G20090203T175131_V01_RDN",
                "files": [
                    {"filename": "M3G20090203T175131_V01_OBS.HDR", "url": "http://x/2_OBS.HDR"},
                    {"filename": "M3G20090203T175131_V01_OBS.IMG", "url": "http://x/2_OBS.IMG"},
                ],
            },
        ]
        obs_map = _build_obs_url_map(products)
        assert len(obs_map) == 2
        assert "M3G20090107T130225" in obs_map
        assert "M3G20090203T175131" in obs_map


class TestBuildGeometryUrlMap:
    """Test building observation-ID → OBS+LOC URL mapping."""

    def test_calimg_with_obs_and_loc(self):
        """CALIMG products include both OBS and LOC files."""
        products = [
            {
                "product_id": "M3G20090107T130225_V01_RDN",
                "files": [
                    {"filename": "M3G20090107T130225_V01_OBS.HDR", "url": "http://x/OBS.HDR"},
                    {"filename": "M3G20090107T130225_V01_OBS.IMG", "url": "http://x/OBS.IMG"},
                    {"filename": "M3G20090107T130225_V01_LOC.HDR", "url": "http://x/LOC.HDR"},
                    {"filename": "M3G20090107T130225_V01_LOC.IMG", "url": "http://x/LOC.IMG"},
                ],
            }
        ]
        geo_map = _build_geometry_url_map(products)
        entry = geo_map["M3G20090107T130225"]
        assert entry["obs_hdr_url"] == "http://x/OBS.HDR"
        assert entry["obs_img_url"] == "http://x/OBS.IMG"
        assert entry["loc_hdr_url"] == "http://x/LOC.HDR"
        assert entry["loc_img_url"] == "http://x/LOC.IMG"

    def test_obs_only_no_loc(self):
        """If only OBS exists (no LOC), only OBS keys are present."""
        products = [
            {
                "product_id": "M3G20090107T130225_V01_RDN",
                "files": [
                    {"filename": "M3G20090107T130225_V01_OBS.HDR", "url": "http://x/OBS.HDR"},
                    {"filename": "M3G20090107T130225_V01_OBS.IMG", "url": "http://x/OBS.IMG"},
                ],
            }
        ]
        geo_map = _build_geometry_url_map(products)
        entry = geo_map["M3G20090107T130225"]
        assert "obs_hdr_url" in entry
        assert "loc_hdr_url" not in entry

    def test_refimg_no_geometry(self):
        """REFIMG products have SUP but no OBS/LOC."""
        products = [
            {
                "product_id": "M3G20090107T130225_V01_RFL",
                "files": [
                    {"filename": "M3G20090107T130225_V01_SUP.IMG", "url": "http://x/SUP.IMG"},
                ],
            }
        ]
        geo_map = _build_geometry_url_map(products)
        assert len(geo_map) == 0

    def test_multiple_products(self):
        """Multiple products should each get their own entry."""
        products = [
            {
                "product_id": "M3G20090107T130225_V01_RDN",
                "files": [
                    {"filename": "M3G20090107T130225_V01_OBS.HDR", "url": "http://x/1_OBS.HDR"},
                    {"filename": "M3G20090107T130225_V01_OBS.IMG", "url": "http://x/1_OBS.IMG"},
                    {"filename": "M3G20090107T130225_V01_LOC.HDR", "url": "http://x/1_LOC.HDR"},
                    {"filename": "M3G20090107T130225_V01_LOC.IMG", "url": "http://x/1_LOC.IMG"},
                ],
            },
            {
                "product_id": "M3G20090203T175131_V01_RDN",
                "files": [
                    {"filename": "M3G20090203T175131_V01_OBS.HDR", "url": "http://x/2_OBS.HDR"},
                    {"filename": "M3G20090203T175131_V01_OBS.IMG", "url": "http://x/2_OBS.IMG"},
                    {"filename": "M3G20090203T175131_V01_LOC.HDR", "url": "http://x/2_LOC.HDR"},
                    {"filename": "M3G20090203T175131_V01_LOC.IMG", "url": "http://x/2_LOC.IMG"},
                ],
            },
        ]
        geo_map = _build_geometry_url_map(products)
        assert len(geo_map) == 2
        assert "M3G20090107T130225" in geo_map
        assert "M3G20090203T175131" in geo_map


class TestParseProduct:
    """Test ODE product JSON parsing."""

    SAMPLE_PRODUCT = {
        "pdsid": "M3G20090417T161630_V03_RFL",
        "Center_latitude": "0.85",
        "Center_longitude": "23.50",
        "Minimum_latitude": "-0.50",
        "Maximum_latitude": "2.20",
        "Westernmost_longitude": "22.00",
        "Easternmost_longitude": "25.00",
        "Observation_time": "2009-04-17T16:16:30",
        "UTC_start_time": "2009-04-17T16:16:30.000",
        "UTC_stop_time": "2009-04-17T16:20:00.000",
        "Start_orbit_number": "1234",
        "Stop_orbit_number": "1234",
        "LabelURL": "https://example.com/M3G20090417T161630_V03_L2.LBL",
        "ProductURL": "https://ode.rsl.wustl.edu/moon/example",
        "External_url": "https://pds-imaging.jpl.nasa.gov/data/m3/example",
        "Footprint_geometry": "POLYGON((22.0 -0.5, 25.0 -0.5, 25.0 2.2, 22.0 2.2, 22.0 -0.5))",
        "Description": "M3 Level 2 reflectance product",
        "Product_files": {
            "Product_file": [
                {
                    "FileName": "M3G20090417T161630_V03_RFL.IMG",
                    "URL": "https://example.com/M3G20090417T161630_V03_RFL.IMG",
                    "KBytes": "1100000",
                    "Type": "Product",
                },
                {
                    "FileName": "M3G20090417T161630_V03_RFL.HDR",
                    "URL": "https://example.com/M3G20090417T161630_V03_RFL.HDR",
                    "KBytes": "5",
                    "Type": "Product",
                },
                {
                    "FileName": "M3G20090417T161630_V03_SUP.IMG",
                    "URL": "https://example.com/M3G20090417T161630_V03_SUP.IMG",
                    "KBytes": "42000",
                    "Type": "Product",
                },
            ]
        },
    }

    def test_parse_product_id(self):
        result = _parse_product(self.SAMPLE_PRODUCT)
        assert result["product_id"] == "M3G20090417T161630_V03_RFL"

    def test_parse_coordinates(self):
        result = _parse_product(self.SAMPLE_PRODUCT)
        assert result["center_lat"] == pytest.approx(0.85)
        assert result["center_lon"] == pytest.approx(23.50)
        assert result["min_lat"] == pytest.approx(-0.50)
        assert result["max_lat"] == pytest.approx(2.20)

    def test_parse_observation_time(self):
        result = _parse_product(self.SAMPLE_PRODUCT)
        assert result["observation_time"] == "2009-04-17T16:16:30"

    def test_parse_files(self):
        result = _parse_product(self.SAMPLE_PRODUCT)
        assert len(result["files"]) == 3

    def test_parse_file_details(self):
        result = _parse_product(self.SAMPLE_PRODUCT)
        rfl_file = result["files"][0]
        assert rfl_file["filename"] == "M3G20090417T161630_V03_RFL.IMG"
        assert rfl_file["size_kb"] == pytest.approx(1100000)
        assert "example.com" in rfl_file["url"]

    def test_parse_footprint(self):
        result = _parse_product(self.SAMPLE_PRODUCT)
        assert "POLYGON" in result["footprint_wkt"]

    def test_empty_pdsid_returns_none(self):
        bad_product = {"pdsid": "", "Center_latitude": "1.0"}
        result = _parse_product(bad_product)
        assert result is None

    def test_missing_pdsid_returns_none(self):
        bad_product = {"Center_latitude": "1.0"}
        result = _parse_product(bad_product)
        assert result is None


class TestParseProductFiles:
    """Test ODE file list parsing, including edge cases."""

    def test_multiple_files(self):
        product = {
            "Product_files": {
                "Product_file": [
                    {"FileName": "a.IMG", "URL": "http://example.com/a.IMG",
                     "KBytes": "100", "Type": "Product"},
                    {"FileName": "a.LBL", "URL": "http://example.com/a.LBL",
                     "KBytes": "1", "Type": "Product"},
                ]
            }
        }
        files = _parse_product_files(product)
        assert len(files) == 2
        assert files[0]["filename"] == "a.IMG"

    def test_single_file_dict(self):
        product = {
            "Product_files": {
                "Product_file": {
                    "FileName": "only.IMG",
                    "URL": "http://example.com/only.IMG",
                    "KBytes": "50",
                    "Type": "Product",
                }
            }
        }
        files = _parse_product_files(product)
        assert len(files) == 1
        assert files[0]["filename"] == "only.IMG"

    def test_no_product_files(self):
        product = {}
        files = _parse_product_files(product)
        assert files == []

    def test_empty_product_file_list(self):
        product = {"Product_files": {"Product_file": []}}
        files = _parse_product_files(product)
        assert files == []


class TestSaveResultsJson:
    """Test JSON export functionality."""

    def test_save_and_load(self):
        products = [
            {"product_id": "TEST_001", "center_lat": 0.67, "files": []},
        ]
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            tmppath = f.name

        try:
            save_results_json(products, tmppath)
            with open(tmppath, "r") as f:
                loaded = json.load(f)
            assert len(loaded) == 1
            assert loaded[0]["product_id"] == "TEST_001"
        finally:
            os.unlink(tmppath)


# =============================================================================
# Integration Tests — Online (require network access to ODE API)
# =============================================================================

class TestIntegrationODEAPI:
    """
    Live integration tests against the PDS ODE REST API.

    These tests make real HTTP requests to the ODE server.
    Skip with: pytest -k "not integration"
    """

    # Apollo 11 landing site coordinates (Tranquility Base)
    # Latitude:  0.6875°N
    # Longitude: 23.4731°E
    APOLLO11_LAT = 0.6875
    APOLLO11_LON = 23.4731

    @pytest.fixture
    def apollo11_bbox(self):
        """Return a bounding box around the Apollo 11 landing site."""
        return {
            "minlat": self.APOLLO11_LAT - 1.0,   # -0.3125
            "maxlat": self.APOLLO11_LAT + 1.0,   #  1.6875
            "westlon": self.APOLLO11_LON - 1.5,   #  21.9731
            "eastlon": self.APOLLO11_LON + 1.5,   #  24.9731
        }

    @pytest.mark.integration
    def test_ode_api_reachable(self):
        """Verify the ODE REST API endpoint is accessible."""
        resp = requests.get(ODE_API_URL, params={"query": "iipt", "output": "JSON",
                                                   "target": "moon", "ihid": "CH1-ORB"},
                            timeout=30)
        assert resp.status_code == 200
        data = resp.json()
        assert "ODEResults" in data

    @pytest.mark.integration
    def test_m3_instrument_recognized(self):
        """Verify that CH1-ORB/M3 is a valid instrument combination in ODE."""
        resp = requests.get(ODE_API_URL, params={
            "query": "iipt", "output": "JSON",
            "target": "moon", "ihid": "CH1-ORB", "iid": "M3",
        }, timeout=30)
        data = resp.json()
        ode_root = data.get("ODEResults", {})
        assert "Error" not in ode_root, f"ODE error: {ode_root.get('Error')}"

    @pytest.mark.integration
    def test_search_apollo11_refimg(self, apollo11_bbox):
        """Search for M3 REFIMG products covering the Apollo 11 landing site."""
        products = search_m3_products(
            product_type="REFIMG",
            limit=10,
            **apollo11_bbox,
        )

        assert len(products) > 0, (
            "No M3 REFIMG products found near Apollo 11 site."
        )

        first = products[0]
        assert first["product_id"], "Product ID should not be empty"
        assert first["center_lat"] != 0.0, "Center latitude should be populated"
        assert first["observation_time"], "Observation time should be populated"

    @pytest.mark.integration
    def test_search_apollo11_calimg(self, apollo11_bbox):
        """Search for calibrated (L1B) products near Apollo 11."""
        products = search_m3_products(
            product_type="CALIMG",
            limit=5,
            **apollo11_bbox,
        )
        assert len(products) > 0, "No M3 CALIMG products found near Apollo 11"

    @pytest.mark.integration
    def test_calimg_products_have_obs_files(self, apollo11_bbox):
        """CALIMG products should include OBS geometry files."""
        products = search_m3_products(
            product_type="CALIMG",
            limit=3,
            **apollo11_bbox,
        )
        assert len(products) > 0

        obs_map = _build_obs_url_map(products)
        assert len(obs_map) > 0, (
            "No OBS files found in CALIMG products. "
            "Expected OBS.HDR and OBS.IMG in file lists."
        )

    @pytest.mark.integration
    def test_calimg_products_have_loc_files(self, apollo11_bbox):
        """CALIMG products should include LOC geolocation files."""
        products = search_m3_products(
            product_type="CALIMG",
            limit=3,
            **apollo11_bbox,
        )
        assert len(products) > 0

        geo_map = _build_geometry_url_map(products)
        n_loc = sum(1 for v in geo_map.values() if "loc_hdr_url" in v)
        assert n_loc > 0, (
            "No LOC files found in CALIMG products. "
            "Expected LOC.HDR and LOC.IMG in file lists."
        )

    @pytest.mark.integration
    def test_search_results_have_files(self, apollo11_bbox):
        """Each product should have at least one downloadable file."""
        products = search_m3_products(
            product_type="REFIMG",
            limit=3,
            **apollo11_bbox,
        )
        assert len(products) > 0

        for p in products:
            assert len(p["files"]) > 0, (
                f"Product {p['product_id']} has no files"
            )
            for f in p["files"]:
                assert f["url"], f"File {f['filename']} has no URL"

    @pytest.mark.integration
    def test_file_urls_are_accessible(self, apollo11_bbox):
        """Verify that at least one file URL is accessible (HTTP HEAD)."""
        products = search_m3_products(
            product_type="REFIMG",
            limit=1,
            **apollo11_bbox,
        )
        assert len(products) > 0

        product = products[0]
        small_file = None
        for f in product["files"]:
            if f["filename"].endswith((".LBL", ".HDR", ".KML")):
                small_file = f
                break

        if small_file is None and product["files"]:
            small_file = product["files"][0]

        if small_file and small_file["url"]:
            resp = requests.head(small_file["url"], timeout=30, allow_redirects=True)
            assert resp.status_code in (200, 301, 302), (
                f"File URL not accessible: {small_file['url']} → HTTP {resp.status_code}"
            )

    @pytest.mark.integration
    def test_download_small_file(self, apollo11_bbox):
        """Download a small LBL file to verify the download pipeline."""
        products = search_m3_products(
            product_type="REFIMG",
            limit=1,
            **apollo11_bbox,
        )
        assert len(products) > 0

        with tempfile.TemporaryDirectory() as tmpdir:
            downloaded = download_products(
                products[:1],
                output_dir=tmpdir,
                max_download=1,
                file_filter=".LBL",
            )

            assert len(downloaded) > 0, "No files were downloaded"
            for path in downloaded:
                size = os.path.getsize(path)
                assert size > 0, f"Downloaded file {path} is empty"

    @pytest.mark.integration
    def test_incidence_filter_calimg(self, apollo11_bbox):
        """
        Integration test: filter CALIMG products by ROI-specific incidence angle.
        Uses LOC file to identify ROI pixels, then reads OBS Band 2 for those pixels.
        """
        products = search_m3_products(
            product_type="CALIMG",
            limit=3,
            **apollo11_bbox,
        )
        assert len(products) > 0

        # Use a wide range to ensure at least one product passes
        filtered = filter_by_incidence_angle(
            products,
            min_incidence=0.0,
            max_incidence=90.0,
            bbox=apollo11_bbox,
            product_type="CALIMG",
        )

        # At least one should pass with this wide range
        assert len(filtered) > 0, "No products passed 0°–90° incidence filter"

        # Verify incidence angle was computed and is physically reasonable
        for p in filtered:
            assert "mean_incidence_angle" in p, (
                f"Product {p['product_id']} missing mean_incidence_angle"
            )
            angle = p["mean_incidence_angle"]
            assert 0.0 < angle < 90.0, (
                f"Product {p['product_id']}: incidence angle {angle}° "
                f"is outside physically expected range"
            )

            # ROI-specific filtering should provide std and pixel count
            if p.get("incidence_method") == "roi":
                assert "incidence_std" in p, "ROI method should provide std"
                assert "roi_pixels" in p, "ROI method should provide pixel count"
                assert p["roi_pixels"] > 0, "ROI must contain at least one pixel"

    @pytest.mark.integration
    def test_incidence_filter_refimg_cross_reference(self, apollo11_bbox):
        """
        Integration test: filter REFIMG products by incidence angle.
        Since REFIMG has no OBS files, this tests the CALIMG cross-reference
        logic — the script searches CALIMG products to find matching OBS data.
        """
        products = search_m3_products(
            product_type="REFIMG",
            limit=3,
            **apollo11_bbox,
        )
        assert len(products) > 0

        filtered = filter_by_incidence_angle(
            products,
            min_incidence=0.0,
            max_incidence=90.0,
            bbox=apollo11_bbox,
            product_type="REFIMG",
        )

        # Some REFIMG products should have matching CALIMG observations
        # (not guaranteed for all, but at least one in this area)
        if len(filtered) > 0:
            for p in filtered:
                assert "mean_incidence_angle" in p
                assert 0.0 < p["mean_incidence_angle"] < 90.0

    @pytest.mark.integration
    def test_narrow_incidence_filter_excludes(self, apollo11_bbox):
        """
        A very narrow incidence range should exclude at least some products.
        Tests that filtering actually rejects non-matching products.
        """
        products = search_m3_products(
            product_type="CALIMG",
            limit=5,
            **apollo11_bbox,
        )
        if len(products) < 2:
            pytest.skip("Need at least 2 products to test exclusion")

        # Use a very narrow range that's unlikely to match all products
        filtered = filter_by_incidence_angle(
            products,
            min_incidence=44.0,
            max_incidence=46.0,
            bbox=apollo11_bbox,
            product_type="CALIMG",
        )

        # At least one product should be excluded by such a narrow range
        assert len(filtered) < len(products), (
            f"Expected narrow filter to exclude some products, "
            f"but all {len(products)} passed"
        )


# =============================================================================
# Run as script — Quick demo with Apollo 11 coordinates
# =============================================================================

if __name__ == "__main__":
    print("=" * 70)
    print(" M3 Search Script — Apollo 11 Landing Site Demo")
    print("=" * 70)
    print()
    print("Apollo 11 Tranquility Base: 0.6875°N, 23.4731°E")
    print("Searching M3 REFIMG products in ±1° lat, ±1.5° lon box...")
    print()

    products = search_m3_products(
        minlat=-0.31,
        maxlat=1.69,
        westlon=21.97,
        eastlon=24.97,
        product_type="REFIMG",
        limit=20,
    )

    display_results(products, show_files=True)

    if products:
        print(f"\nTo download these products, run:")
        print(f"  python m3_search.py --minlat -0.31 --maxlat 1.69 "
              f"--westlon 21.97 --eastlon 24.97 --download --max-download 1")
