#!/usr/bin/env python3
"""
test_m3_simple.py — Tests for the simplified M3 search script.

Run all tests:
    python -m pytest test_m3_simple.py -v

Run only offline tests:
    python -m pytest test_m3_simple.py -v -k "not integration"
"""

import json
import os
import subprocess
import sys
import tempfile

import pytest
import requests

from m3_simple import (ODE_URL, IHID, IID, PRODUCT_TYPES, ORBIT_ALTITUDE_CHANGE,
                       search, display, download, _parse_mode)

SCRIPT = os.path.join(os.path.dirname(__file__), "m3_simple.py")

# Apollo 11 landing site bounding box
APOLLO11 = {"minlat": -0.31, "maxlat": 1.69, "westlon": 21.97, "eastlon": 24.97}


# ── Offline unit tests ──────────────────────────────────────────────

class TestConstants:
    def test_ode_url(self):
        assert "oderest.rsl.wustl.edu" in ODE_URL

    def test_instrument_ids(self):
        assert IHID == "CH1-ORB"
        assert IID == "M3"

    def test_product_types(self):
        assert "REFIMG" in PRODUCT_TYPES
        assert "CALIMG" in PRODUCT_TYPES
        assert len(PRODUCT_TYPES) == 5


class TestLongitudeNormalization:
    def test_negative(self):
        assert (-10.0) % 360 == 350.0

    def test_positive(self):
        assert 23.0 % 360 == 23.0

    def test_wrap(self):
        assert 370.0 % 360 == 10.0


class TestParseMode:
    def test_global_low_orbit(self):
        mode, res, res_m = _parse_mode("M3G20090101T000000", "1000")
        assert mode == "Global"
        assert res == "~140 m/px"
        assert res_m == 140

    def test_global_high_orbit(self):
        mode, res, res_m = _parse_mode("M3G20090601T000000", "4000")
        assert mode == "Global"
        assert res == "~280 m/px"
        assert res_m == 280

    def test_global_at_boundary(self):
        mode, res, res_m = _parse_mode("M3G20090501T000000", str(ORBIT_ALTITUDE_CHANGE))
        assert mode == "Global"
        assert res == "~280 m/px"
        assert res_m == 280

    def test_target_low_orbit(self):
        mode, res, res_m = _parse_mode("M3T20090101T000000", "500")
        assert mode == "Target"
        assert res == "~70 m/px"
        assert res_m == 70

    def test_target_high_orbit(self):
        mode, res, res_m = _parse_mode("M3T20090601T000000", "4000")
        assert mode == "Target"
        assert res == "~140 m/px"
        assert res_m == 140

    def test_unknown_prefix(self):
        mode, res, res_m = _parse_mode("M3X20090101T000000", "100")
        assert mode == "Unknown"
        assert res_m == 0

    def test_empty_orbit(self):
        mode, res, res_m = _parse_mode("M3G20090101T000000", "")
        assert mode == "Global"
        assert res == "~140 m/px"  # defaults to low orbit
        assert res_m == 140


class TestResolutionFilter:
    """Test --max-resolution filtering logic (applied post-search in main)."""

    SAMPLE_PRODUCTS = [
        {"id": "T70", "resolution_m": 70},
        {"id": "G140", "resolution_m": 140},
        {"id": "T140", "resolution_m": 140},
        {"id": "G280", "resolution_m": 280},
    ]

    def test_filter_70(self):
        result = [p for p in self.SAMPLE_PRODUCTS if 0 < p["resolution_m"] <= 70]
        assert len(result) == 1
        assert result[0]["id"] == "T70"

    def test_filter_140(self):
        result = [p for p in self.SAMPLE_PRODUCTS if 0 < p["resolution_m"] <= 140]
        assert len(result) == 3

    def test_filter_280(self):
        result = [p for p in self.SAMPLE_PRODUCTS if 0 < p["resolution_m"] <= 280]
        assert len(result) == 4

    def test_filter_excludes_unknown(self):
        products = self.SAMPLE_PRODUCTS + [{"id": "UNK", "resolution_m": 0}]
        result = [p for p in products if 0 < p["resolution_m"] <= 280]
        assert len(result) == 4  # unknown (resolution_m=0) excluded


