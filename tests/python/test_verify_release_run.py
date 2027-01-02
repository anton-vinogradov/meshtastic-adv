import copy
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
import stat
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "verify_release_run", ROOT / "scripts/verify_release_run.py"
)
run_verifier = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = run_verifier
SPEC.loader.exec_module(run_verifier)


RUN_ID = 37956420999
TAG = "v1.1.3"
VERSION = "1.1.3"
COMMIT = "ec63cc3a0f4b72859cb95f1bbeb70e1a59b41cea"
FIXED_NOW = datetime(2026, 10, 10, 12, 0, 0, tzinfo=timezone.utc)
EXPECTED_DEMO_FRAMES = 38

LISTING_TEXT = (
    "Title: Meshtastic ADV — Cardputer keyboard client\n"
    "Maintainer preface.\n"
    "---\n"
    "Keyboard-first Meshtastic client for the M5Stack Cardputer ADV.\n"
)


def digest_of(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode("utf-8")).hexdigest()


def make_png_1000(rgb: tuple[int, int, int] = (5, 6, 10)) -> bytes:
    def chunk(name: bytes, value: bytes) -> bytes:
        checksum = zlib.crc32(name + value) & 0xFFFFFFFF
        return struct.pack(">I", len(value)) + name + value + struct.pack(">I", checksum)

    scanline = b"\x00" + bytes(rgb) * 1000
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1000, 1000, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(scanline * 1000, 1))
        + chunk(b"IEND", b"")
    )


def make_merged_bytes(factory_bytes: bytes) -> bytes:
    padding = bytes(0x340000 - len(factory_bytes))
    return factory_bytes + padding + b"AUF2glyph-table"


class ReleaseRunVerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _base_fixtures(self) -> tuple[dict, dict, dict]:
        run_payload = {
            "id": RUN_ID,
            "run_attempt": 3,
            "event": "push",
            "head_branch": TAG,
            "head_sha": COMMIT,
            "path": ".github/workflows/build.yml",
            "status": "completed",
            "conclusion": "failure",
        }
        jobs_payload = {
            "jobs": [
                {
                    "id": 113939205058,
                    "name": "host-tests",
                    "run_attempt": 3,
                    "status": "completed",
                    "conclusion": "success",
                    "started_at": "2026-10-09T16:04:25Z",
                    "completed_at": "2026-10-09T16:05:45Z",
                },
                {
                    "id": 113939270420,
                    "name": "firmware",
                    "run_attempt": 3,
                    "status": "completed",
                    "conclusion": "success",
                    "started_at": "2026-10-09T16:04:25Z",
                    "completed_at": "2026-10-09T16:11:40Z",
                },
                {
                    "id": 113939211179,
                    "name": "release-hil",
                    "run_attempt": 3,
                    "status": "completed",
                    "conclusion": "success",
                    "started_at": "2026-10-09T17:21:43Z",
                    "completed_at": "2026-10-09T17:34:22Z",
                },
                {
                    "id": 113944489218,
                    "name": "release",
                    "run_attempt": 3,
                    "status": "completed",
                    "conclusion": "failure",
                    "started_at": "2026-10-09T17:34:25Z",
                    "completed_at": "2026-10-09T17:36:20Z",
                },
            ]
        }
        wf_meta = {
            "id": RUN_ID,
            "head_branch": TAG,
            "head_sha": COMMIT,
        }
        artifacts_payload = {
            "artifacts": [
                {
                    "id": 11634500111,
                    "name": "release-catalog-bundle",
                    "expired": False,
                    "created_at": "2026-10-09T17:35:10Z",
                    "expires_at": "2027-01-07T17:35:10Z",
                    "workflow_run": dict(wf_meta),
                    "digest": digest_of("catalog-bundle-attempt-3"),
                },
                {
                    "id": 11634271899,
                    "name": "release-hil-evidence",
                    "expired": False,
                    "created_at": "2026-10-09T17:34:16Z",
                    "expires_at": "2027-01-07T17:21:10Z",
                    "workflow_run": dict(wf_meta),
                    "digest": digest_of("hil-attempt-3"),
                },
                {
                    "id": 11631143189,
                    "name": "release-hil-evidence",
                    "expired": False,
                    "created_at": "2026-10-09T16:37:51Z",
                    "expires_at": "2027-01-07T16:36:16Z",
                    "workflow_run": dict(wf_meta),
                    "digest": digest_of("hil-attempt-2"),
                },
                {
                    "id": 11628866395,
                    "name": "firmware-factory",
                    "expired": False,
                    "created_at": "2026-10-09T16:11:35Z",
                    "expires_at": "2027-01-07T16:04:23Z",
                    "workflow_run": dict(wf_meta),
                    "digest": digest_of("fw-attempt-1"),
                },
                {
                    "id": 11628866300,
                    "name": "firmware-verification",
                    "expired": False,
                    "created_at": "2026-10-09T16:11:30Z",
                    "expires_at": "2027-01-07T16:04:23Z",
                    "workflow_run": dict(wf_meta),
                    "digest": digest_of("fw-ver-attempt-1"),
                },
                {
                    "id": 11628100200,
                    "name": "host-verification",
                    "expired": False,
                    "created_at": "2026-10-09T16:05:42Z",
                    "expires_at": "2027-01-07T16:04:23Z",
                    "workflow_run": dict(wf_meta),
                    "digest": digest_of("host-ver-attempt-1"),
                },
                {
                    "id": 11628269146,
                    "name": "release-hil-evidence",
                    "expired": False,
                    "created_at": "2026-10-09T16:16:52Z",
                    "expires_at": "2027-01-07T16:04:23Z",
                    "workflow_run": dict(wf_meta),
                    "digest": digest_of("hil-attempt-1"),
                },
            ]
        }
        return run_payload, jobs_payload, artifacts_payload

    def _write_valid_firmware_and_hil_summary(self) -> tuple[Path, Path, bytes, bytes]:
        fw_dir = self.root / "finish-firmware"
        fw_dir.mkdir(parents=True, exist_ok=True)
        app_bytes = b"adv-application-image-v1.1.3-bytes"
        bootloader_and_partitions = bytes([0xE9]) + b"boot+partitions" + bytes(
            0x10000 - 1 - len(b"boot+partitions")
        )
        factory_bytes = bootloader_and_partitions + app_bytes + b"\xff" * 64
        (fw_dir / "firmware-cardputer-adv-v1.1.3.factory.bin").write_bytes(factory_bytes)
        (fw_dir / "firmware-cardputer-adv-v1.1.3.bin").write_bytes(app_bytes)

        summary_path = self.root / "summary.json"
        summary_path.write_text(
            json.dumps(
                {
                    "failures": 0,
                    "release_image_sha256": hashlib.sha256(app_bytes).hexdigest(),
                    "release_factory_sha256": hashlib.sha256(factory_bytes).hexdigest(),
                }
            ),
            encoding="utf-8",
        )
        return fw_dir, summary_path, factory_bytes, app_bytes

    def test_recovery_checks_each_job_including_legacy_full_hil(self):
        def report(*names):
            return {
                "suite": "meshtastic-adv-verification", "planned": len(names), "status": "passed",
                "results": [{"name": n, "status": "passed", "returncode": 0} for n in names],
            }

        def check(*reports, accepted):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "report.json"
                def verify():
                    for data, stages in zip(reports, (run_verifier.EXPECTED_HOST_STAGES,
                                                      run_verifier.EXPECTED_FIRMWARE_STAGES,
                                                      run_verifier.EXPECTED_HIL_STAGES)):
                        path.write_text(json.dumps(data))
                        run_verifier.verify_stage_report(path, stages, "job")
                if accepted:
                    verify()
                else:
                    with self.assertRaises(run_verifier.ReleaseRunVerificationError):
                        verify()

        host = report("syntax/python", "syntax/shell", "host/unit", "host/sanitizers")
        firmware = report("firmware/build-hil", "firmware/build-release",
                          "firmware/size-release", "firmware/size-hil")
        usb = report("hardware/usb-cardputer")
        full = report(*(r["name"] for job in (host, firmware, usb) for r in job["results"]))
        check(host, firmware, usb, accepted=True)
        check(host, firmware, full, accepted=True)
        check(host, usb, firmware, accepted=False)
        check(host, firmware, dict(usb, suite="other"), accepted=False)
        check(host, firmware, report("hardware/usb-cardputer", "host/unit"), accepted=False)
        check(host, firmware, report("hardware/usb-cardputer", "extra"), accepted=False)
        check(host, firmware, report(), accepted=False)
        check(firmware, host, usb, accepted=False)
        check(host, firmware, dict(usb, planned=2), accepted=False)
        check(host, firmware, dict(usb, status="failed"), accepted=False)
        check(host, report("firmware/build-hil", "firmware/build-hil",
                           "firmware/size-release", "firmware/size-hil"), usb, accepted=False)
        host["results"][0]["returncode"] = 1
        check(host, firmware, full, accepted=False)

    def _write_stage_report(self, path: Path, stage_names: tuple[str, ...]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "suite": "meshtastic-adv-verification",
                    "status": "passed",
                    "planned": len(stage_names),
                    "results": [
                        {"name": name, "status": "passed", "returncode": 0}
                        for name in stage_names
                    ],
                }
            ),
            encoding="utf-8",
        )

    def _write_valid_evidence_tree(self) -> tuple[Path, Path, Path, Path, bytes]:
        host_dir = self.root / "evidence-host"
        fw_ver_dir = self.root / "evidence-fw-ver"
        fw_dir, _standalone_summary, factory_bytes, app_bytes = (
            self._write_valid_firmware_and_hil_summary()
        )
        hil_dir = self.root / "evidence-hil"
        (hil_dir / "media").mkdir(parents=True, exist_ok=True)
        (hil_dir / "media/hero.png").write_bytes(b"\x89PNG-hero")

        self._write_stage_report(host_dir / "report.json", run_verifier.EXPECTED_HOST_STAGES)
        self._write_stage_report(
            fw_ver_dir / "report.json",
            run_verifier.EXPECTED_FIRMWARE_STAGES,
        )
        self._write_stage_report(hil_dir / "report.json", run_verifier.EXPECTED_HIL_STAGES)

        (hil_dir / "usb").mkdir(parents=True, exist_ok=True)
        (hil_dir / "usb/summary.json").write_text(
            json.dumps(
                {
                    "failures": 0,
                    "hil_flash_attempted": True,
                    "production_restored": True,
                    "configuration_preserved": True,
                    "filesystem_captured": True,
                    "filesystem_restored": True,
                    "production_wifi_requested": True,
                    "production_wifi_validated": True,
                    "release_image_sha256": hashlib.sha256(app_bytes).hexdigest(),
                    "release_factory_sha256": hashlib.sha256(factory_bytes).hexdigest(),
                    "production_wifi": {
                        "validated": True,
                        "stable_reboot_counter": True,
                        "soak_seconds": 14412.5,
                        "required_soak_seconds": 14400.0,
                        "mesh_writes": 0,
                        "admin_writes": 0,
                        "chat_writes": 0,
                    },
                    "production_wifi_transport": {
                        "kind": "zoo-ssh",
                        "started": True,
                        "healthy": True,
                        "closed": True,
                        "validated": True,
                    },
                    "zoo_hil": {
                        "acquired": True,
                        "required": True,
                        "validated": True,
                        "ownership_preserved": True,
                        "release_acknowledged": True,
                    },
                }
            ),
            encoding="utf-8",
        )

        for smoke_suite in ("smoke-before", "smoke-after"):
            suite_dir = hil_dir / "usb" / smoke_suite
            suite_dir.mkdir(parents=True, exist_ok=True)
            (suite_dir / "report.json").write_text(
                json.dumps(
                    {
                        "summary": {
                            "tests": len(run_verifier.EXPECTED_SMOKE_CASES),
                            "failures": 0,
                        },
                        "cases": [
                            {"name": name, "status": "passed"}
                            for name in run_verifier.EXPECTED_SMOKE_CASES
                        ],
                    }
                ),
                encoding="utf-8",
            )

        msg_dir = hil_dir / "usb/message-flow"
        msg_dir.mkdir(parents=True, exist_ok=True)
        (msg_dir / "report.json").write_text(
            json.dumps(
                {
                    "summary": {
                        "tests": len(run_verifier.EXPECTED_MESSAGE_FLOW_CASES),
                        "failures": 0,
                    },
                    "cases": [
                        {"name": name, "status": "passed"}
                        for name in run_verifier.EXPECTED_MESSAGE_FLOW_CASES
                    ],
                }
            ),
            encoding="utf-8",
        )

        vis_dir = hil_dir / "usb/visual"
        vis_dir.mkdir(parents=True, exist_ok=True)
        (vis_dir / "report.json").write_text(
            json.dumps(
                {
                    "summary": {"tests": 1, "failures": 0},
                    "cases": [
                        {
                            "name": "visual/demo-matrix",
                            "status": "passed",
                            "data": {
                                "frames": EXPECTED_DEMO_FRAMES,
                                "unique": EXPECTED_DEMO_FRAMES,
                                "post_reboot": {
                                    "radio_tx": "0",
                                    "backend": "onboard",
                                    "mode": "chats",
                                },
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return host_dir, fw_ver_dir, fw_dir, hil_dir, factory_bytes

    def test_resolve_artifacts_binds_multi_attempt_hil_and_reused_earlier_jobs(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        resolved = run_verifier.resolve_run_artifacts(
            run_payload=run_p,
            jobs_payload=jobs_p,
            artifacts_payload=arts_p,
            run_id=RUN_ID,
            tag=TAG,
            commit=COMMIT,
            now_utc=FIXED_NOW,
        )
        self.assertEqual(resolved["host_artifact_id"], 11628100200)
        self.assertEqual(resolved["firmware_verification_artifact_id"], 11628866300)
        self.assertEqual(resolved["firmware_artifact_id"], 11628866395)
        self.assertEqual(resolved["hil_artifact_id"], 11634271899)
        self.assertNotIn("catalog_artifact_id", resolved)

    def test_resolve_artifacts_binds_release_catalog_bundle_when_required(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        resolved = run_verifier.resolve_run_artifacts(
            run_payload=run_p,
            jobs_payload=jobs_p,
            artifacts_payload=arts_p,
            run_id=RUN_ID,
            tag=TAG,
            commit=COMMIT,
            require_catalog_bundle=True,
            now_utc=FIXED_NOW,
        )
        self.assertEqual(resolved["catalog_artifact_id"], 11634500111)
        self.assertEqual(
            resolved["catalog_artifact_digest"],
            digest_of("catalog-bundle-attempt-3"),
        )

    def test_resolve_artifacts_rejects_missing_catalog_bundle_when_required(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        arts_p["artifacts"] = [
            item
            for item in arts_p["artifacts"]
            if item["name"] != "release-catalog-bundle"
        ]
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "no 'release-catalog-bundle' artifact",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                require_catalog_bundle=True,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_catalog_bundle_predating_hil_evidence(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        for job in jobs_p["jobs"]:
            if job["name"] == "release":
                job["started_at"] = "2026-10-09T17:34:20Z"
        arts_p["artifacts"][1]["created_at"] = "2026-10-09T17:34:24Z"
        arts_p["artifacts"][0]["created_at"] = "2026-10-09T17:34:21Z"
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "release-catalog-bundle artifact predates release-hil-evidence",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                require_catalog_bundle=True,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_supports_paginated_slurp_responses(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        paginated_jobs = [{"jobs": jobs_p["jobs"][:2]}, {"jobs": jobs_p["jobs"][2:]}]
        paginated_arts = [
            {"artifacts": arts_p["artifacts"][:3]},
            {"artifacts": arts_p["artifacts"][3:]},
        ]
        resolved = run_verifier.resolve_run_artifacts(
            run_payload=run_p,
            jobs_payload=paginated_jobs,
            artifacts_payload=paginated_arts,
            run_id=RUN_ID,
            tag=TAG,
            commit=COMMIT,
            require_catalog_bundle=True,
            now_utc=FIXED_NOW,
        )
        self.assertEqual(resolved["hil_artifact_id"], 11634271899)
        self.assertEqual(resolved["catalog_artifact_id"], 11634500111)

    def test_resolve_artifacts_rejects_already_successful_run(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        run_p["conclusion"] = "success"
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "not a completed failed push run",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_failed_hil_job(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        for job in jobs_p["jobs"]:
            if job["name"] == "release-hil":
                job["conclusion"] = "failure"
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "release-hil",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_job_attempt_mismatch(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        jobs_p["jobs"][0]["run_attempt"] = 2
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "run_attempt",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_unexpected_extra_job(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        jobs_p["jobs"].append(
            {
                "id": 113999999999,
                "name": "unexpected-failed-gate",
                "run_attempt": 3,
                "status": "completed",
                "conclusion": "failure",
                "started_at": "2026-10-09T16:04:25Z",
                "completed_at": "2026-10-09T16:05:45Z",
            }
        )
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "unexpected workflow jobs",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_host_tests_completed_after_hil_started(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        for job in jobs_p["jobs"]:
            if job["name"] == "host-tests":
                job["started_at"] = "2026-10-09T17:25:00Z"
                job["completed_at"] = "2026-10-09T17:26:00Z"
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "host-tests job completed after release-hil started",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_firmware_completed_after_hil_started(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        for job in jobs_p["jobs"]:
            if job["name"] == "firmware":
                job["started_at"] = "2026-10-09T18:00:00Z"
                job["completed_at"] = "2026-10-09T18:07:00Z"
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "firmware job completed after release-hil started",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_expired_flag_on_artifact(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        arts_p["artifacts"][1]["expired"] = True
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "marked expired",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_past_expires_at_timestamp(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        future_now = datetime(2027, 2, 1, 0, 0, 0, tzinfo=timezone.utc)
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "expired at",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=future_now,
            )

    def test_resolve_artifacts_rejects_ambiguous_artifacts_within_job_window(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        dup = copy.deepcopy(arts_p["artifacts"][1])
        dup["id"] = 11634271900
        dup["created_at"] = "2026-10-09T17:34:18Z"
        arts_p["artifacts"].append(dup)
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "ambiguous 'release-hil-evidence' artifacts",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_newer_post_job_artifact_upload(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        rogue = copy.deepcopy(arts_p["artifacts"][1])
        rogue["id"] = 11639999999
        rogue["created_at"] = "2026-10-09T17:45:00Z"
        arts_p["artifacts"].append(rogue)
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "superseded by a newer upload outside job 'release-hil'",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_artifact_head_sha_mismatch(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        arts_p["artifacts"][1]["workflow_run"]["head_sha"] = "0" * 40
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "head_sha",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_resolve_artifacts_rejects_missing_or_invalid_artifact_digest(self):
        run_p, jobs_p, arts_p = self._base_fixtures()
        arts_p["artifacts"][1]["digest"] = "md5:1234"
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "lacks a valid sha256 digest",
        ):
            run_verifier.resolve_run_artifacts(
                run_payload=run_p,
                jobs_payload=jobs_p,
                artifacts_payload=arts_p,
                run_id=RUN_ID,
                tag=TAG,
                commit=COMMIT,
                now_utc=FIXED_NOW,
            )

    def test_verify_all_release_evidence_accepts_split_4_4_1_ci_reports_and_hil_suites(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, factory_bytes = self._write_valid_evidence_tree()
        verified = run_verifier.verify_all_release_evidence(
            host_dir=host_dir,
            firmware_verification_dir=fw_ver_dir,
            firmware_dir=fw_dir,
            hil_dir=hil_dir,
            expected_demo_frames=EXPECTED_DEMO_FRAMES,
        )
        self.assertEqual(verified["host_stages"], list(run_verifier.EXPECTED_HOST_STAGES))
        self.assertEqual(verified["firmware_stages"], list(run_verifier.EXPECTED_FIRMWARE_STAGES))
        self.assertEqual(verified["hil_stages"], list(run_verifier.EXPECTED_HIL_STAGES))
        self.assertEqual(verified["factory_sha256"], hashlib.sha256(factory_bytes).hexdigest())

    def test_verify_all_release_evidence_rejects_missing_host_stage(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        self._write_stage_report(host_dir / "report.json", run_verifier.EXPECTED_HOST_STAGES[:-1])
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "host-verification report.json is missing required stages",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )

    def test_verify_all_release_evidence_rejects_missing_firmware_stage(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        self._write_stage_report(
            fw_ver_dir / "report.json",
            run_verifier.EXPECTED_FIRMWARE_STAGES[:-1],
        )
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "firmware-verification report.json is missing required stages",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )

    def test_verify_all_release_evidence_rejects_missing_hil_stage(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        self._write_stage_report(hil_dir / "report.json", ("host/unit",))
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "HIL report.json is missing required stages",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )

    def test_verify_all_release_evidence_rejects_failed_stage_returncode(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        report = json.loads((hil_dir / "report.json").read_text(encoding="utf-8"))
        report["results"][0]["returncode"] = 1
        (hil_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "exited with returncode 1",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )

    def test_verify_all_release_evidence_rejects_raw_visual_frames_in_public_hil_tree(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        (hil_dir / "usb/visual/frames").mkdir(parents=True)
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "raw visual/frames directory must not exist",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )

    def test_verify_all_release_evidence_rejects_private_yaml_in_hil_tree(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        (hil_dir / "usb/config-before.yaml").write_text("secret: 1\n", encoding="utf-8")
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "forbidden private diagnostic file",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )

    def test_zero_failures_does_not_override_a_reported_error_or_missing_lease(self):
        _, _, _, hil_dir, _ = self._write_valid_evidence_tree()
        path = hil_dir / "usb/summary.json"
        summary = json.loads(path.read_text())
        def check():
            run_verifier.verify_hil_evidence_tree(
                hil_dir=hil_dir, expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )
        path.write_text(json.dumps(dict(summary, failure_type=None)))
        check()
        for key in ("failure_type", "restore_failure_type", "configuration_check_failure_type",
                    "production_wifi_failure_type"):
            path.write_text(json.dumps(dict(summary, **{key: "HilError"})))
            with self.assertRaisesRegex(run_verifier.ReleaseRunVerificationError, key):
                check()
        del summary["zoo_hil"]["acquired"]
        path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(run_verifier.ReleaseRunVerificationError, "zoo_hil"):
            check()

    def test_verify_all_release_evidence_rejects_incomplete_zoo_hil_or_wifi_soak(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        summary = json.loads((hil_dir / "usb/summary.json").read_text(encoding="utf-8"))
        summary["zoo_hil"]["release_acknowledged"] = False
        (hil_dir / "usb/summary.json").write_text(json.dumps(summary), encoding="utf-8")
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "zoo_hil coordination evidence is missing or incomplete",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )

    def test_verify_all_release_evidence_rejects_missing_message_flow_case(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        msg_report = json.loads(
            (hil_dir / "usb/message-flow/report.json").read_text(encoding="utf-8")
        )
        msg_report["cases"].pop()
        msg_report["summary"]["tests"] = len(msg_report["cases"])
        (hil_dir / "usb/message-flow/report.json").write_text(
            json.dumps(msg_report),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "HIL message-flow is missing required cases",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES,
            )

    def test_verify_all_release_evidence_rejects_demo_frame_count_mismatch(self):
        host_dir, fw_ver_dir, fw_dir, hil_dir, _factory = self._write_valid_evidence_tree()
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "visual/demo-matrix frame count or post_reboot state failed",
        ):
            run_verifier.verify_all_release_evidence(
                host_dir=host_dir,
                firmware_verification_dir=fw_ver_dir,
                firmware_dir=fw_dir,
                hil_dir=hil_dir,
                expected_demo_frames=EXPECTED_DEMO_FRAMES - 1,
            )

    def test_stage_and_verify_catalog_bundle_roundtrip(self):
        _fw_dir, _summary, factory_bytes, _app = self._write_valid_firmware_and_hil_summary()
        merged_path = self.root / "merged.bin"
        merged_path.write_bytes(make_merged_bytes(factory_bytes))
        cover_path = self.root / "cover.png"
        cover_path.write_bytes(make_png_1000())
        listing_path = self.root / "m5burner-card.txt"
        listing_path.write_text(LISTING_TEXT, encoding="utf-8")
        bundle_dir = self.root / "catalog-bundle"

        staged = run_verifier.stage_catalog_bundle(
            tag=TAG,
            version=VERSION,
            commit=COMMIT,
            run_id=RUN_ID,
            merged_bin_path=merged_path,
            cover_path=cover_path,
            listing_path=listing_path,
            output_dir=bundle_dir,
        )
        verified = run_verifier.verify_catalog_bundle(
            bundle_dir=bundle_dir,
            tag=TAG,
            version=VERSION,
            commit=COMMIT,
            run_id=RUN_ID,
            merged_bin_path=merged_path,
            expected_listing_path=listing_path,
        )
        self.assertEqual(staged, verified)

    def test_verify_catalog_bundle_rejects_cover_byte_tampering(self):
        _fw_dir, _summary, factory_bytes, _app = self._write_valid_firmware_and_hil_summary()
        merged_path = self.root / "merged.bin"
        merged_path.write_bytes(make_merged_bytes(factory_bytes))
        cover_path = self.root / "cover.png"
        cover_path.write_bytes(make_png_1000((1, 2, 3)))
        listing_path = self.root / "m5burner-card.txt"
        listing_path.write_text(LISTING_TEXT, encoding="utf-8")
        bundle_dir = self.root / "catalog-bundle"

        run_verifier.stage_catalog_bundle(
            tag=TAG,
            version=VERSION,
            commit=COMMIT,
            run_id=RUN_ID,
            merged_bin_path=merged_path,
            cover_path=cover_path,
            listing_path=listing_path,
            output_dir=bundle_dir,
        )
        (bundle_dir / "m5burner-cover.png").write_bytes(make_png_1000((9, 8, 7)))
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "m5burner-cover.png bytes differ from catalog-manifest.json",
        ):
            run_verifier.verify_catalog_bundle(
                bundle_dir=bundle_dir,
                tag=TAG,
                version=VERSION,
                commit=COMMIT,
                run_id=RUN_ID,
                merged_bin_path=merged_path,
                expected_listing_path=listing_path,
            )

    def test_verify_downloaded_binaries_accepts_exact_factory_and_app_matching_hil_summary(self):
        fw_dir, summary_path, factory_bytes, app_bytes = self._write_valid_firmware_and_hil_summary()
        verified = run_verifier.verify_downloaded_binaries(
            firmware_dir=fw_dir,
            hil_summary_path=summary_path,
        )
        self.assertEqual(verified["factory_sha256"], hashlib.sha256(factory_bytes).hexdigest())
        self.assertEqual(verified["app_sha256"], hashlib.sha256(app_bytes).hexdigest())

    def test_verify_downloaded_binaries_rejects_bootloader_or_partition_tampering_via_factory_sha256(self):
        fw_dir, summary_path, factory_bytes, _app_bytes = self._write_valid_firmware_and_hil_summary()
        tampered = bytearray(factory_bytes)
        tampered[0x8000] ^= 0xFF
        (fw_dir / "firmware-cardputer-adv-v1.1.3.factory.bin").write_bytes(bytes(tampered))
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "differs from HIL release_factory_sha256",
        ):
            run_verifier.verify_downloaded_binaries(
                firmware_dir=fw_dir,
                hil_summary_path=summary_path,
            )

    def test_verify_downloaded_binaries_rejects_missing_release_factory_sha256_in_summary(self):
        fw_dir, summary_path, _factory_bytes, app_bytes = self._write_valid_firmware_and_hil_summary()
        summary_path.write_text(
            json.dumps({"release_image_sha256": hashlib.sha256(app_bytes).hexdigest()}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "lacks valid release_factory_sha256",
        ):
            run_verifier.verify_downloaded_binaries(
                firmware_dir=fw_dir,
                hil_summary_path=summary_path,
            )

    def test_verify_downloaded_binaries_rejects_app_sha256_mismatch(self):
        fw_dir, summary_path, factory_bytes, _app_bytes = self._write_valid_firmware_and_hil_summary()
        summary_path.write_text(
            json.dumps(
                {
                    "release_image_sha256": "f" * 64,
                    "release_factory_sha256": hashlib.sha256(factory_bytes).hexdigest(),
                }
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "differs from HIL release_image_sha256",
        ):
            run_verifier.verify_downloaded_binaries(
                firmware_dir=fw_dir,
                hil_summary_path=summary_path,
            )

    def test_verify_downloaded_binaries_rejects_factory_app_slice_mismatch(self):
        fw_dir, summary_path, factory_bytes, _app_bytes = self._write_valid_firmware_and_hil_summary()
        other_app = b"different-app-bytes-same-len-12345"
        (fw_dir / "firmware-cardputer-adv-v1.1.3.bin").write_bytes(other_app)
        summary_path.write_text(
            json.dumps(
                {
                    "release_image_sha256": hashlib.sha256(other_app).hexdigest(),
                    "release_factory_sha256": hashlib.sha256(factory_bytes).hexdigest(),
                }
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "factory/app byte mismatch at application offset 0x10000",
        ):
            run_verifier.verify_downloaded_binaries(
                firmware_dir=fw_dir,
                hil_summary_path=summary_path,
            )

    def test_verify_downloaded_binaries_rejects_symlink_inside_firmware_dir(self):
        fw_dir, summary_path, _factory_bytes, _app_bytes = self._write_valid_firmware_and_hil_summary()
        outside = self.root / "outside.bin"
        outside.write_bytes(b"outside")
        os.symlink(outside, fw_dir / "rogue-link.bin")
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "non-regular file",
        ):
            run_verifier.verify_downloaded_binaries(
                firmware_dir=fw_dir,
                hil_summary_path=summary_path,
            )

    def test_materialize_webburner_evidence_writes_owner_only_file_and_refuses_overwrite(self):
        raw = json.dumps(
            {
                "schema_version": 1,
                "catalog": "webburner",
                "verification_source": "manual_browser_download_receipt",
                "fid": "1897200000000001593",
                "version": "1.1.3",
                "size": 5671940,
                "sha256": "a" * 64,
                "verified_at_utc": "2026-10-10T11:30:00Z",
            }
        )
        target = self.root / "webburner-evidence.json"
        receipt = run_verifier.materialize_webburner_evidence(
            raw_json=raw,
            output_path=target,
        )
        self.assertEqual(receipt["version"], "1.1.3")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        with self.assertRaisesRegex(
            run_verifier.ReleaseRunVerificationError,
            "refusing to overwrite",
        ):
            run_verifier.materialize_webburner_evidence(
                raw_json=raw,
                output_path=target,
            )


if __name__ == "__main__":
    unittest.main()
