import contextlib
import copy
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "verify_m5launcher_bench", ROOT / "scripts/verify_m5launcher_bench.py"
)
bench = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = bench
SPEC.loader.exec_module(bench)


FIXED_NOW = datetime(2026, 12, 27, 15, 0, 0, tzinfo=timezone.utc)
LAUNCHER_SHA = bench.EXPECTED_LAUNCHER_3_1_0_SHA256
REAL_FACTORY_IMAGE = ROOT / "docs/firmware.factory.bin"
REAL_UNIFONT_IMAGE = ROOT / "docs/unifont.bin"
UNIFONT_SHA = hashlib.sha256(REAL_UNIFONT_IMAGE.read_bytes()).hexdigest()
REAL_PART_TABLE_BYTES = REAL_FACTORY_IMAGE.read_bytes()[0x8000:0x8C00]
REAL_PART_TABLE_SHA = hashlib.sha256(REAL_PART_TABLE_BYTES).hexdigest()
REAL_MERGED_BYTES = (
    REAL_FACTORY_IMAGE.read_bytes().ljust(0x340000, b"\xff")
    + REAL_UNIFONT_IMAGE.read_bytes()
)
MERGED_SHA = hashlib.sha256(REAL_MERGED_BYTES).hexdigest()

ESPTOOL_5_3_1_FLASH_ID_SAMPLE = """\
esptool v5.3.1
Connected to ESP32-S3 on /dev/cu.usbmodem101:
Chip type:          ESP32-S3 (QFN56) (revision v0.2)
Features:           Wi-Fi, BT 5 (LE), Dual Core + LP Core, 240MHz, Embedded Flash 8MB (GD)
Crystal frequency:  40MHz
USB mode:           USB-Serial/JTAG
MAC:                12:34:56:78:90:ab

Stub flasher running.

Manufacturer: c8
Device: 4017
Detected flash size: 8MB
"""


def build_esp32_partition_table(
    entries: list[tuple[str, int, int, int, int]],
    *,
    include_md5: bool = True,
    corrupt_md5: bool = False,
    include_terminator: bool = True,
    trailing_byte: bytes = b"\xff",
) -> bytes:
    body = bytearray()
    for label, ptype, subtype, offset, size in entries:
        raw_label = label.encode("ascii")[:16].ljust(16, b"\x00")
        body.extend(
            struct.pack(
                "<2sBBII16sI",
                bench.PARTITION_MAGIC,
                ptype,
                subtype,
                offset,
                size,
                raw_label,
                0,
            )
        )
    if include_md5:
        digest = hashlib.md5(bytes(body)).digest()
        if corrupt_md5:
            digest = bytes([digest[0] ^ 0xFF]) + digest[1:]
        body.extend(bench.PARTITION_MD5_MAGIC + (b"\xff" * 14) + digest)
    if include_terminator:
        body.extend(b"\xff" * 32)
    padding_len = 0xC00 - len(body)
    return bytes(body) + (trailing_byte * padding_len)


def _extract_doc_shell_blocks() -> list[str]:
    doc = (ROOT / "hil/m5launcher-bench.md").read_text(encoding="utf-8")
    return re.findall(r"```sh\n(.*?)```", doc, re.S)


def _find_doc_block(needle: str) -> str:
    matches = [block for block in _extract_doc_shell_blocks() if needle in block]
    if len(matches) != 1:
        raise AssertionError(f"expected exactly 1 sh block matching {needle!r}, got {len(matches)}")
    return matches[0]


