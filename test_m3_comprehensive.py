#!/usr/bin/env python3
"""
test_m3_comprehensive.py — Exhaustive argument-combination tests
================================================================

Tests every reasonable combination of CLI arguments to m3_search.py,
verifying that the script handles all edge cases gracefully.

Each download test verifies the result and cleans up afterwards.

Estimated runtime: ~10–12 minutes (real ODE API + OBS downloads).

Run:
    python -m pytest test_m3_comprehensive.py -v --tb=short

Run a single group:
    python -m pytest test_m3_comprehensive.py -v -k "GroupA"
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest
import requests

from m3_search import (
    ODE_API_URL,
    PRODUCT_TYPES_WITH_OBS,
    _build_obs_url_map,
    download_products,
    extract_observation_id,
    filter_by_incidence_angle,
    parse_envi_hdr,
    save_results_json,
    search_m3_products,
)

# ─── Shared fixtures ────────────────────────────────────────────────

# Apollo 11 Tranquility Base: 0.6875°N, 23.4731°E
APOLLO11 = {"minlat": -0.31, "maxlat": 1.69, "westlon": 21.97, "eastlon": 24.97}

# Helper to run the CLI and capture output
SCRIPT = os.path.join(os.path.dirname(__file__), "m3_search.py")


def run_cli(*extra_args, timeout=180):
    """Run m3_search.py with the given arguments and return (returncode, stdout, stderr)."""
    cmd = [
        sys.executable, SCRIPT,
        "--minlat", str(APOLLO11["minlat"]),
        "--maxlat", str(APOLLO11["maxlat"]),
        "--westlon", str(APOLLO11["westlon"]),
        "--eastlon", str(APOLLO11["eastlon"]),
        *extra_args,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return result.returncode, result.stdout, result.stderr


def run_cli_custom_bbox(minlat, maxlat, westlon, eastlon, *extra_args, timeout=180):
    """Run m3_search.py with a custom bounding box."""
    cmd = [
        sys.executable, SCRIPT,
        "--minlat", str(minlat),
        "--maxlat", str(maxlat),
        "--westlon", str(westlon),
        "--eastlon", str(eastlon),
        *extra_args,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return result.returncode, result.stdout, result.stderr


# ════════════════════════════════════════════════════════════════════
# Group A: Coordinate edge cases
# ════════════════════════════════════════════════════════════════════

class TestGroupA_CoordinateEdgeCases:
    """Test various coordinate inputs including edge cases."""

    def test_A1_normal_coordinates(self):
        """Standard Apollo 11 coordinates should return results."""
        rc, out, err = run_cli()
        assert rc == 0
        assert "product(s) found" in out or "ODE returned" in out

    def test_A2_negative_longitude(self):
        """Negative longitude should be normalized to 0-360 range.
        -10° → 350°.  Search in a region that may have M3 data."""
        rc, out, err = run_cli_custom_bbox(
            -10.0, 10.0, -10.0, 10.0,
            "--product-type", "REFIMG", "--limit", "3",
        )
        assert rc == 0
        # Verify longitude was normalized (should show 350.00 in output)
        assert "350.00" in out

    def test_A3_large_positive_longitude(self):
        """Longitude 370° should normalize to 10°."""
        rc, out, err = run_cli_custom_bbox(
            0.0, 5.0, 370.0, 380.0,
            "--limit", "3",
        )
        assert rc == 0
        assert "10.00" in out  # 370 % 360 = 10
        assert "20.00" in out  # 380 % 360 = 20

    def test_A4_longitude_wrapping_across_zero(self):
        """Bounding box crossing 0°/360° meridian: westlon=350, eastlon=10.
        ODE API should handle this correctly."""
        rc, out, err = run_cli_custom_bbox(
            -5.0, 5.0, 350.0, 10.0,
            "--limit", "5",
        )
        assert rc == 0
        # Should not error — may or may not have results

    def test_A5_no_m3_coverage_area(self):
        """An extremely small region in the farside should return 0 products gracefully."""
        rc, out, err = run_cli_custom_bbox(
            89.5, 89.9, 100.0, 100.1,
            "--limit", "5",
        )
        assert rc == 0
        # Should either find 0 products or a small number — no crash
        assert "ODE returned" in out

    def test_A6_polar_region(self):
        """Search near the south pole. M3 should have some coverage."""
        rc, out, err = run_cli_custom_bbox(
            -90.0, -85.0, 0.0, 360.0,
            "--limit", "5",
        )
        assert rc == 0
        assert "ODE returned" in out

    def test_A7_full_longitude_range(self):
        """Search the full 0-360 longitude range for a narrow lat band."""
        rc, out, err = run_cli_custom_bbox(
            0.0, 1.0, 0.0, 360.0,
            "--limit", "5",
        )
        assert rc == 0
        assert "ODE returned" in out


# ════════════════════════════════════════════════════════════════════
# Group B: Product type variations
# ════════════════════════════════════════════════════════════════════

class TestGroupB_ProductTypes:
    """Test each of the 5 M3 product types."""

    def test_B1_REFIMG(self):
        """Default product type: REFIMG (Level 2 reflectance)."""
        rc, out, err = run_cli("--product-type", "REFIMG", "--limit", "3")
        assert rc == 0
        assert "REFIMG" in out

    def test_B2_CALIMG(self):
        """CALIMG: calibrated radiance (Level 1B)."""
        rc, out, err = run_cli("--product-type", "CALIMG", "--limit", "3")
        assert rc == 0
        assert "CALIMG" in out

    def test_B3_CALIV2(self):
        """CALIV2: calibrated radiance version 2."""
        rc, out, err = run_cli("--product-type", "CALIV2", "--limit", "3")
        assert rc == 0
        assert "CALIV2" in out

    def test_B4_CALIV3(self):
        """CALIV3: calibrated radiance version 3."""
        rc, out, err = run_cli("--product-type", "CALIV3", "--limit", "3")
        assert rc == 0
        assert "CALIV3" in out

    def test_B5_RAWIMG(self):
        """RAWIMG: raw image (Level 0)."""
        rc, out, err = run_cli("--product-type", "RAWIMG", "--limit", "3")
        assert rc == 0
        assert "RAWIMG" in out


# ════════════════════════════════════════════════════════════════════
# Group C: Incidence angle filtering combinations
# ════════════════════════════════════════════════════════════════════

class TestGroupC_IncidenceFiltering:
    """Test all combinations of incidence angle filtering arguments."""

    def test_C1_min_incidence_only(self):
        """Only --min-incidence specified → max defaults to 90°."""
        products = search_m3_products(
            product_type="CALIMG", limit=2, **APOLLO11,
        )
        if not products:
            pytest.skip("No CALIMG products found")

        filtered = filter_by_incidence_angle(
            products, min_incidence=10.0, max_incidence=90.0,
            bbox=APOLLO11, product_type="CALIMG",
        )
        # With min=10, max=90 (default), most products should pass
        for p in filtered:
            assert p["mean_incidence_angle"] >= 10.0

    def test_C2_max_incidence_only(self):
        """Only --max-incidence specified → min defaults to 0°."""
        products = search_m3_products(
            product_type="CALIMG", limit=2, **APOLLO11,
        )
        if not products:
            pytest.skip("No CALIMG products found")

        filtered = filter_by_incidence_angle(
            products, min_incidence=0.0, max_incidence=80.0,
            bbox=APOLLO11, product_type="CALIMG",
        )
        for p in filtered:
            assert p["mean_incidence_angle"] <= 80.0

    def test_C3_both_incidence_bounds(self):
        """Both --min-incidence and --max-incidence specified."""
        products = search_m3_products(
            product_type="CALIMG", limit=2, **APOLLO11,
        )
        if not products:
            pytest.skip("No CALIMG products found")

        filtered = filter_by_incidence_angle(
            products, min_incidence=20.0, max_incidence=70.0,
            bbox=APOLLO11, product_type="CALIMG",
        )
        for p in filtered:
            assert 20.0 <= p["mean_incidence_angle"] <= 70.0

    def test_C4_very_narrow_range_excludes(self):
        """An impossibly narrow range (1°–2°) should exclude everything."""
        products = search_m3_products(
            product_type="CALIMG", limit=2, **APOLLO11,
        )
        if not products:
            pytest.skip("No CALIMG products found")

        filtered = filter_by_incidence_angle(
            products, min_incidence=1.0, max_incidence=2.0,
            bbox=APOLLO11, product_type="CALIMG",
        )
        # Very unlikely any product has mean incidence between 1°–2°
        assert len(filtered) == 0

    def test_C5_very_wide_range_passes_all(self):
        """Full range 0°–90° should pass everything."""
        products = search_m3_products(
            product_type="CALIMG", limit=2, **APOLLO11,
        )
        if not products:
            pytest.skip("No CALIMG products found")

        filtered = filter_by_incidence_angle(
            products, min_incidence=0.0, max_incidence=90.0,
            bbox=APOLLO11, product_type="CALIMG",
        )
        # All products with valid OBS should pass
        assert len(filtered) > 0

    def test_C6_REFIMG_cross_reference(self):
        """REFIMG + incidence filter triggers CALIMG cross-reference search."""
        rc, out, err = run_cli(
            "--product-type", "REFIMG",
            "--min-incidence", "0",
            "--max-incidence", "90",
            "--limit", "3",
        )
        assert rc == 0
        # Should see the cross-reference message
        assert "do not include OBS" in out or "CALIMG" in out

    def test_C7_incidence_filter_via_cli(self):
        """CLI: both flags produce filtered output."""
        rc, out, err = run_cli(
            "--product-type", "CALIMG",
            "--min-incidence", "30",
            "--max-incidence", "60",
            "--limit", "3",
            timeout=600,
        )
        assert rc == 0
        assert "Incidence angle filtering" in out


# ════════════════════════════════════════════════════════════════════
# Group D: Download + file-filter combinations
# ════════════════════════════════════════════════════════════════════

class TestGroupD_DownloadCombinations:
    """Test download with various file filters and options.
    Each test cleans up downloaded files afterwards."""

    def test_D1_download_LBL(self):
        """Download only .LBL label files."""
        with tempfile.TemporaryDirectory() as tmpdir:
            rc, out, err = run_cli(
                "--download", "--max-download", "1",
                "--file-filter", ".LBL",
                "--output-dir", tmpdir,
                "--limit", "3",
            )
            assert rc == 0
            assert "[OK]" in out or "[SKIP]" in out

            # Verify at least one LBL file was downloaded
            lbl_files = _find_files(tmpdir, ".LBL")
            assert len(lbl_files) > 0, "No .LBL files downloaded"
            for f in lbl_files:
                assert os.path.getsize(f) > 0, f"Empty file: {f}"

    def test_D2_download_JPG(self):
        """Download only .JPG browse images.
        Note: Browse JPGs are only available in CALIMG products, not REFIMG."""
        with tempfile.TemporaryDirectory() as tmpdir:
            rc, out, err = run_cli(
                "--product-type", "CALIMG",
                "--download", "--max-download", "1",
                "--file-filter", ".JPG",
                "--output-dir", tmpdir,
                "--limit", "3",
            )
            assert rc == 0

            jpg_files = _find_files(tmpdir, ".JPG")
            assert len(jpg_files) > 0, "No .JPG files downloaded"
            for f in jpg_files:
                size = os.path.getsize(f)
                assert size > 1000, f"JPG file too small ({size}B): {f}"

    def test_D3_download_HDR(self):
        """Download only .HDR ENVI header files."""
        with tempfile.TemporaryDirectory() as tmpdir:
            rc, out, err = run_cli(
                "--download", "--max-download", "1",
                "--file-filter", ".HDR",
                "--output-dir", tmpdir,
                "--limit", "3",
            )
            assert rc == 0

            hdr_files = _find_files(tmpdir, ".HDR")
            # REFIMG products may or may not have HDR
            # Just verify no crash and any found files are non-empty
            for f in hdr_files:
                assert os.path.getsize(f) > 0, f"Empty file: {f}"

    def test_D4_download_KML(self):
        """Download .KML footprint files."""
        with tempfile.TemporaryDirectory() as tmpdir:
            rc, out, err = run_cli(
                "--download", "--max-download", "1",
                "--file-filter", ".KML",
                "--output-dir", tmpdir,
                "--limit", "3",
            )
            assert rc == 0

            kml_files = _find_files(tmpdir, ".KML")
            for f in kml_files:
                assert os.path.getsize(f) > 0

    def test_D5_max_download_zero_means_all(self):
        """--max-download 0 (default) means download all products.
        Use a tight filter to avoid huge downloads."""
        with tempfile.TemporaryDirectory() as tmpdir:
            rc, out, err = run_cli(
                "--download", "--max-download", "0",
                "--file-filter", ".KML",
                "--output-dir", tmpdir,
                "--limit", "2",
            )
            assert rc == 0

    def test_D6_custom_output_dir_nested(self):
        """Custom output directory with nested path should be auto-created."""
        with tempfile.TemporaryDirectory() as tmpdir:
            nested = os.path.join(tmpdir, "level1", "level2", "m3_output")
            rc, out, err = run_cli(
                "--download", "--max-download", "1",
                "--file-filter", ".LBL",
                "--output-dir", nested,
                "--limit", "3",
            )
            assert rc == 0
            assert os.path.isdir(nested), "Nested output dir was not created"


# ════════════════════════════════════════════════════════════════════
# Group E: Output option combinations
# ════════════════════════════════════════════════════════════════════

class TestGroupE_OutputOptions:
    """Test display and output formatting options."""

    def test_E1_show_files(self):
        """--show-files should list individual files per product."""
        rc, out, err = run_cli("--show-files", "--limit", "3")
        assert rc == 0
        # File listings are indented with →
        if "product(s) found" in out:
            assert "→" in out, "--show-files did not produce file listings"

    def test_E2_save_json(self):
        """--save-json should create a valid JSON file."""
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            jsonpath = f.name
        try:
            rc, out, err = run_cli("--save-json", jsonpath, "--limit", "3")
            assert rc == 0
            assert os.path.exists(jsonpath)

            with open(jsonpath) as f:
                data = json.load(f)
            assert isinstance(data, list)
            if len(data) > 0:
                assert "product_id" in data[0]
                assert "files" in data[0]
        finally:
            os.unlink(jsonpath)

    def test_E3_show_files_and_save_json(self):
        """Both --show-files and --save-json together."""
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            jsonpath = f.name
        try:
            rc, out, err = run_cli(
                "--show-files", "--save-json", jsonpath, "--limit", "3",
            )
            assert rc == 0
            # Verify both outputs
            if "product(s) found" in out:
                assert "→" in out
            assert os.path.exists(jsonpath)
            with open(jsonpath) as f:
                data = json.load(f)
            assert isinstance(data, list)
        finally:
            os.unlink(jsonpath)

    def test_E4_default_display(self):
        """No display options — should show basic product info."""
        rc, out, err = run_cli("--limit", "3")
        assert rc == 0
        if "product(s) found" in out:
            assert "Center" in out
            assert "Obs. time" in out


# ════════════════════════════════════════════════════════════════════
# Group F: Limit variations
# ════════════════════════════════════════════════════════════════════

class TestGroupF_LimitVariations:
    """Test the --limit parameter edge cases."""

    def test_F1_limit_1(self):
        """--limit 1 should return at most 1 product."""
        products = search_m3_products(
            product_type="REFIMG", limit=1, **APOLLO11,
        )
        assert len(products) <= 1

    def test_F2_limit_0(self):
        """--limit 0 — ODE API behavior may return 0 or default.
        Script should not crash."""
        rc, out, err = run_cli("--limit", "0")
        assert rc == 0

    def test_F3_limit_large(self):
        """Large --limit should work fine."""
        rc, out, err = run_cli("--limit", "9999")
        assert rc == 0
        assert "ODE returned" in out


# ════════════════════════════════════════════════════════════════════
# Group G: Combined / full-pipeline scenarios
# ════════════════════════════════════════════════════════════════════

class TestGroupG_CombinedScenarios:
    """Test realistic combined argument scenarios."""

    def test_G1_full_pipeline_calimg(self):
        """Full pipeline: CALIMG + incidence filter + show-files + save-json + download.
        This is the most complex scenario — all features combined."""
        with tempfile.TemporaryDirectory() as tmpdir:
            jsonpath = os.path.join(tmpdir, "results.json")
            rc, out, err = run_cli(
                "--product-type", "CALIMG",
                "--min-incidence", "20",
                "--max-incidence", "70",
                "--show-files",
                "--save-json", jsonpath,
                "--download", "--max-download", "1",
                "--file-filter", ".LBL",
                "--output-dir", tmpdir,
                "--limit", "3",
                timeout=600,
            )
            assert rc == 0
            assert "Incidence angle filtering" in out

            # Verify JSON was saved
            if os.path.exists(jsonpath):
                with open(jsonpath) as f:
                    data = json.load(f)
                assert isinstance(data, list)

                # If products passed the filter, verify downloads
                if len(data) > 0:
                    assert "mean_incidence_angle" in data[0]
                    lbl_files = _find_files(tmpdir, ".LBL")
                    assert len(lbl_files) > 0

    def test_G2_full_pipeline_refimg_cross_ref(self):
        """REFIMG + incidence filter (triggers CALIMG cross-reference) + download."""
        with tempfile.TemporaryDirectory() as tmpdir:
            jsonpath = os.path.join(tmpdir, "results.json")
            rc, out, err = run_cli(
                "--product-type", "REFIMG",
                "--min-incidence", "0",
                "--max-incidence", "90",
                "--save-json", jsonpath,
                "--download", "--max-download", "1",
                "--file-filter", ".LBL",
                "--output-dir", tmpdir,
                "--limit", "3",
            )
            assert rc == 0

            if os.path.exists(jsonpath):
                with open(jsonpath) as f:
                    data = json.load(f)
                assert isinstance(data, list)

    def test_G3_minimal_args(self):
        """Minimum required args only — should work with all defaults."""
        rc, out, err = run_cli()
        assert rc == 0
        assert "ODE returned" in out

    def test_G4_download_then_skip_existing(self):
        """Download once, then run again — should SKIP already-downloaded files."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # First download
            rc1, out1, err1 = run_cli(
                "--download", "--max-download", "1",
                "--file-filter", ".LBL",
                "--output-dir", tmpdir,
                "--limit", "3",
            )
            assert rc1 == 0
            assert "[OK]" in out1 or "[SKIP]" in out1

            # Second download — should skip
            rc2, out2, err2 = run_cli(
                "--download", "--max-download", "1",
                "--file-filter", ".LBL",
                "--output-dir", tmpdir,
                "--limit", "3",
            )
            assert rc2 == 0
            assert "[SKIP]" in out2, "Expected SKIP for already-downloaded files"


