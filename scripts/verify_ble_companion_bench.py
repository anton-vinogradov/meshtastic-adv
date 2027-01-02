#!/usr/bin/env python3
"""Initialize and verify privacy-safe local physical BLE Companion bench receipts."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys


SCHEMA_VERSION = 2
TEMPLATE_STATUS = "template_not_executed"
EXECUTED_STATUS = "executed_on_dedicated_spare_ble_bench"
EXPECTED_HARDWARE_MODEL = "M5Stack Cardputer ADV"
MAX_RECEIPT_BYTES = 32 * 1024

ALLOWED_PEER_FAMILIES = (
    "heltec",
    "lilygo_tbeam",
    "rak_wisblock",
    "seeed_t1000e",
    "m5stack",
    "other_stock_ble",
)
ALLOWED_PIN_KINDS = ("screen_passkey", "configured_fixed_pin")
ALLOWED_FONT_UI_VALUES = ("flash", "not installed")
ALLOWED_PEER_SUBGHZ_ISOLATION_MODES = (
    "peer_subghz_tx_already_disabled_across_reboots",
    "physically_rf_isolated_shield_or_dummy_load",
)
ALLOWED_DM_RF_SCOPES = (
    "not_in_current_no_operator_tx_scope",
    "isolated_three_device_rf_lab_authorized",
)

SAFETY_GUARD_KEYS = (
    "adv_is_dedicated_blank_spare_without_sd_profile",
    "peer_is_dedicated_owned_test_node",
    "pair_is_previously_unpaired_with_no_saved_peer_addr",
    "lora_cap_physically_detached_from_adv",
    "peer_lora_antenna_or_50ohm_load_attached_before_power",
    "peer_subghz_isolation_verified_before_power_and_across_reboot",
    "phone_app_disconnected_during_bench",
    "zero_remote_admin_or_config_writes",
    "other_nodes_and_processes_untouched",
)
CORE_OBSERVATION_BOOL_KEYS = (
    "absent_cap_onboard_60s_stable",
    "scan_discovered_peer",
    "pin_pairing_succeeded",
    "auto_jumped_to_chats_after_first_sync",
    "chats_header_bt_rune_green",
    "inbound_cyrillic_and_nordic_latin1_rendered_without_sd",
    "manual_r_reconnect_from_companion_link_ok",
    "peer_reboot_auto_reconnect_ok",
    "adv_cold_reboot_bond_reconnect_ok",
    "readonly_remote_settings_mirror_verified",
)

ROOT_KEYS = frozenset(
    {
        "schema_version",
        "bench_status",
        "recorded_at_utc",
        "adv_hardware_model",
        "target_adv_version",
        "adv_about_version",
        "font_ui_value",
        "peer_hardware_family",
        "peer_firmware_version",
        "pin_kind",
        "peer_subghz_isolation_mode",
        "two_way_dm_rf_scope",
        "zero_operator_chat_or_channel_sends",
        "dm_delivery_confirmed_on_third_test_node",
        "dm_routing_ack_on_adv",
        *SAFETY_GUARD_KEYS,
        *CORE_OBSERVATION_BOOL_KEYS,
    }
)

STABLE_VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
PEER_FIRMWARE_VERSION_RE = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:\.[0-9a-fA-F]{4,12})?$"
)
UTC_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SERIAL_PATH_RE = re.compile(
    r"(?:/dev/(?:cu|tty)[A-Za-z0-9_.-]+|\bCOM[0-9]+\b)",
    re.IGNORECASE,
)
MAC_ADDR_RE = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
NODE_ID_RE = re.compile(r"![0-9a-fA-F]{8}\b")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
SECRET_RE = re.compile(r"(?:meshtastic\.org/e/#|\bprivate_?key\b)", re.IGNORECASE)


class BleCompanionBenchError(RuntimeError):
    """Raised when a BLE Companion bench receipt fails schema, safety, or consistency checks."""


def _require_exact_keys(mapping: dict[str, object], expected: frozenset[str]) -> None:
    actual = set(mapping.keys())
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing:
        raise BleCompanionBenchError(f"BLE bench receipt is missing required keys: {missing!r}")
    if extra:
        raise BleCompanionBenchError(f"BLE bench receipt contains unsupported extra keys: {extra!r}")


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
        for pattern, label in (
            (SERIAL_PATH_RE, "serial device path"),
            (MAC_ADDR_RE, "BLE/Wi-Fi MAC address"),
            (NODE_ID_RE, "mesh node ID"),
            (IPV4_RE, "IPv4 address"),
            (SECRET_RE, "channel URL or private key marker"),
        ):
            if pattern.search(node):
                raise BleCompanionBenchError(f"{label} must not appear in BLE bench receipt at {path}")


def _parse_utc(raw_value: object) -> datetime:
    if not isinstance(raw_value, str) or not UTC_TIMESTAMP_RE.fullmatch(raw_value):
        raise BleCompanionBenchError(
            f"recorded_at_utc must be YYYY-MM-DDTHH:MM:SSZ, got {raw_value!r}"
        )
    try:
        return datetime.strptime(raw_value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as error:
        raise BleCompanionBenchError(f"invalid recorded_at_utc: {raw_value!r}") from error


def build_template_receipt(*, adv_version: str = "1.1.2") -> dict[str, object]:
    if not STABLE_VERSION_RE.fullmatch(adv_version):
        raise BleCompanionBenchError(f"adv_version must be canonical X.Y.Z, got {adv_version!r}")
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "bench_status": TEMPLATE_STATUS,
        "recorded_at_utc": "",
        "adv_hardware_model": EXPECTED_HARDWARE_MODEL,
        "target_adv_version": adv_version,
        "adv_about_version": "",
        "font_ui_value": "flash",
        "peer_hardware_family": "other_stock_ble",
        "peer_firmware_version": "",
        "pin_kind": "screen_passkey",
        "peer_subghz_isolation_mode": "",
        "two_way_dm_rf_scope": "not_in_current_no_operator_tx_scope",
        "zero_operator_chat_or_channel_sends": False,
        "dm_delivery_confirmed_on_third_test_node": None,
        "dm_routing_ack_on_adv": None,
    }
    for key in (*SAFETY_GUARD_KEYS, *CORE_OBSERVATION_BOOL_KEYS):
        payload[key] = False
    return payload


def write_exclusive_template(*, output_path: Path, adv_version: str) -> None:
    if output_path.exists() or output_path.is_symlink():
        raise BleCompanionBenchError(f"refusing to overwrite existing BLE receipt: {output_path}")
    template = build_template_receipt(adv_version=adv_version)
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
        json.dump(template, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def verify_ble_receipt(
    *,
    receipt_path: Path,
    expected_adv_version: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, object]:
    if not receipt_path.is_file() or receipt_path.is_symlink():
        raise BleCompanionBenchError(
            f"BLE bench receipt must be a regular non-symlink file: {receipt_path}"
        )
    raw = receipt_path.read_bytes()
    if len(raw) > MAX_RECEIPT_BYTES:
        raise BleCompanionBenchError(f"BLE bench receipt exceeds {MAX_RECEIPT_BYTES} bytes")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BleCompanionBenchError("BLE bench receipt is not valid UTF-8 JSON") from error
    if not isinstance(payload, dict):
        raise BleCompanionBenchError("BLE bench receipt must be a JSON object")

    _require_exact_keys(payload, ROOT_KEYS)
    _scan_strings_for_private_data(payload)

    if payload.get("schema_version") != SCHEMA_VERSION:
        raise BleCompanionBenchError(f"unsupported schema_version: {payload.get('schema_version')!r}")
    if payload.get("bench_status") != EXECUTED_STATUS:
        raise BleCompanionBenchError(
            f"BLE bench receipt has not been executed (bench_status={payload.get('bench_status')!r})"
        )

    recorded_dt = _parse_utc(payload.get("recorded_at_utc"))
    current_now = (now_utc if now_utc is not None else datetime.now(timezone.utc)).astimezone(
        timezone.utc
    )
    if recorded_dt > current_now:
        raise BleCompanionBenchError(
            f"recorded_at_utc {payload.get('recorded_at_utc')!r} is in the future"
        )

    if payload.get("adv_hardware_model") != EXPECTED_HARDWARE_MODEL:
        raise BleCompanionBenchError(
            f"adv_hardware_model must be {EXPECTED_HARDWARE_MODEL!r}, got {payload.get('adv_hardware_model')!r}"
        )

    target_ver = str(payload.get("target_adv_version") or "")
    if not STABLE_VERSION_RE.fullmatch(target_ver):
        raise BleCompanionBenchError(
            f"target_adv_version must be canonical X.Y.Z, got {target_ver!r}"
        )
    if expected_adv_version is not None and target_ver != expected_adv_version:
        raise BleCompanionBenchError(
            f"target_adv_version {target_ver!r} differs from expected {expected_adv_version!r}"
        )
    about_ver = payload.get("adv_about_version")
    if about_ver != target_ver:
        raise BleCompanionBenchError(
            f"adv_about_version {about_ver!r} differs from target_adv_version {target_ver!r}"
        )

    font_ui = payload.get("font_ui_value")
    if font_ui not in ALLOWED_FONT_UI_VALUES:
        raise BleCompanionBenchError(
            f"font_ui_value must be one of {ALLOWED_FONT_UI_VALUES!r}, got {font_ui!r}"
        )
    peer_family = payload.get("peer_hardware_family")
    if peer_family not in ALLOWED_PEER_FAMILIES:
        raise BleCompanionBenchError(
            f"peer_hardware_family must be one of {ALLOWED_PEER_FAMILIES!r}, got {peer_family!r}"
        )
    peer_fw = str(payload.get("peer_firmware_version") or "")
    if not PEER_FIRMWARE_VERSION_RE.fullmatch(peer_fw):
        raise BleCompanionBenchError(
            "peer_firmware_version must be a stock Meshtastic version X.Y.Z or X.Y.Z.<rev>, "
            f"got {payload.get('peer_firmware_version')!r}"
        )
    pin_kind = payload.get("pin_kind")
    if pin_kind not in ALLOWED_PIN_KINDS:
        raise BleCompanionBenchError(
            f"pin_kind must be one of {ALLOWED_PIN_KINDS!r}, got {pin_kind!r}"
        )

    isolation_mode = payload.get("peer_subghz_isolation_mode")
    if isolation_mode not in ALLOWED_PEER_SUBGHZ_ISOLATION_MODES:
        raise BleCompanionBenchError(
            "peer_subghz_isolation_mode must confirm pre-power sub-GHz TX disablement across reboots "
            f"or physical RF isolation ({ALLOWED_PEER_SUBGHZ_ISOLATION_MODES!r}), got {isolation_mode!r}"
        )

    rf_scope = payload.get("two_way_dm_rf_scope")
    if rf_scope not in ALLOWED_DM_RF_SCOPES:
        raise BleCompanionBenchError(
            f"two_way_dm_rf_scope must be one of {ALLOWED_DM_RF_SCOPES!r}, got {rf_scope!r}"
        )

    zero_op_sends = payload.get("zero_operator_chat_or_channel_sends")
    if not isinstance(zero_op_sends, bool):
        raise BleCompanionBenchError("zero_operator_chat_or_channel_sends must be a boolean")

    for guard_key in SAFETY_GUARD_KEYS:
        if payload.get(guard_key) is not True:
            raise BleCompanionBenchError(f"BLE bench safety guard {guard_key} must be true")

    for obs_key in CORE_OBSERVATION_BOOL_KEYS:
        if not isinstance(payload.get(obs_key), bool):
            raise BleCompanionBenchError(f"{obs_key} must be a boolean")

    dm_delivered = payload.get("dm_delivery_confirmed_on_third_test_node")
    dm_ack = payload.get("dm_routing_ack_on_adv")
    if rf_scope == "not_in_current_no_operator_tx_scope":
        if zero_op_sends is not True:
            raise BleCompanionBenchError(
                "zero_operator_chat_or_channel_sends must be true when "
                "two_way_dm_rf_scope='not_in_current_no_operator_tx_scope'"
            )
        if dm_delivered is not None or dm_ack is not None:
            raise BleCompanionBenchError(
                "dm_delivery_confirmed_on_third_test_node and dm_routing_ack_on_adv must be null "
                "when two_way_dm_rf_scope='not_in_current_no_operator_tx_scope'"
            )
    else:
        if isolation_mode != "physically_rf_isolated_shield_or_dummy_load":
            raise BleCompanionBenchError(
                "isolated_three_device_rf_lab_authorized requires "
                "peer_subghz_isolation_mode='physically_rf_isolated_shield_or_dummy_load'"
            )
        if zero_op_sends is not False:
            raise BleCompanionBenchError(
                "zero_operator_chat_or_channel_sends must be false when recording a 3-device RF DM test"
            )
        if not isinstance(dm_delivered, bool) or not isinstance(dm_ack, bool):
            raise BleCompanionBenchError(
                "dm_delivery_confirmed_on_third_test_node and dm_routing_ack_on_adv must be booleans "
                "when two_way_dm_rf_scope='isolated_three_device_rf_lab_authorized'"
            )

    if not payload["scan_discovered_peer"] and payload["pin_pairing_succeeded"]:
        raise BleCompanionBenchError(
            "cannot report pin_pairing_succeeded=true when scan_discovered_peer=false"
        )
    if not payload["pin_pairing_succeeded"] and payload["auto_jumped_to_chats_after_first_sync"]:
        raise BleCompanionBenchError(
            "cannot report auto_jumped_to_chats_after_first_sync=true when pin_pairing_succeeded=false"
        )
    if not payload["auto_jumped_to_chats_after_first_sync"] and (
        payload["chats_header_bt_rune_green"]
        or payload["inbound_cyrillic_and_nordic_latin1_rendered_without_sd"]
        or payload["manual_r_reconnect_from_companion_link_ok"]
        or payload["peer_reboot_auto_reconnect_ok"]
        or payload["adv_cold_reboot_bond_reconnect_ok"]
        or payload["readonly_remote_settings_mirror_verified"]
        or dm_delivered is True
        or dm_ack is True
    ):
        raise BleCompanionBenchError(
            "post-sync BLE observations cannot be true when auto_jumped_to_chats_after_first_sync=false"
        )

    failed_checks = [key for key in CORE_OBSERVATION_BOOL_KEYS if payload[key] is not True]
    if rf_scope == "isolated_three_device_rf_lab_authorized":
        if dm_delivered is not True:
            failed_checks.append("dm_delivery_confirmed_on_third_test_node")
        if dm_ack is not True:
            failed_checks.append("dm_routing_ack_on_adv")

    verdict = (
        "verified_ble_companion_with_isolated_rf_dm"
        if (not failed_checks and rf_scope == "isolated_three_device_rf_lab_authorized")
        else "verified_ble_companion_without_operator_tx"
        if not failed_checks
        else "failed"
    )
    return {
        "target_adv_version": target_ver,
        "peer_hardware_family": peer_family,
        "peer_firmware_version": peer_fw,
        "pin_kind": pin_kind,
        "peer_subghz_isolation_mode": isolation_mode,
        "two_way_dm_rf_scope": rf_scope,
        "font_ui_value": font_ui,
        "verdict": verdict,
        "failed_checks": failed_checks,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    init_p = sub.add_parser(
        "init-receipt",
        help="create an exclusive 0600 unexecuted BLE Companion bench receipt template",
    )
    init_p.add_argument("--output", required=True, type=Path)
    init_p.add_argument("--adv-version", default="1.1.2")

    ver_p = sub.add_parser(
        "verify",
        help="validate a local physical BLE Companion bench receipt",
    )
    ver_p.add_argument("--receipt", required=True, type=Path)
    ver_p.add_argument("--adv-version")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init-receipt":
            write_exclusive_template(output_path=args.output, adv_version=args.adv_version)
            print(json.dumps({"initialized": True}, ensure_ascii=False))
            return 0
        if args.command == "verify":
            result = verify_ble_receipt(
                receipt_path=args.receipt,
                expected_adv_version=args.adv_version,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["verdict"].startswith("verified_ble_companion") else 1
    except (OSError, BleCompanionBenchError) as error:
        sys.exit(str(error))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