class M5LauncherBenchVerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._class_tmp = tempfile.TemporaryDirectory()
        cls.real_merged_image = Path(cls._class_tmp.name) / "meshtastic-adv-cardputer-adv-merged.bin"
        cls.real_merged_image.write_bytes(REAL_MERGED_BYTES)
        cls.real_table_file = Path(cls._class_tmp.name) / "real-partition-table.bin"
        cls.real_table_file.write_bytes(REAL_PART_TABLE_BYTES)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._class_tmp.cleanup()
        super().tearDownClass()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _valid_attempt(
        self,
        *,
        is_ota: bool = False,
        menu_entry: str = "entered_m5launcher_3_1_0",
        header_matches: bool | None = False,
        table_sha: str = REAL_PART_TABLE_SHA,
    ) -> dict:
        item = {
            "attempt_state": "executed",
            "clean_launcher_baseline_flashed_before_attempt": True,
            "launcher_version_confirmed_on_screen": True,
            "sd_clean_fat32_verified": True,
            "sd_unifont_bin_absent": True,
            "sd_meshtastic_adv_profile_absent": True,
            "menu_action": "ota_launcherhub_install" if is_ota else "sd_install",
            "install_completed": True,
            "sd_card_removed_before_adv_boot": True,
            "boots_into_adv_ui": True,
            "first_boot_region_picker_escaped_unset": True,
            "about_version_before_cold_reboot": "1.1.2",
            "keyboard_ok_before_cold_reboot": True,
            "font_ui_before_cold_reboot": "flash",
            "ordinary_cold_boot_target": "meshtastic_adv",
            "launcher_menu_entry_on_boot": menu_entry,
            "cold_power_cycle_boots_adv": True,
            "about_version_after_cold_reboot": "1.1.2",
            "keyboard_ok_after_cold_reboot": True,
            "font_ui_after_cold_reboot": "flash",
            "littlefs_pref_persisted_across_cold_reboot": True,
            "partition_table_sha256": table_sha,
            "full_0x0_header_matches_merged": header_matches,
            "font_partition_readback_status": "verified_auf2_sha256",
            "font_partition_offset": "0x340000",
            "font_partition_size": 0x230000,
            "font_partition_readback_sha256": UNIFONT_SHA,
            "visible_non_builtin_glyph_render": "unverified_no_writes",
        }
        if is_ota:
            item["catalog_verified_before_ota"] = True
            item["catalog_displayed_version"] = "1.1.2"
        else:
            item["sd_staged_merged_sha256_verified"] = True
        return item

    def _valid_receipt(self) -> dict:
        return {
            "schema_version": 3,
            "bench_status": "executed_on_blank_spare_device",
            "recorded_at_utc": "2026-12-27T14:30:00Z",
            "hardware_model": "M5Stack Cardputer ADV",
            "device_role": "dedicated_blank_spare",
            "other_nodes_and_processes_untouched": True,
            "lora_cap_physically_removed_before_power": True,
            "mac_chip_8mb_verified_before_every_esptool_command": True,
            "zero_meshtastic_cli_or_admin_writes": True,
            "separate_attempt_directories_without_overwrite": True,
            "launcher_version": "3.1.0",
            "launcher_image_size": bench.EXPECTED_LAUNCHER_3_1_0_SIZE,
            "launcher_image_sha256": LAUNCHER_SHA,
            "target_adv_version": "1.1.2",
            "merged_image_sha256": MERGED_SHA,
            "expected_unifont_auf2_sha256": UNIFONT_SHA,
            "attempts": {
                "sd": self._valid_attempt(
                    is_ota=False,
                    menu_entry="not_enterable",
                    header_matches=True,
                ),
                "ota": self._valid_attempt(
                    is_ota=True,
                    menu_entry="entered_m5launcher_3_1_0",
                    header_matches=False,
                ),
            },
        }

    def _write_receipt(self, payload: dict, name: str = "bench-receipt.json") -> Path:
        path = self.root / name
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def _make_stub_bin(self) -> tuple[Path, Path]:
        stub_dir = self.root / "stub-bin"
        stub_dir.mkdir()
        log_path = self.root / "esptool.log"

        py_stub = stub_dir / "python3"
        py_stub.write_text(
            f"""#!/bin/sh
if [ "${{1:-}}" = "scripts/verify_m5launcher_bench.py" ] && [ "${{2:-}}" = "assert-spare-device" ]; then
  printf '{{"verified":true,"chip":"ESP32-S3","flash_size":"8MB"}}\\n'
  exit 0
fi
exec "{sys.executable}" "$@"
""",
            encoding="utf-8",
        )
        py_stub.chmod(0o755)

        esp_stub = stub_dir / "esptool"
        esp_stub.write_text(
            f"""#!/bin/sh
set -eu
echo "$*" >> "{log_path}"
cmd=""
prev=""
for arg in "$@"; do
  case "$arg" in
    erase-flash|write-flash|read-flash)
      cmd="$arg"
      break
      ;;
  esac
  prev="$arg"
done
if [ "$cmd" = "erase-flash" ]; then
  if [ "${{FAIL_ERASE:-0}}" = "1" ]; then
    exit 1
  fi
  exit 0
fi
if [ "$cmd" = "write-flash" ]; then
  exit 0
fi
if [ "$cmd" = "read-flash" ]; then
  exec "{sys.executable}" - "$@" <<'PY'
import os, pathlib, sys
args = sys.argv[1:]
idx = args.index("read-flash")
offset = int(args[idx + 1], 0)
length = int(args[idx + 2], 0)
out = pathlib.Path(args[idx + 3])
blob = pathlib.Path(os.environ["FAKE_FLASH_IMAGE"]).read_bytes()
out.write_bytes(blob[offset : offset + length])
PY
fi
exit 1
""",
            encoding="utf-8",
        )
        esp_stub.chmod(0o755)
        return stub_dir, log_path

    def test_assert_spare_device_accepts_esptool_5_3_1_column_aligned_output(self):
        result = bench.assert_spare_device_identity(
            port="/dev/cu.usbmodem101",
            expected_mac="12:34:56:78:90:AB",
            char_device_checker=lambda _p: True,
            comports_provider=lambda: [
                {"port": "/dev/cu.usbmodem101", "usb_serial": "12:34:56:78:90:ab"},
                {"port": "/dev/cu.usbmodem202", "usb_serial": "aa:bb:cc:dd:ee:ff"},
            ],
            esptool_runner=lambda _p: ESPTOOL_5_3_1_FLASH_ID_SAMPLE,
        )
        self.assertEqual(
            result,
            {"verified": True, "chip": "ESP32-S3", "flash_size": "8MB"},
        )

    def test_assert_spare_device_rejects_truncated_mac_even_on_single_space_output(self):
        esptool_called = False

        def fail_if_opened(_port: str) -> str:
            nonlocal esptool_called
            esptool_called = True
            return "Chip is ESP32-S3\nMAC: 12:34:56:78:90:ab\nDetected flash size: 8MB\n"

        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "full 6-byte colon-separated MAC",
        ):
            bench.assert_spare_device_identity(
                port="/dev/cu.usbmodem101",
                expected_mac="12:34",
                char_device_checker=lambda _p: True,
                comports_provider=lambda: [
                    {"port": "/dev/cu.usbmodem101", "usb_serial": "12:34:56:78:90:ab"}
                ],
                esptool_runner=fail_if_opened,
            )
        self.assertFalse(esptool_called)

    def test_assert_spare_device_stops_before_opening_neighbor_port_on_port_typo(self):
        esptool_called = False

        def fail_if_opened(_port: str) -> str:
            nonlocal esptool_called
            esptool_called = True
            return ESPTOOL_5_3_1_FLASH_ID_SAMPLE

        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "refusing to open or reset the port",
        ):
            bench.assert_spare_device_identity(
                port="/dev/cu.usbmodem202",
                expected_mac="12:34:56:78:90:ab",
                char_device_checker=lambda _p: True,
                comports_provider=lambda: [
                    {"port": "/dev/cu.usbmodem101", "usb_serial": "12:34:56:78:90:ab"},
                    {"port": "/dev/cu.usbmodem202", "usb_serial": "aa:bb:cc:dd:ee:ff"},
                ],
                esptool_runner=fail_if_opened,
            )
        self.assertFalse(esptool_called)

    def test_assert_spare_device_ignores_non_mac_usb_serial_containing_twelve_hex_chars(self):
        self.assertEqual(bench._normalize_usb_serial("zz-1234567890ab"), "")
        self.assertEqual(
            bench._normalize_usb_serial("12-34-56-78-90-AB"),
            "12:34:56:78:90:ab",
        )
        self.assertEqual(
            bench._normalize_usb_serial("1234567890AB"),
            "12:34:56:78:90:ab",
        )

    def test_doc_baseline_block_stops_before_erase_or_write_when_dir_exists_or_erase_fails(self):
        stub_dir, log_path = self._make_stub_bin()
        baseline_block = _find_doc_block('mkdir "$BENCH_ROOT/$ATTEMPT_NAME"')
        bench_root = self.root / "bench-run"
        bench_root.mkdir()
        (bench_root / "attempt-sd").mkdir()
        launcher_bin = self.root / "Launcher.bin"
        launcher_bin.write_bytes(b"L")

        base_env = {
            **os.environ,
            "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}",
            "BENCH_ROOT": str(bench_root),
            "SPARE_PORT": "/dev/cu.usbmodem101",
            "SPARE_MAC": "12:34:56:78:90:ab",
            "LAUNCHER_BIN": str(launcher_bin),
        }

        res_existing = subprocess.run(
            ["/bin/sh", "-c", f'ATTEMPT_NAME="attempt-sd"\n{baseline_block}'],
            cwd=ROOT,
            env=base_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(res_existing.returncode, 0)
        self.assertFalse(log_path.exists())

        res_erase_fail = subprocess.run(
            ["/bin/sh", "-c", f'ATTEMPT_NAME="attempt-ota"\n{baseline_block}'],
            cwd=ROOT,
            env={**base_env, "FAIL_ERASE": "1"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(res_erase_fail.returncode, 0)
        logged = log_path.read_text(encoding="utf-8")
        self.assertIn("erase-flash", logged)
        self.assertNotIn("write-flash", logged)

    def test_doc_blocks_populate_sd_and_ota_attempts_separately_and_pass_cli_verify(self):
        stub_dir, _log_path = self._make_stub_bin()
        sd_select = _find_doc_block('ATTEMPT_NAME="attempt-sd"')
        ota_select = _find_doc_block('ATTEMPT_NAME="attempt-ota"')
        baseline_block = _find_doc_block('mkdir "$BENCH_ROOT/$ATTEMPT_NAME"')
        table_block = _find_doc_block('read-flash 0x8000 0xc00 "$ATTEMPT_DIR/partition-table.bin"')
        font_block = _find_doc_block('read-flash "$FONT_OFFSET" 2264068 "$ATTEMPT_DIR/font-readback.bin"')
        header_block = _find_doc_block('read-flash 0x0 0x9000 "$ATTEMPT_DIR/flash-0x0-0x9000.bin"')

        bench_root = self.root / "bench-e2e"
        staged_dir = bench_root / "staged-release"
        staged_dir.mkdir(parents=True)
        staged_merged = staged_dir / "meshtastic-adv-cardputer-adv-merged.bin"
        staged_merged.write_bytes(REAL_MERGED_BYTES)
        launcher_bin = self.root / "Launcher.bin"
        launcher_bin.write_bytes(b"L")

        env = {
            **os.environ,
            "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}",
            "BENCH_ROOT": str(bench_root),
            "SPARE_PORT": "/dev/cu.usbmodem101",
            "SPARE_MAC": "12:34:56:78:90:ab",
            "LAUNCHER_BIN": str(launcher_bin),
            "FAKE_FLASH_IMAGE": str(staged_merged),
        }

        sd_script = "\n".join([sd_select, baseline_block, table_block, font_block, header_block])
        sd_run = subprocess.run(
            ["/bin/sh", "-c", sd_script],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("full_0x0_header_matches_merged=true", sd_run.stdout)

        ota_script = "\n".join([ota_select, baseline_block, table_block, font_block])
        subprocess.run(
            ["/bin/sh", "-c", ota_script],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )

        self.assertTrue((bench_root / "attempt-sd/partition-table.bin").is_file())
        self.assertTrue((bench_root / "attempt-ota/partition-table.bin").is_file())
        self.assertEqual(
            hashlib.sha256((bench_root / "attempt-ota/font-readback.bin").read_bytes()).hexdigest(),
            UNIFONT_SHA,
        )

        receipt_file = self._write_receipt(self._valid_receipt(), "e2e-receipt.json")
        stdout_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf):
            rc = bench.main(
                [
                    "verify",
                    "--receipt",
                    str(receipt_file),
                    "--adv-version",
                    "1.1.2",
                    "--expected-merged-sha256",
                    MERGED_SHA,
                    "--sd-partition-table",
                    str(bench_root / "attempt-sd/partition-table.bin"),
                    "--ota-partition-table",
                    str(bench_root / "attempt-ota/partition-table.bin"),
                    "--reference-image",
                    str(staged_merged),
                ]
            )
        self.assertEqual(rc, 0)
        parsed_out = json.loads(stdout_buf.getvalue())
        self.assertTrue(parsed_out["complete_two_path_bench"])

    def test_direct_adv_boot_with_enterable_launcher_menu_classifies_launcher_as_preserved(self):
        payload = self._valid_receipt()
        result = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(payload),
            expected_adv_version="1.1.2",
            expected_merged_sha256=MERGED_SHA,
            sd_partition_table_path=self.real_table_file,
            ota_partition_table_path=self.real_table_file,
            reference_image_path=self.real_merged_image,
            now_utc=FIXED_NOW,
        )
        self.assertTrue(result["complete_two_path_bench"])
        self.assertEqual(result["paths"]["ota"]["ordinary_cold_boot_target"], "meshtastic_adv")
        self.assertEqual(result["paths"]["ota"]["launcher_status"], "preserved")
        self.assertEqual(result["paths"]["sd"]["launcher_status"], "replaced")

    def test_not_enterable_launcher_without_0x0_proof_leaves_launcher_status_unknown(self):
        payload = self._valid_receipt()
        for hdr_match in (None, False):
            with self.subTest(hdr_match=hdr_match):
                payload["attempts"]["sd"]["launcher_menu_entry_on_boot"] = "not_enterable"
                payload["attempts"]["sd"]["full_0x0_header_matches_merged"] = hdr_match
                result = bench.verify_bench_receipt(
                    receipt_path=self._write_receipt(payload),
                    reference_image_path=self.real_merged_image,
                    now_utc=FIXED_NOW,
                )
                self.assertEqual(result["paths"]["sd"]["launcher_status"], "unknown")

    def test_verify_rejects_not_tested_launcher_menu_entry_on_executed_attempt(self):
        payload = self._valid_receipt()
        payload["attempts"]["sd"]["launcher_menu_entry_on_boot"] = "not_tested"
        payload["attempts"]["sd"]["full_0x0_header_matches_merged"] = None
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "launcher_menu_entry_on_boot must be one of \\('entered_m5launcher_3_1_0', 'not_enterable'\\)",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(payload),
                reference_image_path=self.real_merged_image,
                now_utc=FIXED_NOW,
            )

    def test_cli_single_path_mode_returns_only_requested_path_without_evaluating_other_path(self):
        payload = self._valid_receipt()
        payload["attempts"]["ota"]["partition_table_sha256"] = "a" * 64
        receipt_file = self._write_receipt(payload, "single-sd.json")

        stdout_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf):
            rc = bench.main(
                [
                    "verify",
                    "--path",
                    "sd",
                    "--receipt",
                    str(receipt_file),
                    "--sd-partition-table",
                    str(self.real_table_file),
                    "--reference-image",
                    str(self.real_merged_image),
                ]
            )
        self.assertEqual(rc, 0)
        single_out = json.loads(stdout_buf.getvalue())
        self.assertFalse(single_out["complete_two_path_bench"])
        self.assertEqual(list(single_out["paths"].keys()), ["sd"])

        with self.assertRaisesRegex(
            SystemExit,
            "attempts\\.ota\\.partition_table_sha256 .* differs from supplied partition-table dump",
        ):
            bench.main(
                [
                    "verify",
                    "--path",
                    "both",
                    "--receipt",
                    str(receipt_file),
                    "--sd-partition-table",
                    str(self.real_table_file),
                    "--ota-partition-table",
                    str(self.real_table_file),
                    "--reference-image",
                    str(self.real_merged_image),
                ]
            )

    def test_verify_rejects_truncated_or_factory_only_reference_image(self):
        truncated_img = self.root / "truncated-35840.bin"
        truncated_img.write_bytes(REAL_FACTORY_IMAGE.read_bytes()[:35840])
        receipt_file = self._write_receipt(self._valid_receipt(), "trunc-ref.json")

        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "reference merged image SHA-256 .* differs from merged_image_sha256",
        ):
            bench.verify_bench_receipt(
                receipt_path=receipt_file,
                expected_merged_sha256=MERGED_SHA,
                sd_partition_table_path=self.real_table_file,
                ota_partition_table_path=self.real_table_file,
                reference_image_path=truncated_img,
                now_utc=FIXED_NOW,
            )

        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "reference merged image SHA-256 .* differs from merged_image_sha256",
        ):
            bench.verify_bench_receipt(
                receipt_path=receipt_file,
                expected_merged_sha256=MERGED_SHA,
                sd_partition_table_path=self.real_table_file,
                ota_partition_table_path=self.real_table_file,
                reference_image_path=REAL_FACTORY_IMAGE,
                now_utc=FIXED_NOW,
            )

    def test_verify_accepts_distinct_release_images_and_rejects_single_byte_drift(self):
        next_release_mutable = bytearray(REAL_MERGED_BYTES)
        next_release_mutable[0x10040] ^= 0x5A
        next_release_bytes = bytes(next_release_mutable)
        next_release_sha = hashlib.sha256(next_release_bytes).hexdigest()
        self.assertNotEqual(next_release_sha, MERGED_SHA)

        next_release_image = self.root / "next-release-merged.bin"
        next_release_image.write_bytes(next_release_bytes)

        current_ok = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(self._valid_receipt(), "current-rel.json"),
            expected_adv_version="1.1.2",
            expected_merged_sha256=MERGED_SHA,
            sd_partition_table_path=self.real_table_file,
            ota_partition_table_path=self.real_table_file,
            reference_image_path=self.real_merged_image,
            now_utc=FIXED_NOW,
        )
        self.assertTrue(current_ok["complete_two_path_bench"])

        next_receipt = self._valid_receipt()
        next_receipt["target_adv_version"] = "1.1.3"
        next_receipt["merged_image_sha256"] = next_release_sha
        for path_key in ("sd", "ota"):
            next_receipt["attempts"][path_key]["about_version_before_cold_reboot"] = "1.1.3"
            next_receipt["attempts"][path_key]["about_version_after_cold_reboot"] = "1.1.3"
        next_receipt["attempts"]["ota"]["catalog_displayed_version"] = "1.1.3"

        next_ok = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(next_receipt, "next-rel.json"),
            expected_adv_version="1.1.3",
            expected_merged_sha256=next_release_sha,
            sd_partition_table_path=self.real_table_file,
            ota_partition_table_path=self.real_table_file,
            reference_image_path=next_release_image,
            now_utc=FIXED_NOW,
        )
        self.assertTrue(next_ok["complete_two_path_bench"])

        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "reference merged image SHA-256 .* differs from merged_image_sha256",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(self._valid_receipt(), "byte-drift.json"),
                expected_merged_sha256=MERGED_SHA,
                sd_partition_table_path=self.real_table_file,
                ota_partition_table_path=self.real_table_file,
                reference_image_path=next_release_image,
                now_utc=FIXED_NOW,
            )

        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "merged_image_sha256 .* differs from expected",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(self._valid_receipt(), "wrong-expected.json"),
                expected_merged_sha256=next_release_sha,
                sd_partition_table_path=self.real_table_file,
                ota_partition_table_path=self.real_table_file,
                reference_image_path=self.real_merged_image,
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_zero_or_mismatched_launcher_3_1_0_sha256(self):
        for bad_sha, reason in (
            ("0" * 64, "all-zero placeholder"),
            ("c" * 64, "differs from pinned"),
        ):
            with self.subTest(bad_sha=bad_sha[:8]):
                payload = self._valid_receipt()
                payload["launcher_image_sha256"] = bad_sha
                with self.assertRaisesRegex(bench.LauncherBenchVerificationError, reason):
                    bench.verify_bench_receipt(
                        receipt_path=self._write_receipt(payload),
                        now_utc=FIXED_NOW,
                    )

    def test_verify_rejects_wrong_observed_about_version_before_or_after_cold_reboot(self):
        for field in ("about_version_before_cold_reboot", "about_version_after_cold_reboot"):
            with self.subTest(field=field):
                payload = self._valid_receipt()
                payload["attempts"]["ota"][field] = "0.4.36"
                with self.assertRaisesRegex(
                    bench.LauncherBenchVerificationError,
                    rf"attempts\.ota\.{field} is '0\.4\.36', expected '1\.1\.2'",
                ):
                    bench.verify_bench_receipt(
                        receipt_path=self._write_receipt(payload),
                        now_utc=FIXED_NOW,
                    )

    def test_cold_reboot_font_drift_classifies_path_as_unsupported_with_intact_bytes(self):
        payload = self._valid_receipt()
        payload["attempts"]["ota"]["font_ui_after_cold_reboot"] = "not installed"
        result = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(payload),
            reference_image_path=self.real_merged_image,
            now_utc=FIXED_NOW,
        )
        self.assertEqual(result["paths"]["ota"]["verdict"], "unsupported")
        self.assertTrue(result["paths"]["ota"]["cold_font_drift"])
        self.assertEqual(
            result["paths"]["ota"]["font_partition_readback_status"],
            "verified_auf2_sha256",
        )

    def test_post_cold_keyboard_failure_without_flash_font_classifies_as_unsupported(self):
        no_font_table = build_esp32_partition_table(
            [("app0", bench.PARTITION_TYPE_APP, 0x10, 0x10000, 0x330000)]
        )
        no_font_sha = hashlib.sha256(no_font_table).hexdigest()
        payload = self._valid_receipt()
        sd = payload["attempts"]["sd"]
        sd["launcher_menu_entry_on_boot"] = "entered_m5launcher_3_1_0"
        sd["full_0x0_header_matches_merged"] = False
        sd["partition_table_sha256"] = no_font_sha
        sd["font_ui_before_cold_reboot"] = "not installed"
        sd["font_ui_after_cold_reboot"] = "not installed"
        sd["font_partition_readback_status"] = "absent_from_partition_table"
        sd["font_partition_offset"] = None
        sd["font_partition_size"] = None
        sd["font_partition_readback_sha256"] = None
        sd["keyboard_ok_after_cold_reboot"] = False
        result = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(payload),
            reference_image_path=self.real_merged_image,
            now_utc=FIXED_NOW,
        )
        self.assertEqual(result["paths"]["sd"]["verdict"], "unsupported")

    def test_absent_font_partition_with_healthy_cold_reboot_classifies_without_flash_font(self):
        no_font_table = build_esp32_partition_table(
            [("app0", bench.PARTITION_TYPE_APP, 0x10, 0x10000, 0x330000)]
        )
        no_font_path = self.root / "no-font-table.bin"
        no_font_path.write_bytes(no_font_table)
        payload = self._valid_receipt()
        ota = payload["attempts"]["ota"]
        ota["partition_table_sha256"] = hashlib.sha256(no_font_table).hexdigest()
        ota["font_ui_before_cold_reboot"] = "not installed"
        ota["font_ui_after_cold_reboot"] = "not installed"
        ota["font_partition_readback_status"] = "absent_from_partition_table"
        ota["font_partition_offset"] = None
        ota["font_partition_size"] = None
        ota["font_partition_readback_sha256"] = None
        result = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(payload),
            ota_partition_table_path=no_font_path,
            reference_image_path=self.real_merged_image,
            now_utc=FIXED_NOW,
        )
        self.assertEqual(
            result["paths"]["ota"]["verdict"],
            "supported_without_flash_font",
        )

    def test_partial_or_corrupt_font_partition_readback_classifies_as_unsupported(self):
        payload = self._valid_receipt()
        sd = payload["attempts"]["sd"]
        sd["font_ui_before_cold_reboot"] = "flash"
        sd["font_ui_after_cold_reboot"] = "flash"
        sd["font_partition_readback_status"] = "sha256_mismatch"
        sd["font_partition_readback_sha256"] = "d" * 64
        result = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(payload),
            reference_image_path=self.real_merged_image,
            now_utc=FIXED_NOW,
        )
        self.assertEqual(result["paths"]["sd"]["verdict"], "unsupported")
        self.assertTrue(result["paths"]["sd"]["partial_or_corrupt_font"])

    def test_verify_rejects_oversized_font_partition_exceeding_8mb_flash(self):
        payload = self._valid_receipt()
        payload["attempts"]["sd"]["font_partition_offset"] = "0x340000"
        payload["attempts"]["sd"]["font_partition_size"] = 8388608
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "exceeds 8MB flash",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(payload),
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_full_0x0_header_match_claiming_absent_font_partition(self):
        contradict_0x0 = self._valid_receipt()
        sd = contradict_0x0["attempts"]["sd"]
        sd["full_0x0_header_matches_merged"] = True
        sd["partition_table_sha256"] = REAL_PART_TABLE_SHA
        sd["font_ui_before_cold_reboot"] = "not installed"
        sd["font_ui_after_cold_reboot"] = "not installed"
        sd["font_partition_readback_status"] = "absent_from_partition_table"
        sd["font_partition_offset"] = None
        sd["font_partition_size"] = None
        sd["font_partition_readback_sha256"] = None
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "full_0x0_header_matches_merged=true",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(contradict_0x0, "bad-0x0.json"),
                reference_image_path=self.real_merged_image,
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_real_partition_table_claiming_absent_font_partition(self):
        contradict_table = self._valid_receipt()
        sd = contradict_table["attempts"]["sd"]
        sd["launcher_menu_entry_on_boot"] = "not_enterable"
        sd["full_0x0_header_matches_merged"] = False
        sd["partition_table_sha256"] = REAL_PART_TABLE_SHA
        sd["font_ui_before_cold_reboot"] = "not installed"
        sd["font_ui_after_cold_reboot"] = "not installed"
        sd["font_partition_readback_status"] = "absent_from_partition_table"
        sd["font_partition_offset"] = None
        sd["font_partition_size"] = None
        sd["font_partition_readback_sha256"] = None
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "contradicts supplied partition table where data/font exists at 0x340000",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(contradict_table, "bad-table.json"),
                reference_image_path=self.real_merged_image,
                now_utc=FIXED_NOW,
            )

    def test_parse_esp32_partition_table_rejects_truncated_dump(self):
        truncated_slice = REAL_FACTORY_IMAGE.read_bytes()[0x8000:0x8060]
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "complete 3072-byte \\(0xc00\\) dump",
        ):
            bench.parse_esp32_partition_table(truncated_slice)

    def test_parse_esp32_partition_table_rejects_missing_end_terminator(self):
        full_without_terminator = bytearray()
        for idx in range(96):
            label = f"d{idx}".encode("ascii").ljust(16, b"\x00")
            full_without_terminator.extend(
                struct.pack(
                    "<2sBBII16sI",
                    bench.PARTITION_MAGIC,
                    bench.PARTITION_TYPE_DATA,
                    0x80,
                    0x9000 + idx * 0x1000,
                    0x1000,
                    label,
                    0,
                )
            )
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "lacks an 0xff end-of-table terminator within 0xc00 bytes",
        ):
            bench.parse_esp32_partition_table(bytes(full_without_terminator))

    def test_parse_esp32_partition_table_rejects_overlapping_partitions(self):
        overlapping_nvs = build_esp32_partition_table(
            [
                ("nvs", bench.PARTITION_TYPE_DATA, 0x02, 0x9000, 0x5000),
                ("font", bench.PARTITION_TYPE_DATA, 0x82, 0x9000, 0x230000),
            ]
        )
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "overlapping ESP32 partitions",
        ):
            bench.parse_esp32_partition_table(overlapping_nvs)

    def test_parse_esp32_partition_table_parses_real_factory_image_and_relocated_layouts(self):
        parsed_real = bench.parse_esp32_partition_table(REAL_PART_TABLE_BYTES)
        self.assertTrue(parsed_real["font_partition"]["present"])
        self.assertEqual(parsed_real["font_partition"]["offset_hex"], "0x340000")
        self.assertEqual(parsed_real["font_partition"]["size"], 0x230000)
        self.assertTrue(parsed_real["font_partition"]["supports_auf2"])

        relocated = build_esp32_partition_table(
            [
                ("nvs", bench.PARTITION_TYPE_DATA, 0x02, 0x9000, 0x5000),
                ("app0", bench.PARTITION_TYPE_APP, 0x10, 0x10000, 0x400000),
                ("font", bench.PARTITION_TYPE_DATA, 0x82, 0x410000, 0x240000),
            ]
        )
        parsed_reloc = bench.parse_esp32_partition_table(relocated)
        self.assertTrue(parsed_reloc["md5_verified"])
        self.assertEqual(parsed_reloc["font_partition"]["offset_hex"], "0x410000")

    def test_init_receipt_refuses_overwrite_and_unexecuted_or_incomplete_attempts_fail_closed(self):
        template_path = self.root / "starter.json"
        bench.write_exclusive_template(
            output_path=template_path,
            adv_version="1.1.2",
            merged_sha256=MERGED_SHA,
        )
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "refusing to overwrite existing bench receipt",
        ):
            bench.write_exclusive_template(
                output_path=template_path,
                adv_version="1.1.2",
                merged_sha256=MERGED_SHA,
            )
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "has not been physically executed",
        ):
            bench.verify_bench_receipt(receipt_path=template_path, now_utc=FIXED_NOW)

        for state in ("not_executed", "incomplete"):
            with self.subTest(attempt_state=state):
                payload = self._valid_receipt()
                payload["attempts"]["ota"]["attempt_state"] = state
                with self.assertRaisesRegex(
                    bench.LauncherBenchVerificationError,
                    "not a completed hardware observation",
                ):
                    bench.verify_bench_receipt(
                        receipt_path=self._write_receipt(payload, f"state-{state}.json"),
                        now_utc=FIXED_NOW,
                    )

        partial = self._valid_receipt()
        partial["attempts"]["ota"]["attempt_state"] = "not_executed"
        single = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(partial, "sd-only.json"),
            required_paths=("sd",),
            now_utc=FIXED_NOW,
        )
        self.assertFalse(single["complete_two_path_bench"])
        self.assertEqual(list(single["paths"].keys()), ["sd"])

    def test_contradictory_failed_attempt_is_rejected_while_consistent_boot_failure_is_classified(self):
        contradictory = self._valid_receipt()
        sd = contradictory["attempts"]["sd"]
        sd["install_completed"] = False
        sd["boots_into_adv_ui"] = False
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "cannot report cold_power_cycle_boots_adv=true when install_completed=false",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(contradictory, "contradict-cold.json"),
                now_utc=FIXED_NOW,
            )

        no_font_table = build_esp32_partition_table(
            [("app0", bench.PARTITION_TYPE_APP, 0x10, 0x10000, 0x330000)]
        )
        honest_fail = self._valid_receipt()
        sd_fail = honest_fail["attempts"]["sd"]
        sd_fail["boots_into_adv_ui"] = False
        sd_fail["first_boot_region_picker_escaped_unset"] = None
        sd_fail["about_version_before_cold_reboot"] = None
        sd_fail["keyboard_ok_before_cold_reboot"] = None
        sd_fail["font_ui_before_cold_reboot"] = None
        sd_fail["ordinary_cold_boot_target"] = "boot_failed"
        sd_fail["launcher_menu_entry_on_boot"] = "not_enterable"
        sd_fail["cold_power_cycle_boots_adv"] = False
        sd_fail["about_version_after_cold_reboot"] = None
        sd_fail["keyboard_ok_after_cold_reboot"] = None
        sd_fail["font_ui_after_cold_reboot"] = None
        sd_fail["littlefs_pref_persisted_across_cold_reboot"] = None
        sd_fail["full_0x0_header_matches_merged"] = False
        sd_fail["partition_table_sha256"] = hashlib.sha256(no_font_table).hexdigest()
        sd_fail["font_partition_readback_status"] = "absent_from_partition_table"
        sd_fail["font_partition_offset"] = None
        sd_fail["font_partition_size"] = None
        sd_fail["font_partition_readback_sha256"] = None
        verified_fail = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(honest_fail, "honest-fail.json"),
            reference_image_path=self.real_merged_image,
            now_utc=FIXED_NOW,
        )
        self.assertTrue(verified_fail["complete_two_path_bench"])
        self.assertEqual(verified_fail["paths"]["sd"]["verdict"], "unsupported")

    def test_verify_rejects_extra_free_text_root_keys(self):
        extra_field = self._valid_receipt()
        extra_field["notes"] = "free-form text is not allowed"
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "unsupported extra keys",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(extra_field, "extra.json"),
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_linux_ttyusb_serial_path_in_receipt_strings(self):
        tty_usb = self._valid_receipt()
        tty_usb["attempts"]["sd"]["menu_action"] = "SD on /dev/ttyUSB0"
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "serial device path",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(tty_usb, "ttyusb0.json"),
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_unverified_sd_full_flash_and_enforces_sd_removal_on_enterable_launcher(self):
        unverified_full_flash = self._valid_receipt()
        unverified_full_flash["attempts"]["sd"]["menu_action"] = "sd_full_flash"
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "attempts\\.sd\\.menu_action must be one of \\('sd_install',\\)",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(unverified_full_flash, "full-flash.json"),
                now_utc=FIXED_NOW,
            )

        missed_enter = self._valid_receipt()
        missed_enter["attempts"]["sd"]["launcher_menu_entry_on_boot"] = "entered_m5launcher_3_1_0"
        missed_enter["attempts"]["sd"]["full_0x0_header_matches_merged"] = False
        missed_enter["attempts"]["sd"]["sd_card_removed_before_adv_boot"] = False
        with self.assertRaisesRegex(
            bench.LauncherBenchVerificationError,
            "sd_card_removed_before_adv_boot must be true",
        ):
            bench.verify_bench_receipt(
                receipt_path=self._write_receipt(missed_enter, "missed-enter.json"),
                now_utc=FIXED_NOW,
            )

        auto_reboot_0x0 = self._valid_receipt()
        auto_reboot_0x0["attempts"]["sd"]["sd_card_removed_before_adv_boot"] = False
        verified_0x0 = bench.verify_bench_receipt(
            receipt_path=self._write_receipt(auto_reboot_0x0, "0x0-reboot.json"),
            reference_image_path=self.real_merged_image,
            now_utc=FIXED_NOW,
        )
        self.assertEqual(verified_0x0["paths"]["sd"]["launcher_status"], "replaced")

    def test_cli_verify_requires_live_partition_tables_and_existing_reference_image(self):
        receipt_file = self._write_receipt(self._valid_receipt(), "cli.json")
        with self.assertRaisesRegex(SystemExit, "--sd-partition-table is required"):
            bench.main(
                [
                    "verify",
                    "--receipt",
                    str(receipt_file),
                    "--reference-image",
                    str(self.real_merged_image),
                ]
            )
        with self.assertRaisesRegex(
            SystemExit,
            "reference merged image must be a regular non-symlink file",
        ):
            bench.main(
                [
                    "verify",
                    "--receipt",
                    str(receipt_file),
                    "--sd-partition-table",
                    str(self.real_table_file),
                    "--ota-partition-table",
                    str(self.real_table_file),
                    "--reference-image",
                    str(self.root / "missing-merged.bin"),
                ]
            )

    def test_bench_protocol_doc_has_safe_shell_blocks_and_complete_receipt_instructions(self):
        doc = (ROOT / "hil/m5launcher-bench.md").read_text(encoding="utf-8")
        for required_literal in (
            "No physical `M5Launcher 3.1.0` bench run is claimed",
            "executed_on_blank_spare_device",
            "recorded_at_utc",
            "sd_install",
            "ota_launcherhub_install",
            "Enter",
        ):
            self.assertIn(required_literal, doc)
        for forbidden_literal in (
            "--set-owner",
            "meshtastic --port",
            "0x0..0x20000",
            "FromRadio",
            "sd_full_flash",
        ):
            self.assertNotIn(forbidden_literal, doc)
        shell_blocks = _extract_doc_shell_blocks()
        self.assertEqual(len(shell_blocks), 10)
        for block in shell_blocks:
            self.assertIsNone(
                re.search(r"<[A-Za-z0-9_-]+>", block),
                f"unsafe <placeholder> in sh block:\n{block}",
            )


if __name__ == "__main__":
    unittest.main()
