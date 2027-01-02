#!/usr/bin/env python3
"""Bind release recovery workflows to exact multi-attempt run artifacts and HIL evidence."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path


COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ARTIFACT_DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
UTC_ISO_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)
JOB_START_EARLY_SKEW = timedelta(seconds=5)
JOB_END_LATE_SKEW = timedelta(seconds=30)
MAX_EVIDENCE_JSON_BYTES = 64 * 1024
ESP_IMAGE_MAGIC = 0xE9
APP_PARTITION_OFFSET = 0x10000
FONT_PARTITION_OFFSET = 0x340000
FONT_MAGICS = (b"AUF1", b"AUF2")
COVER_PNG_HEADER_1000 = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR\x00\x00\x03\xe8\x00\x00\x03\xe8"
WEBBURNER_VERIFICATION_SOURCE = "manual_browser_download_receipt"

EXPECTED_JOB_CONCLUSIONS = {
    "host-tests": "success",
    "firmware": "success",
    "release-hil": "success",
    "release": "failure",
}
EXPECTED_HOST_STAGES = (
    "syntax/python",
    "syntax/shell",
    "host/unit",
    "host/sanitizers",
)
EXPECTED_FIRMWARE_STAGES = (
    "firmware/build-hil",
    "firmware/build-release",
    "firmware/size-release",
    "firmware/size-hil",
)
EXPECTED_HIL_STAGES = ("hardware/usb-cardputer",)
EXPECTED_SMOKE_CASES = (
    "boot/protocol/peripherals",
    "ui/home",
    "ui/nodes/search/back",
    "ui/settings/section",
    "ui/wifi/mqtt/read-only",
    "ui/about",
    "display/distinct-renders",
)
EXPECTED_MESSAGE_FLOW_CASES = (
    "ingress/incoming-unicode-dm",
    "ingress/reply-link",
    "ingress/reaction-without-bubble",
    "ingress/channel-broadcast",
    "ui/send-routing-filters-and-positive-ack",
    "ui/failed-reply-resend-preserves-wire-link",
    "ingress/malformed-protobuf-rejected",
    "companion/bounded-66-node-db-mirror",
    "storage/live-ring-to-flash-archive",
    "display/injected-conversation-render",
    "settings/ui-preferences-atomic-save",
    "storage/reboot-recovery",
    "storage/legacy-avs4-reaction-migrates-conservatively",
)


class ReleaseRunVerificationError(RuntimeError):
    """Raised when a workflow run, artifact set, report, or binary hash invariant fails."""


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _parse_utc_timestamp(raw_value: object, label: str) -> datetime:
    if not isinstance(raw_value, str) or not UTC_ISO_RE.fullmatch(raw_value):
        raise ReleaseRunVerificationError(f"missing or invalid {label}: {raw_value!r}")
    normalized = raw_value[:-1] + "+00:00" if raw_value.endswith("Z") else raw_value
    try:
        return datetime.fromisoformat(normalized).astimezone(timezone.utc)
    except ValueError as error:
        raise ReleaseRunVerificationError(f"invalid {label}: {raw_value!r}") from error


def _extract_paginated_list(raw_payload: object, key: str, label: str) -> list[dict[str, object]]:
    pages: list[object]
    if isinstance(raw_payload, dict):
        pages = [raw_payload]
    elif isinstance(raw_payload, list):
        pages = raw_payload
    else:
        raise ReleaseRunVerificationError(f"{label} payload must be a JSON object or list of pages")

    collected: list[dict[str, object]] = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get(key), list):
            raise ReleaseRunVerificationError(f"{label} page lacks list key {key!r}")
        for entry in page[key]:
            if not isinstance(entry, dict):
                raise ReleaseRunVerificationError(f"{label} contains a non-object item in {key!r}")
            collected.append(entry)
    return collected


def _select_job_bound_artifact(
    *,
    artifacts: list[dict[str, object]],
    artifact_name: str,
    job: dict[str, object],
    job_name: str,
    run_id: int,
    commit: str,
    now_utc: datetime,
) -> tuple[dict[str, object], datetime]:
    job_start = _parse_utc_timestamp(job.get("started_at"), f"{job_name} started_at")
    job_end = _parse_utc_timestamp(job.get("completed_at"), f"{job_name} completed_at")
    if job_end < job_start:
        raise ReleaseRunVerificationError(
            f"{job_name} completed_at precedes started_at"
        )

    candidates = [item for item in artifacts if item.get("name") == artifact_name]
    if not candidates:
        raise ReleaseRunVerificationError(
            f"run {run_id} has no {artifact_name!r} artifact"
        )

    parsed_candidates: list[tuple[dict[str, object], datetime]] = []
    for item in candidates:
        art_id = item.get("id")
        if not _is_strict_int(art_id) or int(art_id) <= 0:
            raise ReleaseRunVerificationError(
                f"artifact {artifact_name!r} has invalid numeric id: {art_id!r}"
            )
        wf_run = item.get("workflow_run")
        if not isinstance(wf_run, dict):
            raise ReleaseRunVerificationError(
                f"artifact {artifact_name!r} (id={art_id}) lacks workflow_run metadata"
            )
        if wf_run.get("id") != run_id:
            raise ReleaseRunVerificationError(
                f"artifact {artifact_name!r} (id={art_id}) belongs to run {wf_run.get('id')!r}, expected {run_id}"
            )
        if wf_run.get("head_sha") != commit:
            raise ReleaseRunVerificationError(
                f"artifact {artifact_name!r} (id={art_id}) head_sha {wf_run.get('head_sha')!r} differs from {commit}"
            )
        created_at = _parse_utc_timestamp(
            item.get("created_at"),
            f"artifact {artifact_name!r} (id={art_id}) created_at",
        )
        parsed_candidates.append((item, created_at))

    win_start = job_start - JOB_START_EARLY_SKEW
    win_end = job_end + JOB_END_LATE_SKEW
    in_window = [
        (item, created)
        for item, created in parsed_candidates
        if win_start <= created <= win_end
    ]
    if not in_window:
        raise ReleaseRunVerificationError(
            f"no {artifact_name!r} artifact was created during job {job_name!r} "
            f"({job.get('started_at')} .. {job.get('completed_at')})"
        )
    if len(in_window) > 1:
        ids = [item.get("id") for item, _ in in_window]
        raise ReleaseRunVerificationError(
            f"ambiguous {artifact_name!r} artifacts inside job {job_name!r}: {ids!r}"
        )

    selected, selected_created = in_window[0]
    selected_id = int(selected["id"])
    max_id = max(int(item["id"]) for item, _ in parsed_candidates)
    max_created = max(created for _, created in parsed_candidates)
    if selected_id != max_id or selected_created != max_created:
        raise ReleaseRunVerificationError(
            f"artifact {artifact_name!r} (id={selected_id}) is superseded by a newer "
            f"upload outside job {job_name!r}"
        )

    if selected.get("expired") is True:
        raise ReleaseRunVerificationError(
            f"artifact {artifact_name!r} (id={selected_id}) is marked expired"
        )
    if selected.get("expired") is not False:
        raise ReleaseRunVerificationError(
            f"artifact {artifact_name!r} (id={selected_id}) has invalid expired flag: {selected.get('expired')!r}"
        )
    expires_at = _parse_utc_timestamp(
        selected.get("expires_at"),
        f"artifact {artifact_name!r} (id={selected_id}) expires_at",
    )
    if expires_at <= now_utc:
        raise ReleaseRunVerificationError(
            f"artifact {artifact_name!r} (id={selected_id}) expired at {selected.get('expires_at')}"
        )

    raw_digest = selected.get("digest")
    if not isinstance(raw_digest, str) or not ARTIFACT_DIGEST_RE.fullmatch(raw_digest):
        raise ReleaseRunVerificationError(
            f"artifact {artifact_name!r} (id={selected_id}) lacks a valid sha256 digest: {raw_digest!r}"
        )
    return selected, selected_created


def resolve_run_artifacts(
    *,
    run_payload: object,
    jobs_payload: object,
    artifacts_payload: object,
    run_id: int,
    tag: str,
    commit: str,
    require_catalog_bundle: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, object]:
    if run_id <= 0:
        raise ReleaseRunVerificationError(f"invalid run_id: {run_id!r}")
    if not tag or not tag.startswith("v"):
        raise ReleaseRunVerificationError(f"invalid release tag: {tag!r}")
    normalized_commit = commit.strip().lower()
    if not COMMIT_SHA_RE.fullmatch(normalized_commit):
        raise ReleaseRunVerificationError(f"invalid 40-char commit SHA: {commit!r}")

    if not isinstance(run_payload, dict):
        raise ReleaseRunVerificationError("run metadata must be a JSON object")
    if run_payload.get("id") != run_id:
        raise ReleaseRunVerificationError(
            f"run metadata id {run_payload.get('id')!r} differs from requested {run_id}"
        )
    if (
        run_payload.get("event") != "push"
        or run_payload.get("head_branch") != tag
        or str(run_payload.get("head_sha") or "").lower() != normalized_commit
        or run_payload.get("path") != ".github/workflows/build.yml"
        or run_payload.get("status") != "completed"
        or run_payload.get("conclusion") != "failure"
    ):
        raise ReleaseRunVerificationError(
            f"run {run_id} is not a completed failed push run of build.yml for {tag}@{normalized_commit}"
        )
    run_attempt = run_payload.get("run_attempt")
    if not _is_strict_int(run_attempt) or int(run_attempt) < 1:
        raise ReleaseRunVerificationError(
            f"run {run_id} has invalid run_attempt: {run_attempt!r}"
        )

    jobs = _extract_paginated_list(jobs_payload, "jobs", "jobs")
    if not jobs:
        raise ReleaseRunVerificationError(f"run {run_id} returned an empty jobs list")
    for job_entry in jobs:
        if job_entry.get("status") != "completed":
            raise ReleaseRunVerificationError(
                f"job {job_entry.get('name')!r} is not completed: {job_entry.get('status')!r}"
            )
        if job_entry.get("run_attempt") != run_attempt:
            raise ReleaseRunVerificationError(
                f"job {job_entry.get('name')!r} run_attempt {job_entry.get('run_attempt')!r} "
                f"differs from run_attempt {run_attempt}"
            )

    matched_jobs: dict[str, dict[str, object]] = {}
    for expected_name, expected_conclusion in EXPECTED_JOB_CONCLUSIONS.items():
        by_name = [item for item in jobs if item.get("name") == expected_name]
        if len(by_name) != 1 or by_name[0].get("conclusion") != expected_conclusion:
            raise ReleaseRunVerificationError(
                f"run {run_id} must contain exactly one {expected_name!r} job with "
                f"conclusion={expected_conclusion!r}"
            )
        matched_jobs[expected_name] = by_name[0]
    if len(jobs) != len(EXPECTED_JOB_CONCLUSIONS):
        unexpected = sorted(
            str(item.get("name"))
            for item in jobs
            if item.get("name") not in EXPECTED_JOB_CONCLUSIONS
        )
        raise ReleaseRunVerificationError(
            f"run {run_id} contains unexpected workflow jobs: {unexpected!r}"
        )

    host_job = matched_jobs["host-tests"]
    fw_job = matched_jobs["firmware"]
    hil_job = matched_jobs["release-hil"]
    rel_job = matched_jobs["release"]

    host_end = _parse_utc_timestamp(host_job.get("completed_at"), "host-tests completed_at")
    fw_end = _parse_utc_timestamp(fw_job.get("completed_at"), "firmware completed_at")
    hil_start = _parse_utc_timestamp(hil_job.get("started_at"), "release-hil started_at")
    hil_end = _parse_utc_timestamp(hil_job.get("completed_at"), "release-hil completed_at")
    rel_start = _parse_utc_timestamp(rel_job.get("started_at"), "release started_at")

    if host_end > hil_start + JOB_START_EARLY_SKEW:
        raise ReleaseRunVerificationError(
            "host-tests job completed after release-hil started"
        )
    if fw_end > hil_start + JOB_START_EARLY_SKEW:
        raise ReleaseRunVerificationError(
            "firmware job completed after release-hil started; HIL did not test this firmware build"
        )
    if hil_end > rel_start + JOB_START_EARLY_SKEW:
        raise ReleaseRunVerificationError(
            "release-hil job completed after release started"
        )

    current_now = (now_utc if now_utc is not None else datetime.now(timezone.utc)).astimezone(
        timezone.utc
    )
    artifacts = _extract_paginated_list(artifacts_payload, "artifacts", "artifacts")

    host_art, host_created = _select_job_bound_artifact(
        artifacts=artifacts,
        artifact_name="host-verification",
        job=host_job,
        job_name="host-tests",
        run_id=run_id,
        commit=normalized_commit,
        now_utc=current_now,
    )
    fw_ver_art, fw_ver_created = _select_job_bound_artifact(
        artifacts=artifacts,
        artifact_name="firmware-verification",
        job=fw_job,
        job_name="firmware",
        run_id=run_id,
        commit=normalized_commit,
        now_utc=current_now,
    )
    fw_art, fw_created = _select_job_bound_artifact(
        artifacts=artifacts,
        artifact_name="firmware-factory",
        job=fw_job,
        job_name="firmware",
        run_id=run_id,
        commit=normalized_commit,
        now_utc=current_now,
    )
    hil_art, hil_created = _select_job_bound_artifact(
        artifacts=artifacts,
        artifact_name="release-hil-evidence",
        job=hil_job,
        job_name="release-hil",
        run_id=run_id,
        commit=normalized_commit,
        now_utc=current_now,
    )
    if hil_created < host_created or hil_created < fw_ver_created or hil_created < fw_created:
        raise ReleaseRunVerificationError(
            "release-hil-evidence artifact predates host or firmware artifacts"
        )

    result: dict[str, object] = {
        "run_id": run_id,
        "run_attempt": int(run_attempt),
        "tag": tag,
        "commit": normalized_commit,
        "host_artifact_id": int(host_art["id"]),
        "host_artifact_digest": str(host_art["digest"]),
        "firmware_verification_artifact_id": int(fw_ver_art["id"]),
        "firmware_verification_artifact_digest": str(fw_ver_art["digest"]),
        "firmware_artifact_id": int(fw_art["id"]),
        "firmware_artifact_digest": str(fw_art["digest"]),
        "hil_artifact_id": int(hil_art["id"]),
        "hil_artifact_digest": str(hil_art["digest"]),
    }

    if require_catalog_bundle:
        cat_art, cat_created = _select_job_bound_artifact(
            artifacts=artifacts,
            artifact_name="release-catalog-bundle",
            job=rel_job,
            job_name="release",
            run_id=run_id,
            commit=normalized_commit,
            now_utc=current_now,
        )
        if cat_created < hil_created:
            raise ReleaseRunVerificationError(
                "release-catalog-bundle artifact predates release-hil-evidence"
            )
        result["catalog_artifact_id"] = int(cat_art["id"])
        result["catalog_artifact_digest"] = str(cat_art["digest"])

    return result


def _ensure_no_symlinks(directory: Path, label: str) -> None:
    if not directory.is_dir() or directory.is_symlink():
        raise ReleaseRunVerificationError(
            f"{label} directory is missing or a symlink: {directory}"
        )
    for root, dirnames, filenames in os.walk(directory, followlinks=False):
        root_path = Path(root)
        for dirname in dirnames:
            candidate = root_path / dirname
            if candidate.is_symlink():
                raise ReleaseRunVerificationError(
                    f"refusing symlink directory in {label}: {candidate}"
                )
        for filename in filenames:
            candidate = root_path / filename
            if candidate.is_symlink() or not candidate.is_file():
                raise ReleaseRunVerificationError(
                    f"refusing non-regular file in {label}: {candidate}"
                )


def _read_json_object(path: Path, label: str) -> dict[str, object]:
    if not path.is_file() or path.is_symlink():
        raise ReleaseRunVerificationError(f"{label} is missing or a symlink: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReleaseRunVerificationError(f"{label} is not valid JSON") from error
    if not isinstance(payload, dict):
        raise ReleaseRunVerificationError(f"{label} must be a JSON object")
    return payload


def verify_stage_report(
    report_path: Path,
    expected_stages: tuple[str, ...],
    label: str,
) -> None:
    payload = _read_json_object(report_path, f"{label} report.json")
    if payload.get("suite") != "meshtastic-adv-verification":
        raise ReleaseRunVerificationError(f"{label} report.json has the wrong suite")
    if payload.get("status") != "passed":
        raise ReleaseRunVerificationError(
            f"{label} report.json status is {payload.get('status')!r}, expected 'passed'"
        )
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        raise ReleaseRunVerificationError(f"{label} report.json lacks a non-empty results list")
    planned = payload.get("planned")
    if not _is_strict_int(planned) or int(planned) != len(results):
        raise ReleaseRunVerificationError(
            f"{label} report.json planned count {planned!r} differs from results length {len(results)}"
        )

    names: list[str] = []
    for entry in results:
        if not isinstance(entry, dict):
            raise ReleaseRunVerificationError(f"{label} report.json contains a non-object stage result")
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise ReleaseRunVerificationError(f"{label} report.json contains an unnamed stage")
        if entry.get("status") != "passed":
            raise ReleaseRunVerificationError(
                f"{label} stage {name!r} has status {entry.get('status')!r}"
            )
        rc = entry.get("returncode")
        if not _is_strict_int(rc) or int(rc) != 0:
            raise ReleaseRunVerificationError(
                f"{label} stage {name!r} exited with returncode {rc!r}"
            )
        names.append(name)

    if len(set(names)) != len(names):
        raise ReleaseRunVerificationError(f"{label} report.json contains duplicate stage entries")
    # Earlier tags reran all checks in the HIL job. Accept only the complete legacy set.
    if expected_stages == EXPECTED_HIL_STAGES and set(names) == set(
        EXPECTED_HOST_STAGES + EXPECTED_FIRMWARE_STAGES + EXPECTED_HIL_STAGES
    ):
        return
    missing = set(expected_stages) - set(names)
    if missing:
        raise ReleaseRunVerificationError(
            f"{label} report.json is missing required stages: {sorted(missing)!r}"
        )
    if len(names) != len(expected_stages):
        raise ReleaseRunVerificationError(f"{label} report.json contains unexpected stages")


def verify_hil_evidence_tree(
    *,
    hil_dir: Path,
    expected_demo_frames: int,
) -> dict[str, object]:
    if not _is_strict_int(expected_demo_frames) or expected_demo_frames <= 0:
        raise ReleaseRunVerificationError(
            f"expected_demo_frames must be a positive integer, got {expected_demo_frames!r}"
        )
    _ensure_no_symlinks(hil_dir, "HIL evidence")

    frames_dir = hil_dir / "usb/visual/frames"
    if frames_dir.exists() or frames_dir.is_symlink():
        raise ReleaseRunVerificationError(
            "raw visual/frames directory must not exist in public HIL evidence"
        )
    allowed_png = hil_dir / "media/hero.png"
    for candidate in hil_dir.rglob("*"):
        if not candidate.is_file():
            continue
        lower_name = candidate.name.lower()
        if (
            lower_name.endswith((".yaml", ".yml", ".rgb332"))
            or "config-before" in lower_name
        ):
            raise ReleaseRunVerificationError(
                f"forbidden private diagnostic file in public HIL evidence: {candidate}"
            )
        if lower_name.endswith(".png") and candidate != allowed_png:
            raise ReleaseRunVerificationError(
                f"unexpected PNG file in public HIL evidence: {candidate}"
            )

    verify_stage_report(hil_dir / "report.json", EXPECTED_HIL_STAGES, "HIL")

    summary = _read_json_object(hil_dir / "usb/summary.json", "HIL usb/summary.json")
    if not _is_strict_int(summary.get("failures")) or summary.get("failures") != 0:
        raise ReleaseRunVerificationError("HIL summary.json reports non-zero failures")
    for key in ("failure_type", "restore_failure_type", "configuration_check_failure_type",
                "production_wifi_failure_type"):
        if summary.get(key) is not None:
            raise ReleaseRunVerificationError(f"HIL summary.json contains {key}")
    for required_bool in (
        "hil_flash_attempted",
        "production_restored",
        "configuration_preserved",
        "filesystem_captured",
        "filesystem_restored",
        "production_wifi_requested",
        "production_wifi_validated",
    ):
        if summary.get(required_bool) is not True:
            raise ReleaseRunVerificationError(
                f"HIL summary.json requires {required_bool} == true"
            )

    prod_wifi = summary.get("production_wifi")
    if not isinstance(prod_wifi, dict):
        raise ReleaseRunVerificationError("HIL summary.json lacks production_wifi object")
    if (
        prod_wifi.get("validated") is not True
        or prod_wifi.get("stable_reboot_counter") is not True
    ):
        raise ReleaseRunVerificationError(
            "HIL production_wifi validation or stable_reboot_counter failed"
        )
    soak_s = prod_wifi.get("soak_seconds")
    req_soak_s = prod_wifi.get("required_soak_seconds")
    if (
        not _is_finite_number(soak_s)
        or not _is_finite_number(req_soak_s)
        or float(req_soak_s) < 120.0
        or float(soak_s) < float(req_soak_s)
    ):
        raise ReleaseRunVerificationError(
            "HIL production_wifi soak duration failed required minimum"
        )
    for zero_write in ("mesh_writes", "admin_writes", "chat_writes"):
        val = prod_wifi.get(zero_write)
        if not _is_strict_int(val) or int(val) != 0:
            raise ReleaseRunVerificationError(
                f"HIL production_wifi {zero_write} must be 0, got {val!r}"
            )

    transport = summary.get("production_wifi_transport")
    if transport is not None:
        if (
            not isinstance(transport, dict)
            or transport.get("kind") != "zoo-ssh"
            or transport.get("started") is not True
            or transport.get("healthy") is not True
            or transport.get("closed") is not True
            or transport.get("validated") is not True
        ):
            raise ReleaseRunVerificationError(
                "HIL production_wifi_transport failed zoo-ssh validation invariants"
            )

    zoo_hil = summary.get("zoo_hil")
    if (
        not isinstance(zoo_hil, dict)
        or zoo_hil.get("required") is not True
        or zoo_hil.get("acquired") is not True
        or zoo_hil.get("validated") is not True
        or zoo_hil.get("ownership_preserved") is not True
        or zoo_hil.get("release_acknowledged") is not True
    ):
        raise ReleaseRunVerificationError(
            "HIL zoo_hil coordination evidence is missing or incomplete"
        )

    suite_cases: dict[str, list[dict[str, object]]] = {}
    for suite in ("smoke-before", "message-flow", "visual", "smoke-after"):
        report = _read_json_object(
            hil_dir / "usb" / suite / "report.json",
            f"HIL {suite} report.json",
        )
        cases = report.get("cases")
        rep_summary = report.get("summary")
        if not isinstance(cases, list) or not isinstance(rep_summary, dict):
            raise ReleaseRunVerificationError(f"HIL {suite} report.json is malformed")
        if (
            not _is_strict_int(rep_summary.get("tests"))
            or int(rep_summary["tests"]) != len(cases)
            or not _is_strict_int(rep_summary.get("failures"))
            or int(rep_summary["failures"]) != 0
        ):
            raise ReleaseRunVerificationError(
                f"HIL {suite} report.json summary counts failed"
            )
        names: list[str] = []
        typed_cases: list[dict[str, object]] = []
        for case in cases:
            if not isinstance(case, dict):
                raise ReleaseRunVerificationError(f"HIL {suite} contains a non-object case")
            c_name = case.get("name")
            if not isinstance(c_name, str) or not c_name:
                raise ReleaseRunVerificationError(f"HIL {suite} contains an unnamed case")
            if case.get("status") != "passed":
                raise ReleaseRunVerificationError(
                    f"HIL {suite} case {c_name!r} did not pass"
                )
            names.append(c_name)
            typed_cases.append(case)
        if len(set(names)) != len(names):
            raise ReleaseRunVerificationError(
                f"HIL {suite} report.json contains duplicate cases"
            )
        suite_cases[suite] = typed_cases

    for smoke_suite in ("smoke-before", "smoke-after"):
        present = {str(item["name"]) for item in suite_cases[smoke_suite]}
        missing = set(EXPECTED_SMOKE_CASES) - present
        if missing:
            raise ReleaseRunVerificationError(
                f"HIL {smoke_suite} is missing required cases: {sorted(missing)!r}"
            )
    present_msg = {str(item["name"]) for item in suite_cases["message-flow"]}
    missing_msg = set(EXPECTED_MESSAGE_FLOW_CASES) - present_msg
    if missing_msg:
        raise ReleaseRunVerificationError(
            f"HIL message-flow is missing required cases: {sorted(missing_msg)!r}"
        )

    demo_cases = [
        item
        for item in suite_cases["visual"]
        if item.get("name") == "visual/demo-matrix"
    ]
    if len(demo_cases) != 1:
        raise ReleaseRunVerificationError("HIL visual report lacks visual/demo-matrix case")
    demo_data = demo_cases[0].get("data")
    post_reboot = demo_data.get("post_reboot") if isinstance(demo_data, dict) else None
    if (
        not isinstance(demo_data, dict)
        or not _is_strict_int(demo_data.get("frames"))
        or int(demo_data["frames"]) != expected_demo_frames
        or not _is_strict_int(demo_data.get("unique"))
        or int(demo_data["unique"]) != expected_demo_frames
        or not isinstance(post_reboot, dict)
        or post_reboot.get("radio_tx") != "0"
        or post_reboot.get("backend") != "onboard"
        or post_reboot.get("mode") != "chats"
    ):
        raise ReleaseRunVerificationError(
            "HIL visual/demo-matrix frame count or post_reboot state failed"
        )
    return summary


def verify_downloaded_binaries(
    *,
    firmware_dir: Path,
    hil_summary_path: Path,
) -> dict[str, object]:
    _ensure_no_symlinks(firmware_dir, "firmware artifact")
    summary = _read_json_object(hil_summary_path, "HIL summary.json")

    factories: list[Path] = []
    apps: list[Path] = []
    for candidate in sorted(firmware_dir.rglob("*")):
        if not candidate.is_file():
            continue
        if candidate.name.endswith(".factory.bin"):
            factories.append(candidate)
        elif candidate.name.startswith("firmware-") and candidate.name.endswith(".bin"):
            apps.append(candidate)

    if len(factories) != 1:
        raise ReleaseRunVerificationError(
            f"expected exactly 1 *.factory.bin in {firmware_dir}, found {len(factories)}"
        )
    if len(apps) != 1:
        raise ReleaseRunVerificationError(
            f"expected exactly 1 firmware-*.bin app image in {firmware_dir}, found {len(apps)}"
        )

    factory_path = factories[0]
    app_path = apps[0]
    factory_bytes = factory_path.read_bytes()
    app_bytes = app_path.read_bytes()
    if not app_bytes:
        raise ReleaseRunVerificationError(f"application image is empty: {app_path}")
    if len(factory_bytes) < APP_PARTITION_OFFSET + len(app_bytes):
        raise ReleaseRunVerificationError(
            f"factory image ({len(factory_bytes)} bytes) is too small to contain app ({len(app_bytes)} bytes)"
        )
    if factory_bytes[0] != ESP_IMAGE_MAGIC:
        raise ReleaseRunVerificationError(
            f"factory image lacks 0xE9 ESP boot header at 0x0: {factory_path}"
        )
    if factory_bytes[APP_PARTITION_OFFSET : APP_PARTITION_OFFSET + len(app_bytes)] != app_bytes:
        raise ReleaseRunVerificationError(
            "factory/app byte mismatch at application offset 0x10000"
        )

    app_sha256 = hashlib.sha256(app_bytes).hexdigest()
    factory_sha256 = hashlib.sha256(factory_bytes).hexdigest()

    expected_app_sha = summary.get("release_image_sha256")
    if not isinstance(expected_app_sha, str) or not SHA256_RE.fullmatch(expected_app_sha):
        raise ReleaseRunVerificationError(
            f"HIL summary.json lacks valid release_image_sha256: {expected_app_sha!r}"
        )
    if app_sha256 != expected_app_sha:
        raise ReleaseRunVerificationError(
            f"app SHA-256 {app_sha256} differs from HIL release_image_sha256 {expected_app_sha}"
        )

    expected_factory_sha = summary.get("release_factory_sha256")
    if not isinstance(expected_factory_sha, str) or not SHA256_RE.fullmatch(expected_factory_sha):
        raise ReleaseRunVerificationError(
            f"HIL summary.json lacks valid release_factory_sha256: {expected_factory_sha!r}"
        )
    if factory_sha256 != expected_factory_sha:
        raise ReleaseRunVerificationError(
            f"factory SHA-256 {factory_sha256} differs from HIL release_factory_sha256 {expected_factory_sha}"
        )

    return {
        "factory": str(factory_path),
        "app": str(app_path),
        "factory_sha256": factory_sha256,
        "app_sha256": app_sha256,
    }


def verify_all_release_evidence(
    *,
    host_dir: Path,
    firmware_verification_dir: Path,
    firmware_dir: Path,
    hil_dir: Path,
    expected_demo_frames: int,
) -> dict[str, object]:
    _ensure_no_symlinks(host_dir, "host-verification")
    _ensure_no_symlinks(firmware_verification_dir, "firmware-verification")
    verify_stage_report(host_dir / "report.json", EXPECTED_HOST_STAGES, "host-verification")
    verify_stage_report(
        firmware_verification_dir / "report.json",
        EXPECTED_FIRMWARE_STAGES,
        "firmware-verification",
    )
    verify_hil_evidence_tree(hil_dir=hil_dir, expected_demo_frames=expected_demo_frames)
    binaries = verify_downloaded_binaries(
        firmware_dir=firmware_dir,
        hil_summary_path=hil_dir / "usb/summary.json",
    )
    return {
        "host_stages": list(EXPECTED_HOST_STAGES),
        "firmware_stages": list(EXPECTED_FIRMWARE_STAGES),
        "hil_stages": list(EXPECTED_HIL_STAGES),
        "expected_demo_frames": expected_demo_frames,
        **binaries,
    }


def stage_catalog_bundle(
    *,
    tag: str,
    version: str,
    commit: str,
    run_id: int,
    merged_bin_path: Path,
    cover_path: Path,
    listing_path: Path,
    output_dir: Path,
) -> dict[str, object]:
    normalized_commit = commit.strip().lower()
    if not COMMIT_SHA_RE.fullmatch(normalized_commit):
        raise ReleaseRunVerificationError(f"invalid commit SHA: {commit!r}")
    if run_id <= 0:
        raise ReleaseRunVerificationError(f"invalid run_id: {run_id!r}")
    for src, label in (
        (merged_bin_path, "merged binary"),
        (cover_path, "cover PNG"),
        (listing_path, "listing copy"),
    ):
        if not src.is_file() or src.is_symlink():
            raise ReleaseRunVerificationError(f"{label} is missing or a symlink: {src}")
    if output_dir.exists() or output_dir.is_symlink():
        raise ReleaseRunVerificationError(
            f"refusing to overwrite existing catalog bundle dir: {output_dir}"
        )

    merged_bytes = merged_bin_path.read_bytes()
    if (
        len(merged_bytes) < FONT_PARTITION_OFFSET + 4
        or merged_bytes[0] != ESP_IMAGE_MAGIC
        or merged_bytes[FONT_PARTITION_OFFSET : FONT_PARTITION_OFFSET + 4] not in FONT_MAGICS
    ):
        raise ReleaseRunVerificationError(
            "merged binary lacks 0xE9 boot header or AUF1/AUF2 font partition at 0x340000"
        )
    cover_bytes = cover_path.read_bytes()
    if not cover_bytes.startswith(COVER_PNG_HEADER_1000):
        raise ReleaseRunVerificationError("cover PNG must be a 1000x1000 PNG image")
    listing_text = listing_path.read_text(encoding="utf-8")
    if "\r" in listing_text or listing_text.count("\n---\n") != 1:
        raise ReleaseRunVerificationError("listing copy lacks exact LF --- separator")
    preface, body = listing_text.split("\n---\n")
    first = preface.splitlines()[0] if preface else ""
    if not first.startswith("Title: ") or not first[7:].strip() or not body.rstrip("\n"):
        raise ReleaseRunVerificationError("listing copy title or body is empty")
    listing_title = first[7:]
    listing_body = body.rstrip("\n")

    merged_sha = hashlib.sha256(merged_bytes).hexdigest()
    cover_sha = hashlib.sha256(cover_bytes).hexdigest()
    listing_sha = hashlib.sha256(
        f"{listing_title}\n---\n{listing_body}".encode("utf-8")
    ).hexdigest()

    output_dir.mkdir(parents=True, exist_ok=False)
    (output_dir / "m5burner-cover.png").write_bytes(cover_bytes)
    (output_dir / "m5burner-card.txt").write_text(listing_text, encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "tag": tag,
        "version": version,
        "commit": normalized_commit,
        "source_run_id": run_id,
        "merged_size": len(merged_bytes),
        "merged_sha256": merged_sha,
        "cover_size": len(cover_bytes),
        "cover_sha256": cover_sha,
        "listing_sha256": listing_sha,
    }
    (output_dir / "catalog-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def verify_catalog_bundle(
    *,
    bundle_dir: Path,
    tag: str,
    version: str,
    commit: str,
    run_id: int,
    merged_bin_path: Path,
    expected_listing_path: Path,
) -> dict[str, object]:
    _ensure_no_symlinks(bundle_dir, "catalog bundle")
    normalized_commit = commit.strip().lower()
    manifest = _read_json_object(bundle_dir / "catalog-manifest.json", "catalog-manifest.json")
    if (
        manifest.get("schema_version") != 1
        or manifest.get("tag") != tag
        or manifest.get("version") != version
        or manifest.get("commit") != normalized_commit
        or manifest.get("source_run_id") != run_id
    ):
        raise ReleaseRunVerificationError(
            "catalog-manifest.json metadata does not match target tag, commit, or source_run_id"
        )

    cover_file = bundle_dir / "m5burner-cover.png"
    listing_file = bundle_dir / "m5burner-card.txt"
    if not cover_file.is_file() or not listing_file.is_file():
        raise ReleaseRunVerificationError("catalog bundle is missing cover or listing file")
    if not merged_bin_path.is_file() or merged_bin_path.is_symlink():
        raise ReleaseRunVerificationError(f"merged binary is missing: {merged_bin_path}")
    if not expected_listing_path.is_file() or expected_listing_path.is_symlink():
        raise ReleaseRunVerificationError(f"expected listing is missing: {expected_listing_path}")

    if listing_file.read_bytes() != expected_listing_path.read_bytes():
        raise ReleaseRunVerificationError(
            "catalog bundle m5burner-card.txt differs from exact tagged listing"
        )
    listing_text = listing_file.read_text(encoding="utf-8")
    if "\r" in listing_text or listing_text.count("\n---\n") != 1:
        raise ReleaseRunVerificationError("catalog bundle listing lacks exact LF --- separator")
    preface, body = listing_text.split("\n---\n")
    first = preface.splitlines()[0] if preface else ""
    if not first.startswith("Title: ") or not first[7:].strip() or not body.rstrip("\n"):
        raise ReleaseRunVerificationError("catalog bundle listing title or body is empty")
    expected_listing_sha = hashlib.sha256(
        f"{first[7:]}\n---\n{body.rstrip(chr(10))}".encode("utf-8")
    ).hexdigest()
    if manifest.get("listing_sha256") != expected_listing_sha:
        raise ReleaseRunVerificationError(
            "catalog bundle listing_sha256 differs from catalog-manifest.json"
        )

    merged_bytes = merged_bin_path.read_bytes()
    if (
        len(merged_bytes) < FONT_PARTITION_OFFSET + 4
        or merged_bytes[0] != ESP_IMAGE_MAGIC
        or merged_bytes[FONT_PARTITION_OFFSET : FONT_PARTITION_OFFSET + 4] not in FONT_MAGICS
    ):
        raise ReleaseRunVerificationError(
            "merged binary lacks 0xE9 boot header or AUF1/AUF2 font partition at 0x340000"
        )
    merged_sha = hashlib.sha256(merged_bytes).hexdigest()
    if (
        manifest.get("merged_size") != len(merged_bytes)
        or manifest.get("merged_sha256") != merged_sha
    ):
        raise ReleaseRunVerificationError(
            "catalog bundle merged_sha256 or size differs from rebuilt merged binary"
        )

    cover_bytes = cover_file.read_bytes()
    if not cover_bytes.startswith(COVER_PNG_HEADER_1000):
        raise ReleaseRunVerificationError("catalog bundle cover is not a 1000x1000 PNG image")
    cover_sha = hashlib.sha256(cover_bytes).hexdigest()
    if (
        manifest.get("cover_size") != len(cover_bytes)
        or manifest.get("cover_sha256") != cover_sha
    ):
        raise ReleaseRunVerificationError(
            "catalog bundle m5burner-cover.png bytes differ from catalog-manifest.json"
        )
    return manifest


def materialize_webburner_evidence(
    *,
    raw_json: str | None,
    output_path: Path,
) -> dict[str, object]:
    if raw_json is None or not raw_json.strip():
        raise ReleaseRunVerificationError(
            "WebBurner evidence JSON input is empty"
        )
    encoded = raw_json.encode("utf-8")
    if len(encoded) > MAX_EVIDENCE_JSON_BYTES:
        raise ReleaseRunVerificationError(
            f"WebBurner evidence JSON exceeds {MAX_EVIDENCE_JSON_BYTES} bytes"
        )
    try:
        receipt = json.loads(raw_json)
    except json.JSONDecodeError as error:
        raise ReleaseRunVerificationError(
            "WebBurner evidence input is not valid JSON"
        ) from error
    if not isinstance(receipt, dict):
        raise ReleaseRunVerificationError(
            "WebBurner evidence input must be a JSON object"
        )
    if (
        receipt.get("schema_version") != 1
        or receipt.get("catalog") != "webburner"
        or receipt.get("verification_source") != WEBBURNER_VERIFICATION_SOURCE
    ):
        raise ReleaseRunVerificationError(
            "WebBurner evidence input is not a valid record-webburner receipt"
        )

    if output_path.exists() or output_path.is_symlink():
        raise ReleaseRunVerificationError(
            f"refusing to overwrite existing WebBurner evidence path: {output_path}"
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
    )
    fd = os.open(output_path, flags, 0o600)
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except Exception:
        os.close(fd)
        output_path.unlink(missing_ok=True)
        raise
    try:
        with handle:
            json.dump(receipt, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        output_path.unlink(missing_ok=True)
        raise
    return receipt


def _append_github_outputs(path: Path | None, values: dict[str, object], keys: tuple[str, ...]) -> None:
    if path is None:
        return
    with path.open("a", encoding="utf-8") as out:
        for key in keys:
            if key not in values:
                continue
            val = str(values[key])
            if "\n" in val or "\r" in val:
                raise ReleaseRunVerificationError(
                    f"refusing multiline GITHUB_OUTPUT value for {key}"
                )
            out.write(f"{key}={val}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    res = sub.add_parser(
        "resolve-artifacts",
        help="validate a failed build.yml run and select unambiguous non-expired artifact IDs",
    )
    res.add_argument("--run-json", required=True, type=Path)
    res.add_argument("--jobs-json", required=True, type=Path)
    res.add_argument("--artifacts-json", required=True, type=Path)
    res.add_argument("--run-id", required=True, type=int)
    res.add_argument("--tag", required=True)
    res.add_argument("--commit", required=True)
    res.add_argument("--require-catalog-bundle", action="store_true")
    res.add_argument("--github-output", type=Path)

    bins = sub.add_parser(
        "verify-downloaded-binaries",
        help="verify factory/app placement plus HIL release_image_sha256 and release_factory_sha256",
    )
    bins.add_argument("--firmware-dir", required=True, type=Path)
    bins.add_argument("--hil-summary", required=True, type=Path)
    bins.add_argument("--github-output", type=Path)

    ev = sub.add_parser(
        "verify-evidence",
        help="verify 4+4+1 CI stage reports, HIL summary/suites, and factory/app SHA-256 bindings",
    )
    ev.add_argument("--host-dir", required=True, type=Path)
    ev.add_argument("--firmware-verification-dir", required=True, type=Path)
    ev.add_argument("--firmware-dir", required=True, type=Path)
    ev.add_argument("--hil-dir", required=True, type=Path)
    ev.add_argument("--expected-demo-frames", required=True, type=int)

    st_cat = sub.add_parser(
        "stage-catalog-bundle",
        help="stage exact CI cover, listing copy, and SHA-256 manifest before external writes",
    )
    st_cat.add_argument("--tag", required=True)
    st_cat.add_argument("--version", required=True)
    st_cat.add_argument("--commit", required=True)
    st_cat.add_argument("--run-id", required=True, type=int)
    st_cat.add_argument("--merged-bin", required=True, type=Path)
    st_cat.add_argument("--cover", required=True, type=Path)
    st_cat.add_argument("--listing", required=True, type=Path)
    st_cat.add_argument("--output-dir", required=True, type=Path)
    st_cat.add_argument("--github-output", type=Path)

    v_cat = sub.add_parser(
        "verify-catalog-bundle",
        help="verify downloaded CI catalog bundle against rebuilt merged binary and tagged listing",
    )
    v_cat.add_argument("--bundle-dir", required=True, type=Path)
    v_cat.add_argument("--tag", required=True)
    v_cat.add_argument("--version", required=True)
    v_cat.add_argument("--commit", required=True)
    v_cat.add_argument("--run-id", required=True, type=int)
    v_cat.add_argument("--merged-bin", required=True, type=Path)
    v_cat.add_argument("--expected-listing", required=True, type=Path)

    mat = sub.add_parser(
        "materialize-webburner-evidence",
        help="validate and write a WebBurner receipt from an environment variable to a 0600 file",
    )
    mat.add_argument("--env-var", default="WEBBURNER_EVIDENCE_JSON")
    mat.add_argument("--output", required=True, type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "resolve-artifacts":
            result = resolve_run_artifacts(
                run_payload=json.loads(args.run_json.read_text(encoding="utf-8")),
                jobs_payload=json.loads(args.jobs_json.read_text(encoding="utf-8")),
                artifacts_payload=json.loads(args.artifacts_json.read_text(encoding="utf-8")),
                run_id=args.run_id,
                tag=args.tag,
                commit=args.commit,
                require_catalog_bundle=args.require_catalog_bundle,
            )
            _append_github_outputs(
                args.github_output,
                result,
                (
                    "host_artifact_id",
                    "host_artifact_digest",
                    "firmware_verification_artifact_id",
                    "firmware_verification_artifact_digest",
                    "firmware_artifact_id",
                    "firmware_artifact_digest",
                    "hil_artifact_id",
                    "hil_artifact_digest",
                    "catalog_artifact_id",
                    "catalog_artifact_digest",
                ),
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "verify-downloaded-binaries":
            result = verify_downloaded_binaries(
                firmware_dir=args.firmware_dir,
                hil_summary_path=args.hil_summary,
            )
            _append_github_outputs(
                args.github_output,
                result,
                ("factory", "app", "factory_sha256", "app_sha256"),
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "verify-evidence":
            result = verify_all_release_evidence(
                host_dir=args.host_dir,
                firmware_verification_dir=args.firmware_verification_dir,
                firmware_dir=args.firmware_dir,
                hil_dir=args.hil_dir,
                expected_demo_frames=args.expected_demo_frames,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "stage-catalog-bundle":
            result = stage_catalog_bundle(
                tag=args.tag,
                version=args.version,
                commit=args.commit,
                run_id=args.run_id,
                merged_bin_path=args.merged_bin,
                cover_path=args.cover,
                listing_path=args.listing,
                output_dir=args.output_dir,
            )
            _append_github_outputs(
                args.github_output,
                result,
                ("merged_sha256", "cover_sha256", "listing_sha256"),
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "verify-catalog-bundle":
            result = verify_catalog_bundle(
                bundle_dir=args.bundle_dir,
                tag=args.tag,
                version=args.version,
                commit=args.commit,
                run_id=args.run_id,
                merged_bin_path=args.merged_bin,
                expected_listing_path=args.expected_listing,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "materialize-webburner-evidence":
            receipt = materialize_webburner_evidence(
                raw_json=os.environ.get(args.env_var),
                output_path=args.output,
            )
            print(
                json.dumps(
                    {
                        "output": str(args.output),
                        "version": receipt.get("version"),
                        "fid": receipt.get("fid"),
                        "sha256": receipt.get("sha256"),
                        "verified_at_utc": receipt.get("verified_at_utc"),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
    except (OSError, json.JSONDecodeError, ReleaseRunVerificationError) as error:
        sys.exit(str(error))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