# ════════════════════════════════════════════════════════════════════
# Group H: Error handling / robustness
# ════════════════════════════════════════════════════════════════════

class TestGroupH_ErrorHandling:
    """Test that errors are handled gracefully without crashes."""

    def test_H1_missing_required_args(self):
        """Missing required arguments should produce argparse error."""
        result = subprocess.run(
            [sys.executable, SCRIPT],
            capture_output=True, text=True, timeout=10,
        )
        assert result.returncode != 0
        assert "required" in result.stderr.lower() or "error" in result.stderr.lower()

    def test_H2_invalid_product_type(self):
        """Invalid product type should be rejected by argparse."""
        result = subprocess.run(
            [sys.executable, SCRIPT,
             "--minlat", "0", "--maxlat", "1",
             "--westlon", "22", "--eastlon", "24",
             "--product-type", "INVALID"],
            capture_output=True, text=True, timeout=10,
        )
        assert result.returncode != 0
        assert "invalid choice" in result.stderr.lower()

    def test_H3_non_numeric_lat(self):
        """Non-numeric latitude should be rejected by argparse."""
        result = subprocess.run(
            [sys.executable, SCRIPT,
             "--minlat", "abc", "--maxlat", "1",
             "--westlon", "22", "--eastlon", "24"],
            capture_output=True, text=True, timeout=10,
        )
        assert result.returncode != 0

    def test_H4_download_no_results_area(self):
        """--download in an area with no products should not crash."""
        rc, out, err = run_cli_custom_bbox(
            89.5, 89.9, 100.0, 100.1,
            "--download", "--file-filter", ".LBL",
            "--output-dir", tempfile.mkdtemp(),
            "--limit", "3",
        )
        assert rc == 0
        # No crash even with no results

    def test_H5_save_json_empty_results(self):
        """--save-json with 0 results should create a valid empty JSON array.
        Use RAWIMG in a tiny polar region — least likely to have coverage."""
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            jsonpath = f.name
        try:
            rc, out, err = run_cli_custom_bbox(
                89.99, 90.0, 179.99, 180.0,
                "--product-type", "RAWIMG",
                "--save-json", jsonpath,
                "--limit", "1",
            )
            assert rc == 0
            with open(jsonpath) as f:
                data = json.load(f)
            # Whether 0 or more results, JSON must be a valid list
            assert isinstance(data, list)
            for item in data:
                assert "product_id" in item
        finally:
            os.unlink(jsonpath)


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════

def _find_files(directory: str, extension: str) -> list[str]:
    """Recursively find all files with the given extension in directory."""
    found = []
    for root, dirs, files in os.walk(directory):
        for f in files:
            if f.upper().endswith(extension.upper()):
                found.append(os.path.join(root, f))
    return found