class TestSortBy:
    """Test --sort-by sorting logic."""

    SAMPLE_PRODUCTS = [
        {"id": "P1", "time": "2009-03-01T00:00:00", "orbit": "2000",
         "files": [{"kb": 500}]},
        {"id": "P2", "time": "2009-06-15T00:00:00", "orbit": "4000",
         "files": [{"kb": 100}]},
        {"id": "P3", "time": "2009-01-10T00:00:00", "orbit": "500",
         "files": [{"kb": 300}, {"kb": 200}]},
    ]

    def test_sort_by_time(self):
        products = list(self.SAMPLE_PRODUCTS)
        products.sort(key=lambda p: p["time"], reverse=True)
        assert [p["id"] for p in products] == ["P2", "P1", "P3"]

    def test_sort_by_orbit(self):
        products = list(self.SAMPLE_PRODUCTS)
        products.sort(key=lambda p: int(p["orbit"]) if p["orbit"].isdigit() else 0,
                      reverse=True)
        assert [p["id"] for p in products] == ["P2", "P1", "P3"]

    def test_sort_by_size(self):
        products = list(self.SAMPLE_PRODUCTS)
        products.sort(key=lambda p: sum(f["kb"] for f in p["files"]))
        assert [p["id"] for p in products] == ["P2", "P1", "P3"]


class TestDisplay:
    def test_empty_list(self, capsys):
        display([])
        assert "No products" in capsys.readouterr().out

    def test_one_product(self, capsys):
        display([{
            "id": "TEST_001", "lat": 0.5, "lon": 23.0,
            "time": "2009-01-01T00:00:00", "orbit": "100",
            "mode": "Global", "resolution": "~140 m/px", "resolution_m": 140,
            "label_url": "http://example.com/label",
            "files": [{"name": "a.IMG", "url": "http://x", "kb": 1024, "type": "Product"}],
        }])
        out = capsys.readouterr().out
        assert "TEST_001" in out
        assert "1 M3" in out
        assert "Global" in out
        assert "~140 m/px" in out
        assert "http://example.com/label" in out


class TestCLI:
    def test_missing_args(self):
        result = subprocess.run([sys.executable, SCRIPT],
                                capture_output=True, text=True, timeout=10)
        assert result.returncode != 0
        assert "required" in result.stderr.lower() or "error" in result.stderr.lower()

    def test_help(self):
        result = subprocess.run([sys.executable, SCRIPT, "--help"],
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == 0
        assert "M3" in result.stdout


# ── Integration tests (network required) ────────────────────────────

class TestIntegration:

    @pytest.mark.integration
    def test_api_reachable(self):
        resp = requests.get(ODE_URL, params={"query": "iipt", "output": "JSON",
                                              "target": "moon", "ihid": IHID},
                            timeout=30)
        assert resp.status_code == 200

    @pytest.mark.integration
    def test_search_apollo11(self):
        products = search(**APOLLO11, product_type="REFIMG", limit=5)
        assert len(products) > 0
        p = products[0]
        assert p["id"]
        assert p["lat"] != 0
        assert len(p["files"]) > 0
        # Verify new fields
        assert p["mode"] in ("Global", "Target", "Unknown")
        assert p["resolution"]
        assert p["resolution_m"] in (70, 140, 280)
        assert "label_url" in p

    @pytest.mark.integration
    def test_search_calimg(self):
        products = search(**APOLLO11, product_type="CALIMG", limit=3)
        assert len(products) > 0

    @pytest.mark.integration
    def test_download_lbl(self):
        products = search(**APOLLO11, product_type="REFIMG", limit=1)
        assert len(products) > 0

        with tempfile.TemporaryDirectory() as tmpdir:
            download(products, output_dir=tmpdir, max_products=1, file_filter=".LBL")
            # Check at least one file was downloaded
            found = []
            for root, dirs, files in os.walk(tmpdir):
                for f in files:
                    if f.endswith(".LBL"):
                        found.append(os.path.join(root, f))
            assert len(found) > 0
            for f in found:
                assert os.path.getsize(f) > 0

    @pytest.mark.integration
    def test_save_json(self):
        products = search(**APOLLO11, product_type="REFIMG", limit=3)
        assert len(products) > 0

        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            tmppath = f.name
        try:
            with open(tmppath, "w") as f:
                json.dump(products, f, indent=2)
            with open(tmppath) as f:
                loaded = json.load(f)
            assert isinstance(loaded, list)
            assert loaded[0]["id"] == products[0]["id"]
        finally:
            os.unlink(tmppath)

    @pytest.mark.integration
    def test_cli_search(self):
        result = subprocess.run(
            [sys.executable, SCRIPT,
             "--minlat", "-0.31", "--maxlat", "1.69",
             "--westlon", "21.97", "--eastlon", "24.97",
             "--limit", "3"],
            capture_output=True, text=True, timeout=60,
        )
        assert result.returncode == 0
        assert "Found" in result.stdout

    @pytest.mark.integration
    def test_cli_negative_longitude(self):
        result = subprocess.run(
            [sys.executable, SCRIPT,
             "--minlat", "-5", "--maxlat", "5",
             "--westlon", "-10", "--eastlon", "10",
             "--limit", "3"],
            capture_output=True, text=True, timeout=60,
        )
        assert result.returncode == 0
        assert "350.00" in result.stdout  # -10 % 360 = 350
