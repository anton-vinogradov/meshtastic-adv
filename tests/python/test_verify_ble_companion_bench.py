import contextlib
from datetime import datetime, timezone
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "verify_ble_companion_bench", ROOT / "scripts/verify_ble_companion_bench.py"
)
ble_bench = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ble_bench
SPEC.loader.exec_module(ble_bench)

FIXED_NOW = datetime(2026, 12, 27, 17, 0, 0, tzinfo=timezone.utc)


class BleCompanionBenchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _valid_no_operator_tx_receipt(self, **overrides: object) -> dict[str, object]:
        payload = ble_bench.build_template_receipt(adv_version="1.1.2")
        payload["bench_status"] = "executed_on_dedicated_spare_ble_bench"
        payload["recorded_at_utc"] = "2026-12-27T15:30:00Z"
        payload["adv_about_version"] = "1.1.2"
        payload["font_ui_value"] = "flash"
        payload["peer_hardware_family"] = "heltec"
        payload["peer_firmware_version"] = "2.7.26.54e0d8d"
        payload["pin_kind"] = "configured_fixed_pin"
        payload["peer_subghz_isolation_mode"] = "peer_subghz_tx_already_disabled_across_reboots"
        payload["two_way_dm_rf_scope"] = "not_in_current_no_operator_tx_scope"
        payload["zero_operator_chat_or_channel_sends"] = True
        payload["dm_delivery_confirmed_on_third_test_node"] = None
        payload["dm_routing_ack_on_adv"] = None
        for key in (*ble_bench.SAFETY_GUARD_KEYS, *ble_bench.CORE_OBSERVATION_BOOL_KEYS):
            payload[key] = True
        payload.update(overrides)
        return payload

    def _write_receipt(self, payload: dict[str, object], name: str = "receipt.json") -> Path:
        path = self.root / name
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def test_init_receipt_creates_exclusive_unexecuted_template(self):
        path = self.root / "ble-starter.json"
        ble_bench.write_exclusive_template(output_path=path, adv_version="1.1.2")
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["schema_version"], 2)
        self.assertEqual(saved["bench_status"], "template_not_executed")
        self.assertEqual(saved["peer_subghz_isolation_mode"], "")
        self.assertEqual(saved["two_way_dm_rf_scope"], "not_in_current_no_operator_tx_scope")
        self.assertIsNone(saved["dm_delivery_confirmed_on_third_test_node"])
        self.assertIsNone(saved["dm_routing_ack_on_adv"])

    def test_init_receipt_refuses_to_overwrite_existing_file(self):
        path = self.root / "ble-starter.json"
        ble_bench.write_exclusive_template(output_path=path, adv_version="1.1.2")
        with self.assertRaisesRegex(ble_bench.BleCompanionBenchError, "refusing to overwrite"):
            ble_bench.write_exclusive_template(output_path=path, adv_version="1.1.2")

    def test_verify_rejects_unexecuted_template_receipt(self):
        path = self.root / "ble-starter.json"
        ble_bench.write_exclusive_template(output_path=path, adv_version="1.1.2")
        with self.assertRaisesRegex(ble_bench.BleCompanionBenchError, "has not been executed"):
            ble_bench.verify_ble_receipt(receipt_path=path, now_utc=FIXED_NOW)

    def test_valid_ble_receipt_without_operator_tx_verifies_cleanly(self):
        result = ble_bench.verify_ble_receipt(
            receipt_path=self._write_receipt(self._valid_no_operator_tx_receipt()),
            expected_adv_version="1.1.2",
            now_utc=FIXED_NOW,
        )
        self.assertEqual(result["verdict"], "verified_ble_companion_without_operator_tx")
        self.assertEqual(
            result["peer_subghz_isolation_mode"],
            "peer_subghz_tx_already_disabled_across_reboots",
        )
        self.assertEqual(result["peer_firmware_version"], "2.7.26.54e0d8d")
        self.assertEqual(result["pin_kind"], "configured_fixed_pin")
        self.assertEqual(result["failed_checks"], [])

    def test_valid_physically_isolated_three_device_rf_lab_receipt_verifies_with_dm_fields(self):
        isolated = self._valid_no_operator_tx_receipt(
            peer_subghz_isolation_mode="physically_rf_isolated_shield_or_dummy_load",
            two_way_dm_rf_scope="isolated_three_device_rf_lab_authorized",
            zero_operator_chat_or_channel_sends=False,
            dm_delivery_confirmed_on_third_test_node=True,
            dm_routing_ack_on_adv=True,
        )
        result = ble_bench.verify_ble_receipt(
            receipt_path=self._write_receipt(isolated, "isolated-rf.json"),
            expected_adv_version="1.1.2",
            now_utc=FIXED_NOW,
        )
        self.assertEqual(result["verdict"], "verified_ble_companion_with_isolated_rf_dm")
        self.assertEqual(result["failed_checks"], [])

    def test_verify_rejects_missing_pre_power_subghz_isolation_mode(self):
        bad = self._valid_no_operator_tx_receipt(peer_subghz_isolation_mode="")
        with self.assertRaisesRegex(ble_bench.BleCompanionBenchError, "peer_subghz_isolation_mode"):
            ble_bench.verify_ble_receipt(
                receipt_path=self._write_receipt(bad, "missing-iso.json"),
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_three_device_rf_dm_when_peer_subghz_tx_is_disabled(self):
        contradictory_iso = self._valid_no_operator_tx_receipt(
            peer_subghz_isolation_mode="peer_subghz_tx_already_disabled_across_reboots",
            two_way_dm_rf_scope="isolated_three_device_rf_lab_authorized",
            zero_operator_chat_or_channel_sends=False,
            dm_delivery_confirmed_on_third_test_node=True,
            dm_routing_ack_on_adv=True,
        )
        with self.assertRaisesRegex(
            ble_bench.BleCompanionBenchError,
            "requires peer_subghz_isolation_mode='physically_rf_isolated_shield_or_dummy_load'",
        ):
            ble_bench.verify_ble_receipt(
                receipt_path=self._write_receipt(contradictory_iso, "bad-3dev-iso.json"),
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_non_null_dm_or_operator_sends_in_no_operator_tx_scope(self):
        bad_dm = self._valid_no_operator_tx_receipt(dm_routing_ack_on_adv=True)
        with self.assertRaisesRegex(
            ble_bench.BleCompanionBenchError,
            "must be null when two_way_dm_rf_scope='not_in_current_no_operator_tx_scope'",
        ):
            ble_bench.verify_ble_receipt(
                receipt_path=self._write_receipt(bad_dm, "bad-no-tx.json"),
                now_utc=FIXED_NOW,
            )

        bad_op_send = self._valid_no_operator_tx_receipt(zero_operator_chat_or_channel_sends=False)
        with self.assertRaisesRegex(
            ble_bench.BleCompanionBenchError,
            "zero_operator_chat_or_channel_sends must be true",
        ):
            ble_bench.verify_ble_receipt(
                receipt_path=self._write_receipt(bad_op_send, "bad-op-send.json"),
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_missing_unpaired_or_pre_power_isolation_safety_guards(self):
        for guard in (
            "adv_is_dedicated_blank_spare_without_sd_profile",
            "peer_is_dedicated_owned_test_node",
            "pair_is_previously_unpaired_with_no_saved_peer_addr",
            "peer_subghz_isolation_verified_before_power_and_across_reboot",
            "zero_remote_admin_or_config_writes",
        ):
            with self.subTest(guard=guard):
                bad = self._valid_no_operator_tx_receipt(**{guard: False})
                with self.assertRaisesRegex(
                    ble_bench.BleCompanionBenchError,
                    f"safety guard {guard} must be true",
                ):
                    ble_bench.verify_ble_receipt(
                        receipt_path=self._write_receipt(bad, f"{guard}.json"),
                        now_utc=FIXED_NOW,
                    )

    def test_verify_rejects_invalid_peer_firmware_version_or_legacy_pin_kind(self):
        bad_fw = self._valid_no_operator_tx_receipt(peer_firmware_version="unknown")
        with self.assertRaisesRegex(ble_bench.BleCompanionBenchError, "peer_firmware_version"):
            ble_bench.verify_ble_receipt(
                receipt_path=self._write_receipt(bad_fw, "bad-fw.json"),
                now_utc=FIXED_NOW,
            )

        bad_pin = self._valid_no_operator_tx_receipt(pin_kind="fixed_123456")
        with self.assertRaisesRegex(ble_bench.BleCompanionBenchError, "pin_kind"):
            ble_bench.verify_ble_receipt(
                receipt_path=self._write_receipt(bad_pin, "bad-pin.json"),
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_extra_free_text_keys(self):
        extra = self._valid_no_operator_tx_receipt(notes="free text forbidden")
        with self.assertRaisesRegex(ble_bench.BleCompanionBenchError, "unsupported extra keys"):
            ble_bench.verify_ble_receipt(
                receipt_path=self._write_receipt(extra, "extra.json"),
                now_utc=FIXED_NOW,
            )

    def test_verify_rejects_private_identifiers_in_receipt_strings(self):
        for leaked, label in (
            ("AA:BB:CC:DD:EE:FF", "MAC address"),
            ("!aabbccdd", "mesh node ID"),
            ("/dev/ttyACM0", "serial device path"),
            ("192.168.1.15", "IPv4 address"),
            ("https://meshtastic.org/e/#CgUYAyIBAQ", "channel URL"),
        ):
            with self.subTest(leaked=leaked):
                bad = self._valid_no_operator_tx_receipt(peer_hardware_family=leaked)
                with self.assertRaisesRegex(ble_bench.BleCompanionBenchError, label):
                    ble_bench.verify_ble_receipt(
                        receipt_path=self._write_receipt(bad, "leak.json"),
                        now_utc=FIXED_NOW,
                    )

    def test_verify_rejects_contradictory_post_sync_observations(self):
        contradictory = self._valid_no_operator_tx_receipt(
            auto_jumped_to_chats_after_first_sync=False
        )
        with self.assertRaisesRegex(
            ble_bench.BleCompanionBenchError,
            "post-sync BLE observations cannot be true when auto_jumped_to_chats_after_first_sync=false",
        ):
            ble_bench.verify_ble_receipt(
                receipt_path=self._write_receipt(contradictory),
                now_utc=FIXED_NOW,
            )

    def test_cli_verify_returns_nonzero_when_core_observation_failed(self):
        failed_reconnect = self._valid_no_operator_tx_receipt(peer_reboot_auto_reconnect_ok=False)
        path = self._write_receipt(failed_reconnect, "failed-reconnect.json")
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ble_bench.main(["verify", "--receipt", str(path), "--adv-version", "1.1.2"])
        self.assertEqual(rc, 1)

    def test_ble_protocol_doc_explains_boot_tx_and_non_bond_forget_and_has_clean_shell_blocks(self):
        doc = (ROOT / "hil/ble-companion-bench.md").read_text(encoding="utf-8")
        self.assertIn("new automated or physical BLE GATT bench run is claimed", doc)
        self.assertIn("NodeInfoModule.cpp:206-223", doc)
        self.assertIn("AdvUI.cpp:7414-7431", doc)
        self.assertIn("BLE pairing", doc)
        self.assertIn("Enter submit", doc)
        self.assertIn("without erasing stored ESP32 BLE bond", doc)
        self.assertIn("verified_ble_companion_without_operator_tx", doc)
        self.assertNotIn("RF-silent", doc)
        blocks = re.findall(r"```sh\n(.*?)```", doc, re.S)
        self.assertEqual(len(blocks), 2)
        for block in blocks:
            self.assertIsNone(re.search(r"<[A-Za-z0-9_-]+>", block))


if __name__ == "__main__":
    unittest.main()
