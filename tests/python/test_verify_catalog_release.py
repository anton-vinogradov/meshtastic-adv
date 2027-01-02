from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "verify_catalog_release", ROOT / "scripts/verify_catalog_release.py"
)
catalog = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = catalog
SPEC.loader.exec_module(catalog)

try:
    from PIL import Image
except ImportError:
    Image = None


LISTING_BODY = "Keyboard-first Meshtastic client for the M5Stack Cardputer ADV."
LISTING_TEXT = (
    "Title: Meshtastic ADV — Cardputer keyboard client\n"
    "Maintainer note.\n"
    "---\n"
    f"{LISTING_BODY}\n"
)
FIXED_NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)


def make_png_1000(
    rgb: tuple[int, int, int],
    compression: int = 6,
    *,
    alter_pixel: tuple[int, int, tuple[int, int, int]] | None = None,
) -> bytes:
    def chunk(name: bytes, value: bytes) -> bytes:
        checksum = zlib.crc32(name + value) & 0xFFFFFFFF
        return struct.pack(">I", len(value)) + name + value + struct.pack(">I", checksum)

    base_row = b"\x00" + bytes(rgb) * 1000
    if alter_pixel is None:
        raw = base_row * 1000
    else:
        px_x, px_y, alt_rgb = alter_pixel
        altered_row = bytearray(base_row)
        start = 1 + px_x * 3
        altered_row[start : start + 3] = bytes(alt_rgb)
        rows = [base_row] * 1000
        rows[px_y] = bytes(altered_row)
        raw = b"".join(rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1000, 1000, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, compression))
        + chunk(b"IEND", b"")
    )


def make_all_filters_png_1000() -> bytes:
    def chunk(name: bytes, value: bytes) -> bytes:
        checksum = zlib.crc32(name + value) & 0xFFFFFFFF
        return struct.pack(">I", len(value)) + name + value + struct.pack(">I", checksum)

    bpp = 4
    stride = 1000 * bpp
    prev = bytearray(stride)
    raw_rows: list[bytes] = []
    for y in range(1000):
        cur = bytearray(stride)
        for x in range(1000):
            off = x * 4
            cur[off] = (x * 7 + y * 3) & 0xFF
            cur[off + 1] = (x * 5 + y * 11) & 0xFF
            cur[off + 2] = (x * 13 + y * 17) & 0xFF
            cur[off + 3] = 255
        filt = y % 5
        encoded = bytearray(1 + stride)
        encoded[0] = filt
        for i in range(stride):
            left = cur[i - bpp] if i >= bpp else 0
            up = prev[i]
            up_left = prev[i - bpp] if i >= bpp else 0
            if filt == 0:
                pred = 0
            elif filt == 1:
                pred = left
            elif filt == 2:
                pred = up
            elif filt == 3:
                pred = (left + up) >> 1
            else:
                p = left + up - up_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - up_left)
                pred = left if (pa <= pb and pa <= pc) else (up if pb <= pc else up_left)
            encoded[1 + i] = (cur[i] - pred) & 0xFF
        raw_rows.append(bytes(encoded))
        prev = cur

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1000, 1000, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"".join(raw_rows), 1))
        + chunk(b"IEND", b"")
    )


def make_merged_bytes(payload: bytes = b"v1.1.2-app-payload", font_magic: bytes = b"AUF2") -> bytes:
    prefix = bytes([0xE9]) + payload
    padding = bytes(catalog.FONT_OFFSET - len(prefix))
    return prefix + padding + font_magic + b"glyph-records"


class CatalogReleaseVerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.listing = self.root / "m5burner-card.txt"
        self.listing.write_text(LISTING_TEXT, encoding="utf-8")
        self.cover_bytes = make_png_1000((5, 6, 10), compression=6)
        self.cover = self.root / "cover.png"
        self.cover.write_bytes(self.cover_bytes)
        self.merged_bytes = make_merged_bytes()
        self.merged_sha = hashlib.sha256(self.merged_bytes).hexdigest()
        self.merged_size = len(self.merged_bytes)
        self.expected_bin = self.root / "expected-merged.bin"
        self.expected_bin.write_bytes(self.merged_bytes)
        self.downloaded_bin = self.root / "webburner-download.bin"
        self.downloaded_bin.write_bytes(self.merged_bytes)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_valid_webburner_evidence(
        self,
        version: str = "1.1.2",
        *,
        observed_at: datetime = FIXED_NOW,
    ) -> Path:
        evidence = self.root / f"webburner-evidence-{version}.json"
        catalog.record_webburner_evidence(
            version=version,
            fid=catalog.WEBBURNER_FID,
            downloaded_bin=self.downloaded_bin,
            single_card_confirmed=True,
            latest_version_confirmed=True,
            listing_confirmed=True,
            cover_confirmed=True,
            output_path=evidence,
            listing_path=self.listing,
            cover_path=self.cover,
            expected_bin=self.expected_bin,
            expected_sha256=self.merged_sha,
            clock=lambda: observed_at,
        )
        return evidence

    def _launcherhub_entry(
        self,
        latest_version: str = "1.1.2",
        fid: str = catalog.WEBBURNER_FID,
        description: str = LISTING_BODY,
        versions: list | None = None,
    ) -> dict:
        if versions is None:
            versions = [
                {
                    "version": "0.4.36",
                    "published_at": "2026-08-05",
                    "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/firmware/old.bin",
                    "install": {"format": "merged"},
                }
            ]
            if latest_version != "0.4.36":
                versions.append(
                    {
                        "version": latest_version,
                        "published_at": "2026-12-27",
                        "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/community/1/new.bin",
                        "install": {"format": "merged"},
                    }
                )
        return {
            "fid": fid,
            "name": "Meshtastic ADV — Cardputer keyboard client",
            "description": description,
            "cover": "https://m5burner-cdn.m5stack.com/community/1/cover.png",
            "author": "randoom",
            "github": catalog.EXPECTED_GITHUB_URL,
            "category": "cardputer-adv",
            "versions": versions,
        }

    def test_prepare_published_verifies_github_release_bytes_and_merged_magic(self):
        out_dir = self.root / "staged"

        def fake_json(url, **_kwargs):
            self.assertIn("/releases/tags/v1.1.2", url)
            return {
                "tag_name": "v1.1.2",
                "draft": False,
                "prerelease": False,
                "html_url": "https://github.com/anton-vinogradov/meshtastic-adv/releases/tag/v1.1.2",
                "assets": [
                    {
                        "name": catalog.MERGED_ASSET_NAME,
                        "size": self.merged_size,
                        "digest": f"sha256:{self.merged_sha}",
                        "browser_download_url": "https://github.com/anton-vinogradov/meshtastic-adv/releases/download/v1.1.2/meshtastic-adv-cardputer-adv-merged.bin",
                    }
                ],
            }

        def fake_download(url, *, destination, expected_sha256, expected_size, **_kwargs):
            self.assertTrue(url.endswith(catalog.MERGED_ASSET_NAME))
            self.assertEqual(expected_sha256, self.merged_sha)
            self.assertEqual(expected_size, self.merged_size)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(self.merged_bytes)
            return self.merged_size, self.merged_sha

        manifest = catalog.prepare_published_release(
            tag="v1.1.2",
            repository=catalog.EXPECTED_REPOSITORY,
            listing_path=self.listing,
            output_dir=out_dir,
            expected_sha256=self.merged_sha,
            fetcher_json=fake_json,
            downloader=fake_download,
        )
        self.assertEqual(manifest["version"], "1.1.2")
        self.assertEqual(manifest["webburner_fid"], catalog.WEBBURNER_FID)
        self.assertEqual(manifest["sha256"], self.merged_sha)
        self.assertEqual((out_dir / catalog.MERGED_ASSET_NAME).read_bytes(), self.merged_bytes)

    def test_prepare_published_stops_before_download_without_independent_sha256(self):
        def fail_if_downloaded(*_a, **_kw):
            raise AssertionError("downloader must not run without an independent SHA-256")

        with self.assertRaisesRegex(
            catalog.CatalogVerificationError,
            "without --expected-sha256 or a sha256 asset digest",
        ):
            catalog.prepare_published_release(
                tag="v1.1.2",
                repository=catalog.EXPECTED_REPOSITORY,
                listing_path=self.listing,
                output_dir=self.root / "no-sha",
                expected_sha256=None,
                fetcher_json=lambda *_a, **_kw: {
                    "tag_name": "v1.1.2",
                    "draft": False,
                    "prerelease": False,
                    "assets": [
                        {
                            "name": catalog.MERGED_ASSET_NAME,
                            "size": self.merged_size,
                            "digest": None,
                            "browser_download_url": "https://github.com/anton-vinogradov/meshtastic-adv/releases/download/v1.1.2/meshtastic-adv-cardputer-adv-merged.bin",
                        }
                    ],
                },
                downloader=fail_if_downloaded,
            )

    def test_prepare_published_rejects_draft_or_prerelease_github_release(self):
        valid_assets = [
            {
                "name": catalog.MERGED_ASSET_NAME,
                "size": self.merged_size,
                "digest": f"sha256:{self.merged_sha}",
                "browser_download_url": "https://github.com/anton-vinogradov/meshtastic-adv/releases/download/v1.1.2/meshtastic-adv-cardputer-adv-merged.bin",
            }
        ]
        for draft, prerelease, reason in (
            (True, False, "is a draft"),
            (False, True, "is a prerelease"),
        ):
            with self.subTest(draft=draft, prerelease=prerelease):
                with self.assertRaisesRegex(catalog.CatalogVerificationError, reason):
                    catalog.prepare_published_release(
                        tag="v1.1.2",
                        repository=catalog.EXPECTED_REPOSITORY,
                        listing_path=self.listing,
                        output_dir=self.root / "bad",
                        expected_sha256=self.merged_sha,
                        fetcher_json=lambda *_a, draft=draft, prerelease=prerelease, **_kw: {
                            "tag_name": "v1.1.2",
                            "draft": draft,
                            "prerelease": prerelease,
                            "assets": valid_assets,
                        },
                    )

    def test_catalog_cli_has_no_draft_upload_path(self):
        self.assertNotIn("prepare-draft", catalog.build_parser().format_help())

    def test_github_metadata_token_never_follows_a_redirect_or_goes_to_a_catalog(self):
        seen = []
        def record(req, timeout):
            seen.append(req.get_header("Authorization"))
            if len(seen) == 1:
                raise HTTPError(req.full_url, 302, "Found",
                                {"Location": "https://objects.githubusercontent.com/asset"}, io.BytesIO())
            return io.BytesIO(b"ok")

        with mock.patch.dict(os.environ, {"GH_TOKEN": "fixture"}), \
                mock.patch.object(catalog._NO_REDIRECT_OPENER, "open", side_effect=record):
            for url, hosts in (
                ("https://api.github.com/repos/example/project/releases/tags/v1.2.0",
                 catalog.ALLOWED_GITHUB_API_HOSTS),
                (catalog.LAUNCHERHUB_LIST_URL, catalog.ALLOWED_LAUNCHERHUB_API_HOSTS),
                ("https://github.com/example/project/releases/download/v1.2.0/asset.bin",
                 catalog.ALLOWED_GITHUB_DOWNLOAD_HOSTS),
            ):
                with catalog._open_https(url, allowed_hosts=hosts,
                                         redirect_hosts=catalog.ALLOWED_GITHUB_DOWNLOAD_HOSTS,
                                         label="public download"):
                    pass
        self.assertEqual(seen, ["Bearer fixture", None, None, None])

    def test_prepare_published_rejects_unsupported_github_digest_format(self):
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "unsupported GitHub release asset digest"):
            catalog.prepare_published_release(
                tag="v1.1.2",
                repository=catalog.EXPECTED_REPOSITORY,
                listing_path=self.listing,
                output_dir=self.root / "bad-digest",
                expected_sha256=self.merged_sha,
                fetcher_json=lambda *_a, **_kw: {
                    "tag_name": "v1.1.2",
                    "draft": False,
                    "prerelease": False,
                    "assets": [
                        {
                            "name": catalog.MERGED_ASSET_NAME,
                            "size": self.merged_size,
                            "digest": "md5:1234",
                            "browser_download_url": "https://github.com/anton-vinogradov/meshtastic-adv/releases/download/v1.1.2/meshtastic-adv-cardputer-adv-merged.bin",
                        }
                    ],
                },
            )

    def test_prepare_published_rejects_sha256_mismatch_and_cleans_output(self):
        out_dir = self.root / "corrupt-stage"
        wrong_sha = "0" * 64
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "differs from expected"):
            catalog.prepare_published_release(
                tag="v1.1.2",
                repository=catalog.EXPECTED_REPOSITORY,
                listing_path=self.listing,
                output_dir=out_dir,
                expected_sha256=wrong_sha,
                fetcher_json=lambda *_a, **_kw: {
                    "tag_name": "v1.1.2",
                    "draft": False,
                    "prerelease": False,
                    "assets": [
                        {
                            "name": catalog.MERGED_ASSET_NAME,
                            "size": self.merged_size,
                            "digest": f"sha256:{self.merged_sha}",
                            "browser_download_url": "https://github.com/anton-vinogradov/meshtastic-adv/releases/download/v1.1.2/meshtastic-adv-cardputer-adv-merged.bin",
                        }
                    ],
                },
            )
        self.assertFalse((out_dir / catalog.MERGED_ASSET_NAME).exists())

    def test_inspect_merged_file_rejects_factory_only_image_without_font_partition(self):
        factory_only = self.root / "factory-only.bin"
        factory_only.write_bytes(bytes([0xE9]) + bytes(0x340010))
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "AUF1/AUF2"):
            catalog.inspect_merged_file(factory_only)

    def test_record_webburner_rejects_missing_single_card_confirmation(self):
        out = self.root / "ev.json"
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "duplicate card"):
            catalog.record_webburner_evidence(
                version="1.1.2",
                fid=catalog.WEBBURNER_FID,
                downloaded_bin=self.downloaded_bin,
                single_card_confirmed=False,
                latest_version_confirmed=True,
                listing_confirmed=True,
                cover_confirmed=True,
                output_path=out,
                listing_path=self.listing,
                cover_path=self.cover,
                expected_bin=self.expected_bin,
                expected_sha256=self.merged_sha,
            )
        self.assertFalse(out.exists())

    def test_record_webburner_rejects_missing_latest_version_confirmation(self):
        out = self.root / "ev.json"
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "shown as latest"):
            catalog.record_webburner_evidence(
                version="1.1.2",
                fid=catalog.WEBBURNER_FID,
                downloaded_bin=self.downloaded_bin,
                single_card_confirmed=True,
                latest_version_confirmed=False,
                listing_confirmed=True,
                cover_confirmed=True,
                output_path=out,
                listing_path=self.listing,
                cover_path=self.cover,
                expected_bin=self.expected_bin,
                expected_sha256=self.merged_sha,
            )
        self.assertFalse(out.exists())

    def test_record_webburner_rejects_samefile_expected_and_downloaded_bin(self):
        out = self.root / "ev.json"
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "not the same file"):
            catalog.record_webburner_evidence(
                version="1.1.2",
                fid=catalog.WEBBURNER_FID,
                downloaded_bin=self.expected_bin,
                single_card_confirmed=True,
                latest_version_confirmed=True,
                listing_confirmed=True,
                cover_confirmed=True,
                output_path=out,
                listing_path=self.listing,
                cover_path=self.cover,
                expected_bin=self.expected_bin,
                expected_sha256=self.merged_sha,
            )
        self.assertFalse(out.exists())

    def test_record_webburner_rejects_hardlinked_expected_and_downloaded_bin(self):
        hardlink = self.root / "hardlink-download.bin"
        os.link(self.expected_bin, hardlink)
        out = self.root / "ev.json"
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "not the same file"):
            catalog.record_webburner_evidence(
                version="1.1.2",
                fid=catalog.WEBBURNER_FID,
                downloaded_bin=hardlink,
                single_card_confirmed=True,
                latest_version_confirmed=True,
                listing_confirmed=True,
                cover_confirmed=True,
                output_path=out,
                listing_path=self.listing,
                cover_path=self.cover,
                expected_bin=self.expected_bin,
                expected_sha256=self.merged_sha,
            )
        self.assertFalse(out.exists())

    def test_record_webburner_rejects_downloaded_binary_sha256_mismatch(self):
        out = self.root / "ev.json"
        stale_dl = self.root / "stale-0436.bin"
        stale_dl.write_bytes(make_merged_bytes(b"v0.4.36-old-payload"))
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "SHA-256"):
            catalog.record_webburner_evidence(
                version="1.1.2",
                fid=catalog.WEBBURNER_FID,
                downloaded_bin=stale_dl,
                single_card_confirmed=True,
                latest_version_confirmed=True,
                listing_confirmed=True,
                cover_confirmed=True,
                output_path=out,
                listing_path=self.listing,
                cover_path=self.cover,
                expected_bin=self.expected_bin,
                expected_sha256=self.merged_sha,
            )
        self.assertFalse(out.exists())

    def test_verify_accepts_fresh_webburner_evidence_and_reports_manual_source(self):
        observed = FIXED_NOW - timedelta(minutes=15)
        evidence = self._write_valid_webburner_evidence("1.1.2", observed_at=observed)

        def fake_download(url, *, expected_sha256, expected_size, **_kwargs):
            self.assertEqual(expected_sha256, self.merged_sha)
            self.assertEqual(expected_size, self.merged_size)
            self.assertIn("m5burner.oss-cn-shenzhen.aliyuncs.com", url)
            return self.merged_size, self.merged_sha

        result = catalog.verify_both_catalogs(
            version="1.1.2",
            listing_path=self.listing,
            cover_path=self.cover,
            webburner_evidence_path=evidence,
            binary_path=self.expected_bin,
            expected_sha256=self.merged_sha,
            webburner_downloaded_bin=self.downloaded_bin,
            clock=lambda: FIXED_NOW,
            fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2", description=LISTING_BODY + "\r\n")],
            fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
            downloader=fake_download,
        )
        self.assertEqual(result["version"], "1.1.2")
        self.assertEqual(result["sha256"], self.merged_sha)
        self.assertEqual(
            result["webburner"]["verification_source"],
            "manual_browser_download_receipt",
        )
        self.assertFalse(result["webburner"]["online_queried_during_verify"])
        self.assertEqual(result["webburner"]["age_seconds"], 900.0)
        self.assertEqual(result["launcherhub"]["scope"], "web_catalog_feed_only")
        self.assertEqual(result["launcherhub"]["displayed_first_version"], "1.1.2")

    def test_verify_rejects_samefile_between_bin_and_webburner_downloaded_bin(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        hardlink = self.root / "verify-hardlink.bin"
        os.link(self.expected_bin, hardlink)
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "not the same file"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                expected_sha256=self.merged_sha,
                webburner_downloaded_bin=hardlink,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_samefile_between_cover_and_webburner_downloaded_cover(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        cover_hardlink = self.root / "verify-cover-hardlink.png"
        os.link(self.cover, cover_hardlink)
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "not the same file"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                expected_sha256=self.merged_sha,
                webburner_downloaded_cover=cover_hardlink,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_non_finite_max_webburner_age(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        for bad_age in (float("nan"), float("inf"), 0.0, -5.0):
            with self.subTest(bad_age=bad_age):
                with self.assertRaisesRegex(
                    catalog.CatalogVerificationError,
                    "finite positive number",
                ):
                    catalog.verify_both_catalogs(
                        version="1.1.2",
                        listing_path=self.listing,
                        cover_path=self.cover,
                        webburner_evidence_path=evidence,
                        binary_path=self.expected_bin,
                        max_webburner_age_seconds=bad_age,
                        clock=lambda: FIXED_NOW,
                    )

    def test_verify_rejects_webburner_evidence_without_verified_at_utc(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        payload = json.loads(evidence.read_text(encoding="utf-8"))
        del payload["verified_at_utc"]
        evidence.write_text(json.dumps(payload), encoding="utf-8")

        with self.assertRaisesRegex(catalog.CatalogVerificationError, "verified_at_utc is missing or invalid"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_expired_webburner_evidence(self):
        ancient = datetime(2010, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        evidence = self._write_valid_webburner_evidence("1.1.2", observed_at=ancient)
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "expired"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_future_webburner_evidence(self):
        future_dt = FIXED_NOW + timedelta(minutes=5)
        evidence = self._write_valid_webburner_evidence("1.1.2", observed_at=future_dt)
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "in the future"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rechecks_webburner_evidence_expiry_after_launcherhub_retries(self):
        evidence = self._write_valid_webburner_evidence("1.1.2", observed_at=FIXED_NOW)
        ticks = iter(
            [
                FIXED_NOW + timedelta(seconds=30),
                FIXED_NOW + timedelta(hours=25),
            ]
        )
        calls = 0

        def flaky_launcherhub(*_a, **_kw):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise catalog.CatalogVerificationError("LauncherHub temporary lag")
            return [self._launcherhub_entry("1.1.2")]

        with self.assertRaisesRegex(catalog.CatalogVerificationError, "expired"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                max_webburner_age_seconds=3600.0,
                attempts=2,
                delay=0.0,
                clock=lambda: next(ticks),
                fetcher_json=flaky_launcherhub,
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )
        self.assertEqual(calls, 2)

    def test_verify_fails_when_launcherhub_is_green_but_webburner_evidence_is_missing(self):
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "WebBurner verification evidence is required"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=None,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_fails_when_launcherhub_is_green_but_webburner_evidence_is_stale(self):
        stale_evidence = self._write_valid_webburner_evidence("0.4.36")
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "WebBurner evidence version"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=stale_evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_fails_when_webburner_is_green_but_launcherhub_still_serves_0_4_36(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        with self.assertRaisesRegex(
            catalog.CatalogVerificationError,
            r"LauncherHub latest version is 0\.4\.36, expected 1\.1\.2",
        ):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("0.4.36")],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_accepts_equal_published_at_when_target_appears_first(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        same_day_target_first = [
            {
                "version": "1.1.2",
                "published_at": "2026-12-27",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/community/1/new.bin",
                "install": {"format": "merged"},
            },
            {
                "version": "0.4.36",
                "published_at": "2026-12-27",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/firmware/old.bin",
                "install": {"format": "merged"},
            },
        ]
        result = catalog.verify_both_catalogs(
            version="1.1.2",
            listing_path=self.listing,
            cover_path=self.cover,
            webburner_evidence_path=evidence,
            binary_path=self.expected_bin,
            clock=lambda: FIXED_NOW,
            fetcher_json=lambda *_a, **_kw: [
                self._launcherhub_entry("1.1.2", versions=same_day_target_first)
            ],
            fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
            downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
        )
        self.assertEqual(result["launcherhub"]["displayed_first_version"], "1.1.2")

    def test_verify_rejects_equal_published_at_when_older_version_appears_first(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        same_day_old_first = [
            {
                "version": "0.4.36",
                "published_at": "2026-12-27",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/firmware/old.bin",
                "install": {"format": "merged"},
            },
            {
                "version": "1.1.2",
                "published_at": "2026-12-27",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/community/1/new.bin",
                "install": {"format": "merged"},
            },
        ]
        with self.assertRaisesRegex(
            catalog.CatalogVerificationError,
            "displays version '0.4.36' first by published_at ordering",
        ):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [
                    self._launcherhub_entry("1.1.2", versions=same_day_old_first)
                ],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_older_semver_with_newer_published_at_date(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        backdated_new = [
            {
                "version": "0.4.36",
                "published_at": "2026-12-28",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/firmware/old.bin",
                "install": {"format": "merged"},
            },
            {
                "version": "1.1.2",
                "published_at": "2026-12-27",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/community/1/new.bin",
                "install": {"format": "merged"},
            },
        ]
        with self.assertRaisesRegex(
            catalog.CatalogVerificationError,
            "displays version '0.4.36' first by published_at ordering",
        ):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [
                    self._launcherhub_entry("1.1.2", versions=backdated_new)
                ],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_invalid_published_at_on_target_version(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        bad_date_versions = [
            {
                "version": "0.4.36",
                "published_at": "2026-08-05",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/firmware/old.bin",
                "install": {"format": "merged"},
            },
            {
                "version": "1.1.2",
                "published_at": "not-a-valid-date",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/community/1/new.bin",
                "install": {"format": "merged"},
            },
        ]
        with self.assertRaisesRegex(
            catalog.CatalogVerificationError,
            "missing or invalid published_at",
        ):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [
                    self._launcherhub_entry("1.1.2", versions=bad_date_versions)
                ],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_corrupt_non_dict_entry_in_launcherhub_versions(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        corrupt_entry = self._launcherhub_entry("1.1.2")
        corrupt_entry["versions"].insert(0, None)
        with self.assertRaisesRegex(
            catalog.CatalogVerificationError,
            "corrupt non-object entry",
        ):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [corrupt_entry],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_launcherhub_listing_description_drift(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "description differs"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [
                    self._launcherhub_entry("1.1.2", description="Outdated July description")
                ],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_accepts_losslessly_recompressed_launcherhub_cover(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        recompressed = make_png_1000((5, 6, 10), compression=1)
        self.assertNotEqual(recompressed, self.cover_bytes)
        result = catalog.verify_both_catalogs(
            version="1.1.2",
            listing_path=self.listing,
            cover_path=self.cover,
            webburner_evidence_path=evidence,
            binary_path=self.expected_bin,
            clock=lambda: FIXED_NOW,
            fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
            fetcher_bytes=lambda *_a, **_kw: recompressed,
            downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
        )
        self.assertEqual(result["version"], "1.1.2")

    def test_verify_rejects_launcherhub_cover_with_altered_pixels(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        different_pixels = make_png_1000(
            (5, 6, 10),
            compression=6,
            alter_pixel=(500, 500, (5, 6, 11)),
        )
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "pixels differ"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.2")],
                fetcher_bytes=lambda *_a, **_kw: different_pixels,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_accepts_byte_different_lossless_png_between_record_webburner_and_verify(self):
        png_a = make_png_1000((12, 34, 56), compression=1)
        png_b = make_png_1000((12, 34, 56), compression=9)
        self.assertNotEqual(hashlib.sha256(png_a).hexdigest(), hashlib.sha256(png_b).hexdigest())
        cover_a = self.root / "macos-cover.png"
        cover_b = self.root / "linux-ci-cover.png"
        cover_a.write_bytes(png_a)
        cover_b.write_bytes(png_b)
        evidence = self.root / "cross-env-receipt.json"

        catalog.record_webburner_evidence(
            version="1.1.3",
            fid=catalog.WEBBURNER_FID,
            downloaded_bin=self.downloaded_bin,
            single_card_confirmed=True,
            latest_version_confirmed=True,
            listing_confirmed=True,
            cover_confirmed=True,
            output_path=evidence,
            listing_path=self.listing,
            cover_path=cover_a,
            expected_bin=self.expected_bin,
            expected_sha256=self.merged_sha,
            clock=lambda: FIXED_NOW,
        )
        result = catalog.verify_both_catalogs(
            version="1.1.3",
            listing_path=self.listing,
            cover_path=cover_b,
            webburner_evidence_path=evidence,
            binary_path=self.expected_bin,
            expected_sha256=self.merged_sha,
            clock=lambda: FIXED_NOW,
            fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.3")],
            fetcher_bytes=lambda *_a, **_kw: png_b,
            downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
        )
        self.assertEqual(result["version"], "1.1.3")

    def test_verify_accepts_byte_different_lossless_png_without_pillow_installed(self):
        png_a = make_png_1000((77, 88, 99), compression=1)
        png_b = make_png_1000((77, 88, 99), compression=9)
        self.assertNotEqual(png_a, png_b)
        cover_a = self.root / "stdlib-cover-a.png"
        cover_b = self.root / "stdlib-cover-b.png"
        cover_a.write_bytes(png_a)
        cover_b.write_bytes(png_b)
        evidence = self.root / "stdlib-cross-env-receipt.json"

        with mock.patch.dict(sys.modules, {"PIL": None, "PIL.Image": None}):
            catalog.record_webburner_evidence(
                version="1.1.3",
                fid=catalog.WEBBURNER_FID,
                downloaded_bin=self.downloaded_bin,
                single_card_confirmed=True,
                latest_version_confirmed=True,
                listing_confirmed=True,
                cover_confirmed=True,
                output_path=evidence,
                listing_path=self.listing,
                cover_path=cover_a,
                expected_bin=self.expected_bin,
                expected_sha256=self.merged_sha,
                clock=lambda: FIXED_NOW,
            )
            result = catalog.verify_both_catalogs(
                version="1.1.3",
                listing_path=self.listing,
                cover_path=cover_b,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                expected_sha256=self.merged_sha,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.3")],
                fetcher_bytes=lambda *_a, **_kw: png_a,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )
            self.assertEqual(result["version"], "1.1.3")

    def test_verify_rejects_one_pixel_altered_cover_between_record_webburner_and_verify(self):
        png_a = make_png_1000((12, 34, 56), compression=1)
        png_c = make_png_1000(
            (12, 34, 56),
            compression=9,
            alter_pixel=(499, 499, (12, 34, 57)),
        )
        cover_a = self.root / "recorded-cover.png"
        cover_c = self.root / "tampered-cover.png"
        cover_a.write_bytes(png_a)
        cover_c.write_bytes(png_c)
        evidence = self.root / "tampered-receipt.json"

        with mock.patch.dict(sys.modules, {"PIL": None, "PIL.Image": None}):
            catalog.record_webburner_evidence(
                version="1.1.3",
                fid=catalog.WEBBURNER_FID,
                downloaded_bin=self.downloaded_bin,
                single_card_confirmed=True,
                latest_version_confirmed=True,
                listing_confirmed=True,
                cover_confirmed=True,
                output_path=evidence,
                listing_path=self.listing,
                cover_path=cover_a,
                expected_bin=self.expected_bin,
                expected_sha256=self.merged_sha,
                clock=lambda: FIXED_NOW,
            )
            with self.assertRaisesRegex(
                catalog.CatalogVerificationError,
                "cover pixels differ from reviewed cover image",
            ):
                catalog.verify_both_catalogs(
                    version="1.1.3",
                    listing_path=self.listing,
                    cover_path=cover_c,
                    webburner_evidence_path=evidence,
                    binary_path=self.expected_bin,
                    expected_sha256=self.merged_sha,
                    clock=lambda: FIXED_NOW,
                    fetcher_json=lambda *_a, **_kw: [self._launcherhub_entry("1.1.3")],
                    fetcher_bytes=lambda *_a, **_kw: png_c,
                    downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
                )

    def test_stdlib_png_decoder_handles_all_five_png_filters_and_matches_pillow_when_present(self):
        filtered_png = make_all_filters_png_1000()
        real_cover = (ROOT / "docs/img/m5burner-cover.png").read_bytes()
        with mock.patch.dict(sys.modules, {"PIL": None, "PIL.Image": None}):
            stdlib_filtered = catalog.normalized_cover_pixels(filtered_png, "filtered")
            stdlib_real = catalog.normalized_cover_pixels(real_cover, "real-cover")
        self.assertRegex(stdlib_filtered, r"^[0-9a-f]{64}$")
        self.assertRegex(stdlib_real, r"^[0-9a-f]{64}$")
        if Image is not None:
            self.assertEqual(
                stdlib_filtered,
                catalog.normalized_cover_pixels(filtered_png, "filtered"),
            )
            self.assertEqual(
                stdlib_real,
                catalog.normalized_cover_pixels(real_cover, "real-cover"),
            )

    def test_verify_rejects_duplicate_card_fid_in_launcherhub(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        forked_entry = self._launcherhub_entry("1.1.2", fid="2199999999999999999")
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "duplicate or unexpected"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [
                    self._launcherhub_entry("0.4.36"),
                    forked_entry,
                ],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_ignores_third_party_meshtastic_advanced_tools_card(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        third_party = {
            "fid": "1897200000008888888",
            "name": "Meshtastic Advanced Tools",
            "description": "Unrelated third-party tool",
            "cover": "https://m5burner-cdn.m5stack.com/cover/other.png",
            "author": "other_author",
            "github": "https://github.com/other_author/meshtastic-advanced-tools",
            "category": "cardputer",
            "versions": [
                {
                    "version": "2.0.0",
                    "published_at": "2026-12-27",
                    "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/firmware/other.bin",
                    "install": {"format": "merged"},
                }
            ],
        }
        result = catalog.verify_both_catalogs(
            version="1.1.2",
            listing_path=self.listing,
            cover_path=self.cover,
            webburner_evidence_path=evidence,
            binary_path=self.expected_bin,
            clock=lambda: FIXED_NOW,
            fetcher_json=lambda *_a, **_kw: [
                third_party,
                self._launcherhub_entry("1.1.2"),
            ],
            fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
            downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
        )
        self.assertEqual(result["fid"], catalog.WEBBURNER_FID)

    def test_verify_rejects_second_meshtastic_adv_card_by_same_owner(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        owner_dup = {
            "fid": "2199999999999999998",
            "name": "Meshtastic ADV Experimental",
            "description": "Accidental second card in owner account",
            "cover": "https://m5burner-cdn.m5stack.com/cover/dup.png",
            "author": "randoom",
            "github": None,
            "category": "cardputer-adv",
            "versions": [],
        }
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "duplicate or unexpected"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [
                    self._launcherhub_entry("1.1.2"),
                    owner_dup,
                ],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_untrusted_launcherhub_binary_host(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        bad_entry = self._launcherhub_entry("1.1.2")
        bad_entry["versions"][-1]["file"] = "https://evil.example.invalid/firmware.bin"
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "untrusted or non-HTTPS"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [bad_entry],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
            )

    def test_verify_fails_closed_when_launcherhub_is_unreachable(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")

        def broken_fetch(*_a, **_kw):
            raise catalog.CatalogVerificationError("LauncherHub catalog request failed: timeout")

        with self.assertRaisesRegex(catalog.CatalogVerificationError, "LauncherHub catalog request failed"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=broken_fetch,
            )

    def test_verify_rejects_launcherhub_category_drift(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        wrong_cat = self._launcherhub_entry("1.1.2")
        wrong_cat["category"] = "cardputer"
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "LauncherHub category"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [wrong_cat],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_verify_rejects_noncanonical_version_entry_in_launcherhub(self):
        evidence = self._write_valid_webburner_evidence("1.1.2")
        bad_ver = self._launcherhub_entry("1.1.2")
        bad_ver["versions"].append(
            {
                "version": "v1.1.3",
                "published_at": "2026-12-28",
                "file": "https://m5burner.oss-cn-shenzhen.aliyuncs.com/community/1/v113.bin",
                "install": {"format": "merged"},
            }
        )
        with self.assertRaisesRegex(catalog.CatalogVerificationError, "non-canonical stable version"):
            catalog.verify_both_catalogs(
                version="1.1.2",
                listing_path=self.listing,
                cover_path=self.cover,
                webburner_evidence_path=evidence,
                binary_path=self.expected_bin,
                clock=lambda: FIXED_NOW,
                fetcher_json=lambda *_a, **_kw: [bad_ver],
                fetcher_bytes=lambda *_a, **_kw: self.cover_bytes,
                downloader=lambda *_a, **_kw: (self.merged_size, self.merged_sha),
            )

    def test_open_https_follows_allowed_redirect(self):
        seen_urls: list[str] = []

        def fake_open(req, timeout=30.0):
            seen_urls.append(req.full_url)
            if req.full_url == "https://github.com/anton-vinogradov/meshtastic-adv/releases/download/v1.1.2/asset.bin":
                raise HTTPError(
                    req.full_url,
                    302,
                    "Found",
                    {"Location": "//objects.githubusercontent.com/github-production-release-asset/asset.bin"},
                    io.BytesIO(b""),
                )
            return io.BytesIO(b"ok")

        with mock.patch.object(catalog._NO_REDIRECT_OPENER, "open", side_effect=fake_open):
            with catalog._open_https(
                "https://github.com/anton-vinogradov/meshtastic-adv/releases/download/v1.1.2/asset.bin",
                allowed_hosts=catalog.ALLOWED_GITHUB_DOWNLOAD_HOSTS,
                redirect_hosts=catalog.ALLOWED_GITHUB_DOWNLOAD_HOSTS,
                label="asset download",
            ) as resp:
                self.assertEqual(resp.read(), b"ok")
        self.assertEqual(
            seen_urls[-1],
            "https://objects.githubusercontent.com/github-production-release-asset/asset.bin",
        )

    def test_open_https_blocks_untrusted_redirect_target(self):
        def evil_redirect(req, timeout=30.0):
            raise HTTPError(
                req.full_url,
                302,
                "Found",
                {"Location": "https://evil.example.invalid/asset.bin"},
                io.BytesIO(b""),
            )

        with mock.patch.object(catalog._NO_REDIRECT_OPENER, "open", side_effect=evil_redirect):
            with self.assertRaisesRegex(catalog.CatalogVerificationError, "untrusted or non-HTTPS"):
                catalog._open_https(
                    "https://github.com/anton-vinogradov/meshtastic-adv/releases/download/v1.1.2/asset.bin",
                    allowed_hosts=catalog.ALLOWED_GITHUB_DOWNLOAD_HOSTS,
                    redirect_hosts=catalog.ALLOWED_GITHUB_DOWNLOAD_HOSTS,
                    label="asset download",
                )

    def test_cli_record_webburner_requires_fid_argument(self):
        with mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as missing_fid:
                catalog.main(
                    [
                        "record-webburner",
                        "--version",
                        "1.1.2",
                        "--downloaded-bin",
                        str(self.downloaded_bin),
                        "--expected-bin",
                        str(self.expected_bin),
                        "--listing",
                        str(self.listing),
                        "--cover",
                        str(self.cover),
                        "--single-card-confirmed",
                        "--latest-version-confirmed",
                        "--listing-confirmed",
                        "--cover-confirmed",
                        "--output",
                        str(self.root / "ev.json"),
                    ]
                )
        self.assertEqual(missing_fid.exception.code, 2)

    def test_cli_record_webburner_rejects_mismatched_fid(self):
        with self.assertRaises(SystemExit) as wrong_fid:
            catalog.main(
                [
                    "record-webburner",
                    "--version",
                    "1.1.2",
                    "--fid",
                    "1897200000009999999",
                    "--downloaded-bin",
                    str(self.downloaded_bin),
                    "--expected-bin",
                    str(self.expected_bin),
                    "--listing",
                    str(self.listing),
                    "--cover",
                    str(self.cover),
                    "--single-card-confirmed",
                    "--latest-version-confirmed",
                    "--listing-confirmed",
                    "--cover-confirmed",
                    "--output",
                    str(self.root / "ev.json"),
                ]
            )
        self.assertIn("differs from expected", str(wrong_fid.exception.code))


if __name__ == "__main__":
    unittest.main()
