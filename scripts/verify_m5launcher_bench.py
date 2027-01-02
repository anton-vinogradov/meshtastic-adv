#!/usr/bin/env python3
"""Verify spare ESP32-S3 identity, live 0x8000 partition layout, and M5Launcher bench receipts."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
from pathlib import Path


SCHEMA_VERSION = 3
EXECUTED_STATUS = "executed_on_blank_spare_device"
TEMPLATE_STATUS = "template_not_executed"
EXPECTED_HARDWARE_MODEL = "M5Stack Cardputer ADV"
EXPECTED_USB_VID = 0x303A
EXPECTED_USB_PID = 0x1001
EXPECTED_CHIP = "ESP32-S3"
EXPECTED_FLASH_SIZE = "8MB"

EXPECTED_LAUNCHER_3_1_0_VERSION = "3.1.0"
EXPECTED_LAUNCHER_3_1_0_ASSET = "Launcher-m5stack-cardputer.bin"
EXPECTED_LAUNCHER_3_1_0_SIZE = 1_386_928
EXPECTED_LAUNCHER_3_1_0_SHA256 = (
    "5f3f74c8db15e83af428aaed6e51bfe7d7d2b11f555838293a4e13e18fecb25a"
)

EXPECTED_UNIFONT_AUF1_SIZE = 4 + 65536 * 33
EXPECTED_UNIFONT_AUF2_SIZE = 2_264_068
EXPECTED_UNIFONT_AUF2_SHA256 = (
    "8b01cfee4f3ce422942f6db33634fb44885eddb570d3a923b5107823e7277ffa"
)


def _default_expected_unifont_sha256() -> str:
    repo_unifont = Path(__file__).resolve().parents[1] / "docs/unifont.bin"
    if repo_unifont.is_file() and not repo_unifont.is_symlink():
        return hashlib.sha256(repo_unifont.read_bytes()).hexdigest()
    return EXPECTED_UNIFONT_AUF2_SHA256

FLASH_SIZE_BYTES = 0x800000
MIN_PARTITION_OFFSET = 0x9000
APP_PARTITION_ALIGNMENT = 0x10000
DATA_PARTITION_ALIGNMENT = 0x1000
PARTITION_TABLE_BYTES = 0xC00
PARTITION_ENTRY_BYTES = 32
PARTITION_MAGIC = b"\xaa\x50"
PARTITION_MD5_MAGIC = b"\xeb\xeb"
PARTITION_TYPE_APP = 0x00
PARTITION_TYPE_DATA = 0x01
MAX_RECEIPT_BYTES = 64 * 1024

ALLOWED_ATTEMPT_STATES = ("not_executed", "incomplete", "executed")
ALLOWED_SD_MENU_ACTIONS = ("sd_install",)
ALLOWED_OTA_MENU_ACTIONS = ("ota_launcherhub_install",)
ALLOWED_FONT_UI_VALUES = ("flash", "not installed")
ALLOWED_COLD_BOOT_TARGETS = ("meshtastic_adv", "m5launcher_menu", "boot_failed")
ALLOWED_MENU_ENTRY_RESULTS = ("entered_m5launcher_3_1_0", "not_enterable", "not_tested")
EXECUTED_MENU_ENTRY_RESULTS = ("entered_m5launcher_3_1_0", "not_enterable")
ALLOWED_FONT_READBACK_STATUSES = (
    "verified_auf2_sha256",
    "absent_from_partition_table",
    "partition_too_small",
    "sha256_mismatch",
)
ALLOWED_VISIBLE_GLYPH_STATUSES = (
    "unverified_no_writes",
    "rendered",
    "missing_or_corrupt",
)

ROOT_KEYS = frozenset(
    {
        "schema_version",
        "bench_status",
        "recorded_at_utc",
        "hardware_model",
        "device_role",
        "other_nodes_and_processes_untouched",
        "lora_cap_physically_removed_before_power",
        "mac_chip_8mb_verified_before_every_esptool_command",
        "zero_meshtastic_cli_or_admin_writes",
        "separate_attempt_directories_without_overwrite",
        "launcher_version",
        "launcher_image_size",
        "launcher_image_sha256",
        "target_adv_version",
        "merged_image_sha256",
        "expected_unifont_auf2_sha256",
        "attempts",
    }
)
BASE_ATTEMPT_KEYS = frozenset(
    {
        "attempt_state",
        "clean_launcher_baseline_flashed_before_attempt",
        "launcher_version_confirmed_on_screen",
        "sd_clean_fat32_verified",
        "sd_unifont_bin_absent",
        "sd_meshtastic_adv_profile_absent",
        "menu_action",
        "install_completed",
        "sd_card_removed_before_adv_boot",
        "boots_into_adv_ui",
        "first_boot_region_picker_escaped_unset",
        "about_version_before_cold_reboot",
        "keyboard_ok_before_cold_reboot",
        "font_ui_before_cold_reboot",
        "ordinary_cold_boot_target",
        "launcher_menu_entry_on_boot",
        "cold_power_cycle_boots_adv",
        "about_version_after_cold_reboot",
        "keyboard_ok_after_cold_reboot",
        "font_ui_after_cold_reboot",
        "littlefs_pref_persisted_across_cold_reboot",
        "partition_table_sha256",
        "full_0x0_header_matches_merged",
        "font_partition_readback_status",
        "font_partition_offset",
        "font_partition_size",
        "font_partition_readback_sha256",
        "visible_non_builtin_glyph_render",
    }
)
SD_ATTEMPT_KEYS = BASE_ATTEMPT_KEYS | frozenset({"sd_staged_merged_sha256_verified"})
OTA_ATTEMPT_KEYS = BASE_ATTEMPT_KEYS | frozenset(
    {"catalog_verified_before_ota", "catalog_displayed_version"}
)

STABLE_VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HEX_OFFSET_RE = re.compile(r"^0x[0-9a-f]{4,6}$")
UTC_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
FULL_MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5}$")
CONTIGUOUS_MAC_RE = re.compile(r"^[0-9a-fA-F]{12}$")

ESPTOOL_CHIP_LINE_RE = re.compile(
    r"^(?:Chip type:|Chip is)\s+([A-Za-z0-9-]+)(?:\s|\(|$)",
    re.MULTILINE,
)
ESPTOOL_MAC_LINE_RE = re.compile(
    r"^MAC:\s+([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\s*$",
    re.MULTILINE,
)
ESPTOOL_FLASH_SIZE_LINE_RE = re.compile(
    r"^Detected flash size:\s+(\S+)\s*$",
    re.MULTILINE,
)

SERIAL_PATH_RE = re.compile(
    r"(?:/dev/(?:cu|tty)[A-Za-z0-9_.-]+|\bCOM[0-9]+\b)",
    re.IGNORECASE,
)
MAC_ADDR_RE = re.compile(r"\b[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}\b")
NODE_ID_RE = re.compile(r"![0-9a-fA-F]{8}\b")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
CHANNEL_URL_RE = re.compile(r"meshtastic\.org/e/#", re.IGNORECASE)
PRIVATE_KEY_TEXT_RE = re.compile(r"\bprivate_?key\b", re.IGNORECASE)


class LauncherBenchVerificationError(RuntimeError):
    """Raised when device identity, partition layout, or bench receipt checks fail."""


def _is_bool(value: object) -> bool:
    return isinstance(value, bool)


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_mac(raw_mac: str) -> str:
    cleaned = str(raw_mac).strip()
    if not FULL_MAC_RE.fullmatch(cleaned):
        raise LauncherBenchVerificationError(
            "expected a full 6-byte colon-separated MAC address (aa:bb:cc:dd:ee:ff)"
        )
    lowered = cleaned.replace("-", ":").lower()
    if lowered in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
        raise LauncherBenchVerificationError("refusing all-zero or broadcast MAC address")
    return lowered


def _normalize_usb_serial(raw_serial: str) -> str:
    cleaned = str(raw_serial).strip()
    if FULL_MAC_RE.fullmatch(cleaned):
        return cleaned.replace("-", ":").lower()
    if CONTIGUOUS_MAC_RE.fullmatch(cleaned):
        lowered = cleaned.lower()
        return ":".join(lowered[i : i + 2] for i in range(0, 12, 2))
    return ""


def _find_esptool_cmd() -> list[str]:
    configured = os.environ.get("ESPTOOL")
    if configured:
        resolved = shutil.which(configured) or (configured if Path(configured).is_file() else None)
        if resolved:
            return [resolved]
    if importlib.util.find_spec("esptool") is not None:
        return [sys.executable, "-m", "esptool"]
    resolved = shutil.which("esptool") or shutil.which("esptool.py")
    if resolved:
        return [resolved]
    raise LauncherBenchVerificationError("esptool not found in environment")


def _default_usb_comports() -> list[dict[str, object]]:
    try:
        from serial.tools import list_ports
    except ImportError as error:
        raise LauncherBenchVerificationError(
            "pyserial is required to verify USB descriptors before opening any serial port"
        ) from error
    visible: list[dict[str, object]] = []
    for item in list_ports.comports():
        if (
            getattr(item, "vid", None) != EXPECTED_USB_VID
            or getattr(item, "pid", None) != EXPECTED_USB_PID
            or not getattr(item, "serial_number", None)
        ):
            continue
        visible.append(
            {
                "port": str(item.device),
                "usb_serial": _normalize_usb_serial(str(item.serial_number)),
            }
        )
    return visible


def parse_esptool_flash_id_output(output: str) -> dict[str, str]:
    chip_matches = ESPTOOL_CHIP_LINE_RE.findall(output)
    mac_matches = ESPTOOL_MAC_LINE_RE.findall(output)
    size_matches = ESPTOOL_FLASH_SIZE_LINE_RE.findall(output)
    if not chip_matches:
        raise LauncherBenchVerificationError("esptool flash-id output is missing Chip type line")
    if not mac_matches:
        raise LauncherBenchVerificationError("esptool flash-id output is missing full MAC line")
    if not size_matches:
        raise LauncherBenchVerificationError(
            "esptool flash-id output is missing Detected flash size line"
        )
    return {
        "chip": chip_matches[-1].strip(),
        "mac": mac_matches[-1].strip().lower(),
        "flash_size": size_matches[-1].strip(),
    }


def assert_spare_device_identity(
    *,
    port: str,
    expected_mac: str,
    comports_provider=None,
    char_device_checker=None,
    esptool_runner=None,
) -> dict[str, object]:
    target_mac = normalize_mac(expected_mac)
    target_port = str(port).strip()
    if not target_port:
        raise LauncherBenchVerificationError("serial port path is empty")

    check_char = char_device_checker or (
        lambda candidate: Path(candidate).exists()
        and stat.S_ISCHR(os.stat(candidate).st_mode)
    )
    if not check_char(target_port):
        raise LauncherBenchVerificationError(
            "requested serial port does not exist or is not a character device"
        )

    # Check passive OS USB descriptors BEFORE invoking esptool so a port typo
    # never opens or resets a neighboring USB device.
    list_usb = comports_provider or _default_usb_comports
    visible = list_usb()
    matching = [item for item in visible if item.get("usb_serial") == target_mac]
    if len(matching) != 1:
        raise LauncherBenchVerificationError(
            f"spare device USB descriptor is not uniquely attached "
            f"(matching={len(matching)}, visible_esp32s3_usb={len(visible)})"
        )
    descriptor_port = str(matching[0].get("port") or "")
    def _canon_macos_serial(p: str) -> str:
        return p.replace("/dev/tty.", "/dev/cu.", 1) if p.startswith("/dev/tty.") else p

    if _canon_macos_serial(descriptor_port) != _canon_macos_serial(target_port):
        raise LauncherBenchVerificationError(
            "requested serial port does not match the USB descriptor for the expected spare MAC; "
            "refusing to open or reset the port"
        )

    run_flash_id = esptool_runner or (
        lambda p: subprocess.run(
            [*_find_esptool_cmd(), "--chip", "esp32s3", "--port", p, "flash-id"],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ).stdout
    )
    try:
        raw_out = run_flash_id(target_port)
    except subprocess.CalledProcessError as error:
        raise LauncherBenchVerificationError(
            f"esptool flash-id failed with exit code {error.returncode}"
        ) from None

    parsed = parse_esptool_flash_id_output(raw_out)
    if parsed["chip"] != EXPECTED_CHIP:
        raise LauncherBenchVerificationError(
            f"unexpected chip type {parsed['chip']!r}, expected {EXPECTED_CHIP!r}"
        )
    if parsed["flash_size"] != EXPECTED_FLASH_SIZE:
        raise LauncherBenchVerificationError(
            f"unexpected flash size {parsed['flash_size']!r}, expected {EXPECTED_FLASH_SIZE!r}"
        )
    if parsed["mac"] != target_mac:
        raise LauncherBenchVerificationError(
            "esptool flash-id MAC did not match expected spare MAC"
        )
    return {
        "verified": True,
        "chip": EXPECTED_CHIP,
        "flash_size": EXPECTED_FLASH_SIZE,
    }


def _require_exact_keys(
    mapping: dict[str, object],
    expected_keys: frozenset[str],
    label: str,
) -> None:
    actual = set(mapping.keys())
    missing = sorted(expected_keys - actual)
    extra = sorted(actual - expected_keys)
    if missing:
        raise LauncherBenchVerificationError(
            f"{label} is missing required keys: {missing!r}"
        )
    if extra:
        raise LauncherBenchVerificationError(
            f"{label} contains unsupported extra keys: {extra!r}"
        )


def _require_true(mapping: dict[str, object], key: str, label: str) -> None:
    if mapping.get(key) is not True:
        raise LauncherBenchVerificationError(f"{label} requires {key} == true")


def _validate_non_zero_sha256(raw_value: object, label: str) -> str:
    if not isinstance(raw_value, str):
        raise LauncherBenchVerificationError(f"{label} must be a 64-char hex string")
    digest = raw_value.strip().lower()
    if not SHA256_RE.fullmatch(digest) or digest == "0" * 64:
        raise LauncherBenchVerificationError(
            f"{label} is invalid or unpopulated all-zero placeholder: {raw_value!r}"
        )
    return digest


def _scan_strings_for_private_data(node: object, path: str = "root") -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            _scan_strings_for_private_data(value, f"{path}.{key}")
        return
    if isinstance(node, list):
        for idx, item in enumerate(node):
            _scan_strings_for_private_data(item, f"{path}[{idx}]")
        return
    if isinstance(node, str):
        if SERIAL_PATH_RE.search(node):
            raise LauncherBenchVerificationError(
                f"serial device path must not appear in bench receipt at {path}"
            )
        if MAC_ADDR_RE.search(node):
            raise LauncherBenchVerificationError(
                f"device MAC address must not appear in bench receipt at {path}"
            )
        if NODE_ID_RE.search(node):
            raise LauncherBenchVerificationError(
                f"mesh node ID must not appear in bench receipt at {path}"
            )
        if IPV4_RE.search(node):
            raise LauncherBenchVerificationError(
                f"IPv4 address must not appear in bench receipt at {path}"
            )
        if CHANNEL_URL_RE.search(node) or PRIVATE_KEY_TEXT_RE.search(node):
            raise LauncherBenchVerificationError(
                f"secret channel URL or private key marker must not appear in bench receipt at {path}"
            )


def _parse_utc(raw_value: object) -> datetime:
    if not isinstance(raw_value, str) or not UTC_TIMESTAMP_RE.fullmatch(raw_value):
        raise LauncherBenchVerificationError(
            f"recorded_at_utc must be a real UTC timestamp YYYY-MM-DDTHH:MM:SSZ, got {raw_value!r}"
        )
    try:
        return datetime.strptime(raw_value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError as error:
        raise LauncherBenchVerificationError(
            f"invalid recorded_at_utc timestamp: {raw_value!r}"
        ) from error


def parse_esp32_partition_table(raw: bytes) -> dict[str, object]:
    if len(raw) != PARTITION_TABLE_BYTES:
        raise LauncherBenchVerificationError(
            f"ESP32 partition table snapshot must be a complete {PARTITION_TABLE_BYTES}-byte "
            f"(0xc00) dump from 0x8000, got {len(raw)} bytes"
        )

    entries: list[dict[str, object]] = []
    raw_entries = bytearray()
    md5_verified = False
    saw_terminator = False
    terminator_pos = PARTITION_TABLE_BYTES

    for pos in range(0, len(raw), PARTITION_ENTRY_BYTES):
        record = raw[pos : pos + PARTITION_ENTRY_BYTES]
        if record == b"\xff" * PARTITION_ENTRY_BYTES:
            saw_terminator = True
            terminator_pos = pos + PARTITION_ENTRY_BYTES
            break
        if record[:2] == PARTITION_MD5_MAGIC:
            if md5_verified:
                raise LauncherBenchVerificationError(
                    "ESP32 partition table contains duplicate MD5 trailer records"
                )
            if record[2:16] != b"\xff" * 14:
                raise LauncherBenchVerificationError(
                    "ESP32 partition table MD5 record has invalid reserved bytes"
                )
            expected_md5 = record[16:32]
            actual_md5 = hashlib.md5(bytes(raw_entries)).digest()
            if actual_md5 != expected_md5:
                raise LauncherBenchVerificationError(
                    "ESP32 partition table failed MD5 integrity check"
                )
            md5_verified = True
            continue
        if md5_verified:
            raise LauncherBenchVerificationError(
                "ESP32 partition table contains entries after MD5 trailer"
            )
        if record[:2] != PARTITION_MAGIC:
            raise LauncherBenchVerificationError(
                f"invalid ESP32 partition magic at slot {pos // PARTITION_ENTRY_BYTES}: "
                f"{record[:2].hex()}"
            )
        _magic, ptype, subtype, offset, size, raw_name, flags = struct.unpack(
            "<2sBBII16sI", record
        )
        raw_label = raw_name.split(b"\x00", 1)[0]
        try:
            label = raw_label.decode("ascii")
        except UnicodeDecodeError as error:
            raise LauncherBenchVerificationError(
                "ESP32 partition label is not valid ASCII"
            ) from error
        if not label:
            raise LauncherBenchVerificationError("ESP32 partition entry has an empty label")
        if size <= 0:
            raise LauncherBenchVerificationError(
                f"partition {label!r} must have a positive size, got {size}"
            )
        if offset < MIN_PARTITION_OFFSET:
            raise LauncherBenchVerificationError(
                f"partition {label!r} offset {hex(offset)} overlaps bootloader/partition-table area (< 0x9000)"
            )
        required_align = (
            APP_PARTITION_ALIGNMENT
            if ptype == PARTITION_TYPE_APP
            else DATA_PARTITION_ALIGNMENT
        )
        if offset % required_align != 0:
            raise LauncherBenchVerificationError(
                f"partition {label!r} offset {hex(offset)} is not aligned to {hex(required_align)}"
            )
        if offset + size > FLASH_SIZE_BYTES:
            raise LauncherBenchVerificationError(
                f"partition {label!r} ({hex(offset)} + {hex(size)}) exceeds 8MB flash"
            )
        raw_entries.extend(record)
        entries.append(
            {
                "label": label,
                "type": ptype,
                "subtype": subtype,
                "offset": offset,
                "offset_hex": hex(offset),
                "size": size,
                "size_hex": hex(size),
                "flags": flags,
            }
        )

    if not saw_terminator:
        raise LauncherBenchVerificationError(
            "ESP32 partition table lacks an 0xff end-of-table terminator within 0xc00 bytes"
        )
    trailing = raw[terminator_pos:]
    if trailing != b"\xff" * len(trailing):
        raise LauncherBenchVerificationError(
            "ESP32 partition table contains non-0xff bytes after end-of-table terminator"
        )
    if not entries:
        raise LauncherBenchVerificationError("ESP32 partition table contains no entries")

    seen_type_labels: set[tuple[int, str]] = set()
    for item in entries:
        pair = (int(item["type"]), str(item["label"]))
        if pair in seen_type_labels:
            raise LauncherBenchVerificationError(
                f"ESP32 partition table contains duplicate (type={pair[0]}, label={pair[1]!r})"
            )
        seen_type_labels.add(pair)

    ordered = sorted(entries, key=lambda item: int(item["offset"]))
    for prev_item, next_item in zip(ordered, ordered[1:]):
        prev_end = int(prev_item["offset"]) + int(prev_item["size"])
        next_start = int(next_item["offset"])
        if prev_end > next_start:
            raise LauncherBenchVerificationError(
                f"overlapping ESP32 partitions: {prev_item['label']!r} "
                f"({prev_item['offset_hex']}..{hex(prev_end)}) overlaps "
                f"{next_item['label']!r} ({next_item['offset_hex']})"
            )

    nvs_overlaps_header_slice = any(
        int(item["type"]) == PARTITION_TYPE_DATA
        and int(item["subtype"]) in (0x02, 0x04)
        and int(item["offset"]) < 0x20000
        and int(item["offset"]) + int(item["size"]) > 0x10000
        for item in entries
    )

    font_candidates = [
        item
        for item in entries
        if item["type"] == PARTITION_TYPE_DATA and item["label"] == "font"
    ]
    font_info: dict[str, object]
    if not font_candidates:
        font_info = {
            "present": False,
            "offset": None,
            "offset_hex": None,
            "size": None,
            "supports_auf1": False,
            "supports_auf2": False,
            "auf2_read_length": None,
        }
    else:
        first_font = font_candidates[0]
        f_size = int(first_font["size"])
        f_offset = int(first_font["offset"])
        supports_auf2 = f_size >= EXPECTED_UNIFONT_AUF2_SIZE
        font_info = {
            "present": True,
            "subtype": first_font["subtype"],
            "offset": f_offset,
            "offset_hex": hex(f_offset),
            "size": f_size,
            "supports_auf1": f_size >= EXPECTED_UNIFONT_AUF1_SIZE,
            "supports_auf2": supports_auf2,
            "auf2_read_length": EXPECTED_UNIFONT_AUF2_SIZE if supports_auf2 else None,
        }

    return {
        "table_sha256": hashlib.sha256(raw).hexdigest(),
        "md5_verified": md5_verified,
        "safe_for_0x10000_app_header_slice": not nvs_overlaps_header_slice,
        "partitions": entries,
        "font_partition": font_info,
    }


def _bind_attempt_to_parsed_table(
    *,
    label: str,
    parsed_table: dict[str, object],
    table_sha: str,
    readback_status: str,
    font_offset: object,
    font_size: object,
) -> None:
    if parsed_table["table_sha256"] != table_sha:
        raise LauncherBenchVerificationError(
            f"{label}.partition_table_sha256 {table_sha} differs from supplied partition-table dump "
            f"({parsed_table['table_sha256']})"
        )
    fp = parsed_table["font_partition"]
    assert isinstance(fp, dict)
    if not fp["present"]:
        if readback_status != "absent_from_partition_table":
            raise LauncherBenchVerificationError(
                f"{label}.font_partition_readback_status={readback_status!r} contradicts "
                "supplied partition table where data/font is absent"
            )
        return

    if not fp["supports_auf2"]:
        if readback_status != "partition_too_small":
            raise LauncherBenchVerificationError(
                f"{label}.font_partition_readback_status={readback_status!r} contradicts "
                "undersized data/font partition in supplied partition table"
            )
    elif readback_status not in ("verified_auf2_sha256", "sha256_mismatch"):
        raise LauncherBenchVerificationError(
            f"{label}.font_partition_readback_status={readback_status!r} contradicts "
            f"supplied partition table where data/font exists at {fp['offset_hex']} (size={fp['size']})"
        )

    if font_offset != fp["offset_hex"] or font_size != fp["size"]:
        raise LauncherBenchVerificationError(
            f"{label} font_partition_offset/size ({font_offset!r}, {font_size!r}) differs from "
            f"supplied partition table ({fp['offset_hex']!r}, {fp['size']!r})"
        )


def _validate_attempt(
    *,
    path_name: str,
    attempt: object,
    target_adv_version: str,
    expected_unifont_sha256: str,
    attempt_partition_table_bytes: bytes | None = None,
    reference_partition_table_parsed: dict[str, object] | None = None,
) -> dict[str, object]:
    label = f"attempts.{path_name}"
    if not isinstance(attempt, dict):
        raise LauncherBenchVerificationError(f"{label} must be a JSON object")

    expected_keys = OTA_ATTEMPT_KEYS if path_name == "ota" else SD_ATTEMPT_KEYS
    _require_exact_keys(attempt, expected_keys, label)

    state = attempt.get("attempt_state")
    if state not in ALLOWED_ATTEMPT_STATES:
        raise LauncherBenchVerificationError(
            f"{label}.attempt_state must be one of {ALLOWED_ATTEMPT_STATES!r}, got {state!r}"
        )
    if state != "executed":
        raise LauncherBenchVerificationError(
            f"{label} is not a completed hardware observation (attempt_state={state!r})"
        )

    _require_true(attempt, "clean_launcher_baseline_flashed_before_attempt", label)
    _require_true(attempt, "launcher_version_confirmed_on_screen", label)
    _require_true(attempt, "sd_clean_fat32_verified", label)
    _require_true(attempt, "sd_unifont_bin_absent", label)
    _require_true(attempt, "sd_meshtastic_adv_profile_absent", label)

    allowed_actions = (
        ALLOWED_OTA_MENU_ACTIONS if path_name == "ota" else ALLOWED_SD_MENU_ACTIONS
    )
    menu_action = attempt.get("menu_action")
    if menu_action not in allowed_actions:
        raise LauncherBenchVerificationError(
            f"{label}.menu_action must be one of {allowed_actions!r}, got {menu_action!r}"
        )

    if path_name == "sd":
        _require_true(attempt, "sd_staged_merged_sha256_verified", label)
    else:
        _require_true(attempt, "catalog_verified_before_ota", label)
        shown_ver = attempt.get("catalog_displayed_version")
        if shown_ver != target_adv_version:
            raise LauncherBenchVerificationError(
                f"{label}.catalog_displayed_version is {shown_ver!r}, expected {target_adv_version!r}"
            )

    for required_bool in (
        "install_completed",
        "sd_card_removed_before_adv_boot",
        "boots_into_adv_ui",
        "cold_power_cycle_boots_adv",
    ):
        if not _is_bool(attempt.get(required_bool)):
            raise LauncherBenchVerificationError(f"{label}.{required_bool} must be a boolean")

    install_ok = bool(attempt["install_completed"])
    sd_removed = bool(attempt["sd_card_removed_before_adv_boot"])
    warm_boots = bool(attempt["boots_into_adv_ui"])
    cold_boots = bool(attempt["cold_power_cycle_boots_adv"])

    warm_region_esc = attempt.get("first_boot_region_picker_escaped_unset")
    warm_about = attempt.get("about_version_before_cold_reboot")
    warm_kbd = attempt.get("keyboard_ok_before_cold_reboot")
    warm_font = attempt.get("font_ui_before_cold_reboot")

    if not install_ok and warm_boots:
        raise LauncherBenchVerificationError(
            f"{label} cannot report boots_into_adv_ui=true when install_completed=false"
        )
    if not install_ok and cold_boots:
        raise LauncherBenchVerificationError(
            f"{label} cannot report cold_power_cycle_boots_adv=true when install_completed=false"
        )

    if warm_boots:
        if warm_region_esc is not True:
            raise LauncherBenchVerificationError(
                f"{label}.first_boot_region_picker_escaped_unset must be true when warm boot succeeded"
            )
        if warm_about != target_adv_version:
            raise LauncherBenchVerificationError(
                f"{label}.about_version_before_cold_reboot is {warm_about!r}, expected {target_adv_version!r}"
            )
        if not _is_bool(warm_kbd):
            raise LauncherBenchVerificationError(
                f"{label}.keyboard_ok_before_cold_reboot must be a boolean when warm boot succeeded"
            )
        if warm_font not in ALLOWED_FONT_UI_VALUES:
            raise LauncherBenchVerificationError(
                f"{label}.font_ui_before_cold_reboot must be one of {ALLOWED_FONT_UI_VALUES!r}, got {warm_font!r}"
            )
    else:
        for field_name, val in (
            ("first_boot_region_picker_escaped_unset", warm_region_esc),
            ("about_version_before_cold_reboot", warm_about),
            ("keyboard_ok_before_cold_reboot", warm_kbd),
            ("font_ui_before_cold_reboot", warm_font),
        ):
            if val is not None:
                raise LauncherBenchVerificationError(
                    f"{label}.{field_name} must be null when boots_into_adv_ui=false, got {val!r}"
                )

    cold_target = attempt.get("ordinary_cold_boot_target")
    if cold_target not in ALLOWED_COLD_BOOT_TARGETS:
        raise LauncherBenchVerificationError(
            f"{label}.ordinary_cold_boot_target must be one of {ALLOWED_COLD_BOOT_TARGETS!r}"
        )
    menu_entry = attempt.get("launcher_menu_entry_on_boot")
    if menu_entry not in EXECUTED_MENU_ENTRY_RESULTS:
        raise LauncherBenchVerificationError(
            f"{label}.launcher_menu_entry_on_boot must be one of {EXECUTED_MENU_ENTRY_RESULTS!r} "
            f"for an executed attempt, got {menu_entry!r}"
        )
    if cold_target == "m5launcher_menu" and menu_entry == "not_enterable":
        raise LauncherBenchVerificationError(
            f"{label} contradicts ordinary_cold_boot_target='m5launcher_menu' with launcher_menu_entry_on_boot='not_enterable'"
        )
    if cold_target == "boot_failed" and cold_boots:
        raise LauncherBenchVerificationError(
            f"{label} cannot report cold_power_cycle_boots_adv=true when ordinary_cold_boot_target='boot_failed'"
        )

    cold_about = attempt.get("about_version_after_cold_reboot")
    cold_kbd = attempt.get("keyboard_ok_after_cold_reboot")
    cold_font = attempt.get("font_ui_after_cold_reboot")
    cold_lfs = attempt.get("littlefs_pref_persisted_across_cold_reboot")

    if cold_boots:
        if cold_about != target_adv_version:
            raise LauncherBenchVerificationError(
                f"{label}.about_version_after_cold_reboot is {cold_about!r}, expected {target_adv_version!r}"
            )
        if not _is_bool(cold_kbd):
            raise LauncherBenchVerificationError(
                f"{label}.keyboard_ok_after_cold_reboot must be a boolean when cold boot succeeded"
            )
        if cold_font not in ALLOWED_FONT_UI_VALUES:
            raise LauncherBenchVerificationError(
                f"{label}.font_ui_after_cold_reboot must be one of {ALLOWED_FONT_UI_VALUES!r}, got {cold_font!r}"
            )
        if not _is_bool(cold_lfs):
            raise LauncherBenchVerificationError(
                f"{label}.littlefs_pref_persisted_across_cold_reboot must be a boolean when cold boot succeeded"
            )
    else:
        for field_name, val in (
            ("about_version_after_cold_reboot", cold_about),
            ("keyboard_ok_after_cold_reboot", cold_kbd),
            ("font_ui_after_cold_reboot", cold_font),
            ("littlefs_pref_persisted_across_cold_reboot", cold_lfs),
        ):
            if val is not None:
                raise LauncherBenchVerificationError(
                    f"{label}.{field_name} must be null when cold_power_cycle_boots_adv=false, got {val!r}"
                )

    table_sha = _validate_non_zero_sha256(
        attempt.get("partition_table_sha256"),
        f"{label}.partition_table_sha256",
    )

    header_matches = attempt.get("full_0x0_header_matches_merged")
    if header_matches is not None and not _is_bool(header_matches):
        raise LauncherBenchVerificationError(
            f"{label}.full_0x0_header_matches_merged must be boolean or null"
        )
    if menu_entry == "entered_m5launcher_3_1_0" and header_matches is True:
        raise LauncherBenchVerificationError(
            f"{label} contradicts launcher_menu_entry_on_boot='entered_m5launcher_3_1_0' with full_0x0_header_matches_merged=true"
        )

    proven_sd_0x0_replace = (
        path_name == "sd"
        and menu_entry == "not_enterable"
        and header_matches is True
    )
    if not sd_removed and not proven_sd_0x0_replace:
        raise LauncherBenchVerificationError(
            f"{label}.sd_card_removed_before_adv_boot must be true (hold Enter during the "
            "post-install M5Launcher 3.1.0 reboot window, power off, and remove SD before ADV boots)"
        )

    readback_status = attempt.get("font_partition_readback_status")
    if readback_status not in ALLOWED_FONT_READBACK_STATUSES:
        raise LauncherBenchVerificationError(
            f"{label}.font_partition_readback_status must be one of {ALLOWED_FONT_READBACK_STATUSES!r}"
        )
    font_offset = attempt.get("font_partition_offset")
    font_size = attempt.get("font_partition_size")
    readback_sha = attempt.get("font_partition_readback_sha256")

    if readback_status == "absent_from_partition_table":
        if font_offset is not None or font_size is not None or readback_sha is not None:
            raise LauncherBenchVerificationError(
                f"{label} font_partition_offset/size/sha256 must be null when font partition is absent"
            )
        if warm_font == "flash" or cold_font == "flash":
            raise LauncherBenchVerificationError(
                f"{label} contradicts absent_from_partition_table with Font UI 'flash'"
            )
    else:
        if not isinstance(font_offset, str) or not HEX_OFFSET_RE.fullmatch(font_offset):
            raise LauncherBenchVerificationError(
                f"{label}.font_partition_offset must be hex 0x... when partition exists"
            )
        parsed_offset = int(font_offset, 16)
        if (
            parsed_offset < MIN_PARTITION_OFFSET
            or parsed_offset % DATA_PARTITION_ALIGNMENT != 0
            or parsed_offset >= FLASH_SIZE_BYTES
        ):
            raise LauncherBenchVerificationError(
                f"{label}.font_partition_offset {font_offset!r} is out of bounds or not 4KiB-aligned"
            )
        if not _is_strict_int(font_size) or int(font_size) <= 0:
            raise LauncherBenchVerificationError(
                f"{label}.font_partition_size must be a positive integer"
            )
        if parsed_offset + int(font_size) > FLASH_SIZE_BYTES:
            raise LauncherBenchVerificationError(
                f"{label} data/font ({font_offset} + {font_size}) exceeds 8MB flash ({hex(FLASH_SIZE_BYTES)})"
            )

        if readback_status == "partition_too_small":
            if int(font_size) >= EXPECTED_UNIFONT_AUF2_SIZE:
                raise LauncherBenchVerificationError(
                    f"{label}.font_partition_size {font_size} is >= {EXPECTED_UNIFONT_AUF2_SIZE} "
                    "for partition_too_small"
                )
            if readback_sha is not None:
                raise LauncherBenchVerificationError(
                    f"{label}.font_partition_readback_sha256 must be null for partition_too_small"
                )
        else:
            if int(font_size) < EXPECTED_UNIFONT_AUF2_SIZE:
                raise LauncherBenchVerificationError(
                    f"{label}.font_partition_size must be >= {EXPECTED_UNIFONT_AUF2_SIZE}"
                )
            actual_font_sha = _validate_non_zero_sha256(
                readback_sha,
                f"{label}.font_partition_readback_sha256",
            )
            if readback_status == "verified_auf2_sha256":
                if actual_font_sha != expected_unifont_sha256:
                    raise LauncherBenchVerificationError(
                        f"{label}.font_partition_readback_sha256 {actual_font_sha} differs from "
                        f"expected unifont.bin ({expected_unifont_sha256})"
                    )
            elif actual_font_sha == expected_unifont_sha256:
                raise LauncherBenchVerificationError(
                    f"{label} reports sha256_mismatch while digest matches expected unifont.bin"
                )

    # Cross-check against the live 0x0..0x9000 overwrite claim: merged.bin[0:0x9000]
    # embeds the exact Meshtastic ADV partition table at 0x8000..0x8c00, which
    # ALWAYS defines data/font (>= 2,264,068 bytes).
    if header_matches is True:
        if readback_status in ("absent_from_partition_table", "partition_too_small"):
            raise LauncherBenchVerificationError(
                f"{label} claims full_0x0_header_matches_merged=true (which includes the 0x8000 "
                f"partition table containing data/font), contradicting {readback_status!r}"
            )
        if reference_partition_table_parsed is not None:
            _bind_attempt_to_parsed_table(
                label=label,
                parsed_table=reference_partition_table_parsed,
                table_sha=table_sha,
                readback_status=readback_status,
                font_offset=font_offset,
                font_size=font_size,
            )
    elif (
        reference_partition_table_parsed is not None
        and table_sha == reference_partition_table_parsed["table_sha256"]
    ):
        _bind_attempt_to_parsed_table(
            label=label,
            parsed_table=reference_partition_table_parsed,
            table_sha=table_sha,
            readback_status=readback_status,
            font_offset=font_offset,
            font_size=font_size,
        )

    if attempt_partition_table_bytes is not None:
        parsed_live_table = parse_esp32_partition_table(attempt_partition_table_bytes)
        if header_matches is not None and not parsed_live_table["safe_for_0x10000_app_header_slice"]:
            raise LauncherBenchVerificationError(
                f"{label} live partition table places NVS inside 0x10000..0x20000; "
                "full_0x0_header_matches_merged slice must not be read"
            )
        _bind_attempt_to_parsed_table(
            label=label,
            parsed_table=parsed_live_table,
            table_sha=table_sha,
            readback_status=readback_status,
            font_offset=font_offset,
            font_size=font_size,
        )

    if menu_entry == "entered_m5launcher_3_1_0":
        launcher_status = "preserved"
    elif menu_entry == "not_enterable" and header_matches is True:
        launcher_status = "replaced"
    else:
        launcher_status = "unknown"

    vis_glyph = attempt.get("visible_non_builtin_glyph_render")
    if vis_glyph not in ALLOWED_VISIBLE_GLYPH_STATUSES:
        raise LauncherBenchVerificationError(
            f"{label}.visible_non_builtin_glyph_render must be one of {ALLOWED_VISIBLE_GLYPH_STATUSES!r}"
        )
    if vis_glyph == "rendered" and (
        warm_font != "flash"
        or cold_font != "flash"
        or readback_status in ("absent_from_partition_table", "partition_too_small")
    ):
        raise LauncherBenchVerificationError(
            f"{label} cannot claim visible_non_builtin_glyph_render='rendered' without flash font partition"
        )

    core_healthy = (
        install_ok
        and warm_boots
        and warm_kbd is True
        and cold_boots
        and cold_kbd is True
        and cold_lfs is True
    )
    cold_font_drift = warm_boots and cold_boots and warm_font != cold_font
    partial_or_corrupt_font = (
        readback_status in ("partition_too_small", "sha256_mismatch")
        or vis_glyph == "missing_or_corrupt"
        or (
            readback_status == "verified_auf2_sha256"
            and (warm_font != "flash" or cold_font != "flash")
        )
    )

    if not core_healthy or cold_font_drift or partial_or_corrupt_font:
        verdict = "unsupported"
    elif (
        warm_font == "flash"
        and cold_font == "flash"
        and readback_status == "verified_auf2_sha256"
    ):
        verdict = "supported_with_flash_font"
    else:
        verdict = "supported_without_flash_font"

    return {
        "path": path_name,
        "menu_action": menu_action,
        "verdict": verdict,
        "launcher_status": launcher_status,
        "ordinary_cold_boot_target": cold_target,
        "font_ui_before_cold_reboot": warm_font,
        "font_ui_after_cold_reboot": cold_font,
        "font_partition_readback_status": readback_status,
        "visible_non_builtin_glyph_render": vis_glyph,
        "cold_font_drift": cold_font_drift,
        "partial_or_corrupt_font": partial_or_corrupt_font,
    }


def _load_reference_merged_image(
    reference_image: Path | None,
    expected_merged_sha256: str,
    expected_unifont_sha256: str,
) -> dict[str, object] | None:
    if reference_image is None:
        return None
    if not reference_image.is_file() or reference_image.is_symlink():
        raise LauncherBenchVerificationError(
            f"reference merged image must be a regular non-symlink file: {reference_image}"
        )
    image_size = reference_image.stat().st_size
    if image_size < 0x8000 + PARTITION_TABLE_BYTES or image_size > FLASH_SIZE_BYTES:
        raise LauncherBenchVerificationError(
            f"reference merged image size {image_size} is outside valid ESP32-S3 8MB image bounds: "
            f"{reference_image}"
        )
    raw_image = reference_image.read_bytes()
    if not raw_image or raw_image[0] != 0xE9:
        raise LauncherBenchVerificationError(
            f"reference merged image lacks 0xE9 ESP32 bootloader magic at 0x0: {reference_image}"
        )
    actual_image_sha = hashlib.sha256(raw_image).hexdigest()
    if actual_image_sha != expected_merged_sha256:
        raise LauncherBenchVerificationError(
            f"reference merged image SHA-256 {actual_image_sha} differs from merged_image_sha256 "
            f"{expected_merged_sha256}"
        )
    parsed_table = parse_esp32_partition_table(
        raw_image[0x8000 : 0x8000 + PARTITION_TABLE_BYTES]
    )
    fp = parsed_table["font_partition"]
    assert isinstance(fp, dict)
    if not fp["present"] or not fp["supports_auf2"]:
        raise LauncherBenchVerificationError(
            "reference merged image partition table lacks an AUF2-capable data/font partition"
        )
    font_start = int(fp["offset"])
    font_end = font_start + EXPECTED_UNIFONT_AUF2_SIZE
    if len(raw_image) < font_end:
        raise LauncherBenchVerificationError(
            f"reference merged image ({len(raw_image)} bytes) is truncated before data/font end ({font_end})"
        )
    embedded_font_sha = hashlib.sha256(raw_image[font_start:font_end]).hexdigest()
    if embedded_font_sha != expected_unifont_sha256:
        raise LauncherBenchVerificationError(
            f"reference merged image data/font SHA-256 {embedded_font_sha} differs from "
            f"expected unifont.bin ({expected_unifont_sha256})"
        )
    return parsed_table


def verify_bench_receipt(
    *,
    receipt_path: Path,
    expected_launcher_version: str = EXPECTED_LAUNCHER_3_1_0_VERSION,
    expected_launcher_sha256: str | None = EXPECTED_LAUNCHER_3_1_0_SHA256,
    expected_adv_version: str | None = None,
    expected_merged_sha256: str | None = None,
    expected_unifont_sha256: str | None = None,
    sd_partition_table_path: Path | None = None,
    ota_partition_table_path: Path | None = None,
    reference_image_path: Path | None = None,
    required_paths: tuple[str, ...] = ("sd", "ota"),
    now_utc: datetime | None = None,
) -> dict[str, object]:
    if not receipt_path.is_file() or receipt_path.is_symlink():
        raise LauncherBenchVerificationError(
            f"bench receipt must be a regular non-symlink file: {receipt_path}"
        )
    raw_bytes = receipt_path.read_bytes()
    if len(raw_bytes) > MAX_RECEIPT_BYTES:
        raise LauncherBenchVerificationError(
            f"bench receipt exceeds {MAX_RECEIPT_BYTES} bytes"
        )
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LauncherBenchVerificationError("bench receipt is not valid UTF-8 JSON") from error
    if not isinstance(payload, dict):
        raise LauncherBenchVerificationError("bench receipt must be a JSON object")

    _require_exact_keys(payload, ROOT_KEYS, "bench receipt")
    _scan_strings_for_private_data(payload)

    if payload.get("schema_version") != SCHEMA_VERSION:
        raise LauncherBenchVerificationError(
            f"unsupported schema_version: {payload.get('schema_version')!r}"
        )
    status = payload.get("bench_status")
    if status != EXECUTED_STATUS:
        raise LauncherBenchVerificationError(
            f"bench receipt has not been physically executed (bench_status={status!r})"
        )

    recorded_dt = _parse_utc(payload.get("recorded_at_utc"))
    current_now = (now_utc if now_utc is not None else datetime.now(timezone.utc)).astimezone(
        timezone.utc
    )
    if recorded_dt > current_now:
        raise LauncherBenchVerificationError(
            f"recorded_at_utc {payload.get('recorded_at_utc')!r} is in the future"
        )

    if payload.get("hardware_model") != EXPECTED_HARDWARE_MODEL:
        raise LauncherBenchVerificationError(
            f"hardware_model must be {EXPECTED_HARDWARE_MODEL!r}, got {payload.get('hardware_model')!r}"
        )
    if payload.get("device_role") != "dedicated_blank_spare":
        raise LauncherBenchVerificationError(
            "device_role must be 'dedicated_blank_spare'; non-blank or user-data devices are forbidden"
        )

    for guard_key in (
        "other_nodes_and_processes_untouched",
        "lora_cap_physically_removed_before_power",
        "mac_chip_8mb_verified_before_every_esptool_command",
        "zero_meshtastic_cli_or_admin_writes",
        "separate_attempt_directories_without_overwrite",
    ):
        _require_true(payload, guard_key, "bench receipt")

    launcher_ver = payload.get("launcher_version")
    if launcher_ver != expected_launcher_version:
        raise LauncherBenchVerificationError(
            f"launcher_version is {launcher_ver!r}, expected {expected_launcher_version!r}"
        )
    launcher_size = payload.get("launcher_image_size")
    if launcher_ver == EXPECTED_LAUNCHER_3_1_0_VERSION and launcher_size != EXPECTED_LAUNCHER_3_1_0_SIZE:
        raise LauncherBenchVerificationError(
            f"launcher_image_size is {launcher_size!r}, expected {EXPECTED_LAUNCHER_3_1_0_SIZE} "
            f"for {EXPECTED_LAUNCHER_3_1_0_ASSET}"
        )
    launcher_sha = _validate_non_zero_sha256(
        payload.get("launcher_image_sha256"),
        "launcher_image_sha256",
    )
    if expected_launcher_sha256 is not None:
        pinned_launcher_sha = _validate_non_zero_sha256(
            expected_launcher_sha256,
            "expected_launcher_sha256",
        )
        if launcher_sha != pinned_launcher_sha:
            raise LauncherBenchVerificationError(
                f"launcher_image_sha256 {launcher_sha} differs from pinned {pinned_launcher_sha}"
            )

    adv_ver = str(payload.get("target_adv_version") or "")
    if not STABLE_VERSION_RE.fullmatch(adv_ver):
        raise LauncherBenchVerificationError(
            f"target_adv_version must be canonical X.Y.Z, got {adv_ver!r}"
        )
    if expected_adv_version is not None and adv_ver != expected_adv_version:
        raise LauncherBenchVerificationError(
            f"target_adv_version {adv_ver!r} differs from expected {expected_adv_version!r}"
        )

    merged_sha = _validate_non_zero_sha256(
        payload.get("merged_image_sha256"),
        "merged_image_sha256",
    )
    if expected_merged_sha256 is not None:
        pinned_merged = _validate_non_zero_sha256(
            expected_merged_sha256,
            "--expected-merged-sha256",
        )
        if merged_sha != pinned_merged:
            raise LauncherBenchVerificationError(
                f"merged_image_sha256 {merged_sha} differs from expected {pinned_merged}"
            )

    unifont_sha = _validate_non_zero_sha256(
        payload.get("expected_unifont_auf2_sha256"),
        "expected_unifont_auf2_sha256",
    )
    pinned_unifont_sha = _validate_non_zero_sha256(
        expected_unifont_sha256
        if expected_unifont_sha256 is not None
        else _default_expected_unifont_sha256(),
        "expected_unifont_sha256",
    )
    if unifont_sha != pinned_unifont_sha:
        raise LauncherBenchVerificationError(
            f"expected_unifont_auf2_sha256 {unifont_sha} differs from expected unifont.bin "
            f"({pinned_unifont_sha})"
        )

    ref_parsed = _load_reference_merged_image(
        reference_image_path,
        merged_sha,
        pinned_unifont_sha,
    )
    table_bytes_by_path: dict[str, bytes | None] = {"sd": None, "ota": None}
    for path_key, t_path in (("sd", sd_partition_table_path), ("ota", ota_partition_table_path)):
        if path_key not in required_paths:
            continue
        if t_path is not None:
            if not t_path.is_file() or t_path.is_symlink():
                raise LauncherBenchVerificationError(
                    f"{path_key} partition table must be a regular non-symlink file: {t_path}"
                )
            table_bytes_by_path[path_key] = t_path.read_bytes()

    attempts = payload.get("attempts")
    if not isinstance(attempts, dict):
        raise LauncherBenchVerificationError("attempts must be a JSON object")
    _require_exact_keys(attempts, frozenset({"sd", "ota"}), "attempts")

    verdicts: dict[str, dict[str, object]] = {}
    for path_key in ("sd", "ota"):
        entry = attempts[path_key]
        if not isinstance(entry, dict):
            raise LauncherBenchVerificationError(f"attempts.{path_key} must be a JSON object")
        opt_keys = OTA_ATTEMPT_KEYS if path_key == "ota" else SD_ATTEMPT_KEYS
        _require_exact_keys(entry, opt_keys, f"attempts.{path_key}")
        opt_state = entry.get("attempt_state")
        if opt_state not in ALLOWED_ATTEMPT_STATES:
            raise LauncherBenchVerificationError(
                f"attempts.{path_key}.attempt_state is invalid: {opt_state!r}"
            )
        if path_key in required_paths:
            verdicts[path_key] = _validate_attempt(
                path_name=path_key,
                attempt=entry,
                target_adv_version=adv_ver,
                expected_unifont_sha256=pinned_unifont_sha,
                attempt_partition_table_bytes=table_bytes_by_path[path_key],
                reference_partition_table_parsed=ref_parsed,
            )

    both_executed = "sd" in verdicts and "ota" in verdicts
    return {
        "launcher_version": launcher_ver,
        "launcher_image_sha256": launcher_sha,
        "target_adv_version": adv_ver,
        "merged_image_sha256": merged_sha,
        "complete_two_path_bench": both_executed and set(required_paths) == {"sd", "ota"},
        "paths": verdicts,
    }


def build_template_receipt(
    *,
    adv_version: str = "1.1.2",
    merged_sha256: str = "533ad6667c5171211bb2d8357ae5ced37e78f1b994ab6ccadcbc658ffe1821a1",
) -> dict[str, object]:
    base_attempt = {
        "attempt_state": "not_executed",
        "clean_launcher_baseline_flashed_before_attempt": False,
        "launcher_version_confirmed_on_screen": False,
        "sd_clean_fat32_verified": False,
        "sd_unifont_bin_absent": False,
        "sd_meshtastic_adv_profile_absent": False,
        "install_completed": False,
        "sd_card_removed_before_adv_boot": False,
        "boots_into_adv_ui": False,
        "first_boot_region_picker_escaped_unset": None,
        "about_version_before_cold_reboot": None,
        "keyboard_ok_before_cold_reboot": None,
        "font_ui_before_cold_reboot": None,
        "ordinary_cold_boot_target": "boot_failed",
        "launcher_menu_entry_on_boot": "not_tested",
        "cold_power_cycle_boots_adv": False,
        "about_version_after_cold_reboot": None,
        "keyboard_ok_after_cold_reboot": None,
        "font_ui_after_cold_reboot": None,
        "littlefs_pref_persisted_across_cold_reboot": None,
        "partition_table_sha256": "",
        "full_0x0_header_matches_merged": None,
        "font_partition_readback_status": "absent_from_partition_table",
        "font_partition_offset": None,
        "font_partition_size": None,
        "font_partition_readback_sha256": None,
        "visible_non_builtin_glyph_render": "unverified_no_writes",
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "bench_status": TEMPLATE_STATUS,
        "recorded_at_utc": "",
        "hardware_model": EXPECTED_HARDWARE_MODEL,
        "device_role": "dedicated_blank_spare",
        "other_nodes_and_processes_untouched": False,
        "lora_cap_physically_removed_before_power": False,
        "mac_chip_8mb_verified_before_every_esptool_command": False,
        "zero_meshtastic_cli_or_admin_writes": True,
        "separate_attempt_directories_without_overwrite": False,
        "launcher_version": EXPECTED_LAUNCHER_3_1_0_VERSION,
        "launcher_image_size": EXPECTED_LAUNCHER_3_1_0_SIZE,
        "launcher_image_sha256": EXPECTED_LAUNCHER_3_1_0_SHA256,
        "target_adv_version": adv_version,
        "merged_image_sha256": merged_sha256,
        "expected_unifont_auf2_sha256": _default_expected_unifont_sha256(),
        "attempts": {
            "sd": {
                "sd_staged_merged_sha256_verified": False,
                "menu_action": "sd_install",
                **base_attempt,
            },
            "ota": {
                "catalog_verified_before_ota": False,
                "catalog_displayed_version": "",
                "menu_action": "ota_launcherhub_install",
                **base_attempt,
            },
        },
    }


def write_exclusive_template(
    *,
    output_path: Path,
    adv_version: str,
    merged_sha256: str,
) -> None:
    if output_path.exists() or output_path.is_symlink():
        raise LauncherBenchVerificationError(
            f"refusing to overwrite existing bench receipt: {output_path}"
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(output_path, flags, 0o600)
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except Exception:
        os.close(fd)
        output_path.unlink(missing_ok=True)
        raise
    with handle:
        json.dump(
            build_template_receipt(
                adv_version=adv_version,
                merged_sha256=merged_sha256,
            ),
            handle,
            ensure_ascii=False,
            indent=2,
        )
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    gate = sub.add_parser(
        "assert-spare-device",
        help="verify passive USB descriptor MAC+port first, then esptool 5.x flash-id MAC, ESP32-S3, and 8MB",
    )
    gate.add_argument("--port", required=True)
    gate.add_argument("--expected-mac", required=True)

    tmpl = sub.add_parser(
        "init-receipt",
        help="create an exclusive 0600 unexecuted starter receipt without overwriting existing evidence",
    )
    tmpl.add_argument("--output", required=True, type=Path)
    tmpl.add_argument("--adv-version", default="1.1.2")
    tmpl.add_argument(
        "--merged-sha256",
        default="533ad6667c5171211bb2d8357ae5ced37e78f1b994ab6ccadcbc658ffe1821a1",
    )

    insp = sub.add_parser(
        "inspect-partitions",
        help="parse a complete 0xc00 ESP32-S3 partition-table dump from 0x8000 and resolve data/font",
    )
    insp.add_argument("--partition-table", required=True, type=Path)

    ver = sub.add_parser(
        "verify",
        help="validate a local blank-spare-ADV M5Launcher bench receipt against live partition dumps",
    )
    ver.add_argument("--receipt", required=True, type=Path)
    ver.add_argument("--launcher-version", default=EXPECTED_LAUNCHER_3_1_0_VERSION)
    ver.add_argument("--expected-launcher-sha256", default=EXPECTED_LAUNCHER_3_1_0_SHA256)
    ver.add_argument("--adv-version")
    ver.add_argument("--expected-merged-sha256")
    ver.add_argument("--expected-unifont-sha256")
    ver.add_argument("--sd-partition-table", type=Path)
    ver.add_argument("--ota-partition-table", type=Path)
    ver.add_argument(
        "--reference-image",
        required=True,
        type=Path,
        help="complete staged Meshtastic ADV merged.bin matching merged_image_sha256",
    )
    ver.add_argument(
        "--path",
        choices=("both", "sd", "ota"),
        default="both",
        help="require both SD and OTA bench passes (default) or validate a single completed pass",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "assert-spare-device":
            verified = assert_spare_device_identity(
                port=args.port,
                expected_mac=args.expected_mac,
            )
            print(json.dumps(verified, ensure_ascii=False))
            return 0
        if args.command == "init-receipt":
            write_exclusive_template(
                output_path=args.output,
                adv_version=args.adv_version,
                merged_sha256=args.merged_sha256,
            )
            print(json.dumps({"initialized": True}, ensure_ascii=False))
            return 0
        if args.command == "inspect-partitions":
            table_path: Path = args.partition_table
            if not table_path.is_file() or table_path.is_symlink():
                raise LauncherBenchVerificationError(
                    f"partition table dump must be a regular non-symlink file: {table_path}"
                )
            parsed = parse_esp32_partition_table(table_path.read_bytes())
            print(json.dumps(parsed, ensure_ascii=False, indent=2))
            return 0
        if args.command == "verify":
            req_paths = ("sd", "ota") if args.path == "both" else (args.path,)
            if "sd" in req_paths and args.sd_partition_table is None:
                raise LauncherBenchVerificationError(
                    "--sd-partition-table is required when verifying the SD bench path"
                )
            if "ota" in req_paths and args.ota_partition_table is None:
                raise LauncherBenchVerificationError(
                    "--ota-partition-table is required when verifying the OTA bench path"
                )
            result = verify_bench_receipt(
                receipt_path=args.receipt,
                expected_launcher_version=args.launcher_version,
                expected_launcher_sha256=args.expected_launcher_sha256,
                expected_adv_version=args.adv_version,
                expected_merged_sha256=args.expected_merged_sha256,
                expected_unifont_sha256=args.expected_unifont_sha256,
                sd_partition_table_path=args.sd_partition_table,
                ota_partition_table_path=args.ota_partition_table,
                reference_image_path=args.reference_image,
                required_paths=req_paths,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    except (OSError, LauncherBenchVerificationError) as error:
        sys.exit(str(error))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
