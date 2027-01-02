#!/usr/bin/env python3
"""Read-only public catalog snapshots, equal-window comparisons, 7+d cohorts, and CSP-safe Discussion wiring."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request


SNAPSHOT_SCHEMA_VERSION = 1
COHORT_SCHEMA_VERSION = 2
DEFAULT_REPO = "anton-vinogradov/meshtastic-adv"
DEFAULT_LAUNCHERHUB_FID = "1897200000000001593"
DEFAULT_LAUNCHERHUB_CATEGORY = "cardputer-adv"
DEFAULT_LEGACY_M5BURNER_FID = "78f98d6ec06fe700fa9edced6434a3f0"
DEFAULT_OWNER_LOGIN = "anton-vinogradov"
ONE_DAY_SECONDS = 86400
SEVEN_DAYS_SECONDS = 7 * ONE_DAY_SECONDS
SIXTY_DAYS_SECONDS = 60 * ONE_DAY_SECONDS
NINETY_DAYS_SECONDS = 90 * ONE_DAY_SECONDS
TARGET_FIRST_CHATS = 10
TARGET_REPEAT_7D_CHATS = 5

GITHUB_API_BASE = "https://api.github.com"
LAUNCHERHUB_LIST_URL = "https://api.launcherhub.net/giveMeTheList"
LEGACY_M5BURNER_API_URL = "https://m5burner-api.m5stack.com/api/firmware"

STABLE_TAG_RE = re.compile(r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
UTC_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
UTC_MIDNIGHT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T00:00:00Z$")
PUBLISHED_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
PUBLISHED_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|z|[+-]\d{2}:\d{2})$"
)
DISCUSSION_URL_RE = re.compile(
    r"^https://github\.com/anton-vinogradov/meshtastic-adv/discussions/([1-9][0-9]*)$"
)
EXISTING_CHECKIN_RE = re.compile(
    r'\n\s*<p class="requirements" id="install-feedback-checkin">.*?</p>',
    re.DOTALL,
)

SNAPSHOT_ROOT_KEYS = frozenset(
    {
        "schema_version",
        "contains_owner_private_traffic",
        "recorded_at_utc",
        "repo",
        "sources",
    }
)
GITHUB_REPO_SOURCE_KEYS = frozenset({"stars", "forks", "watchers", "open_issues", "homepage"})
GITHUB_RELEASES_SOURCE_KEYS = frozenset(
    {
        "non_draft_release_count",
        "latest_stable_tag",
        "latest_stable_merged_plus_factory",
        "merged_downloads",
        "factory_downloads",
        "merged_plus_factory_downloads",
        "unifont_downloads",
    }
)
LAUNCHERHUB_SOURCE_KEYS = frozenset(
    {"fid", "category", "downloads", "stars", "versions_count", "displayed_version"}
)
LEGACY_M5BURNER_SOURCE_KEYS = frozenset(
    {"status", "fid", "downloads", "versions_count", "latest_version"}
)
ALLOWED_LEGACY_STATUSES = ("available", "absent_or_retired", "retired_or_unreachable")

ALLOWED_HARDWARE_SETUPS = ("standalone_mesh_kit", "ble_companion")
ALLOWED_INSTALL_PATHS = (
    "web_installer",
    "m5launcher_sd",
    "m5launcher_ota",
    "esptool",
    "m5burner",
)
QUALIFYING_CHAT_KINDS = (
    "read_message",
    "sent_dm_ack",
    "sent_channel_message",
)
ALLOWED_FIRST_CHAT_KINDS = (*QUALIFYING_CHAT_KINDS, "install_only_no_chat")
ALLOWED_FOLLOWUP_OUTCOMES = ("none", "confirmed_repeat_chat", "dropped")

CHECKIN_ENTRY_KEYS = frozenset(
    {
        "account_login",
        "hardware_setup",
        "install_path",
        "adv_version",
        "checkin_at_utc",
        "first_chat_kind",
        "first_chat_at_utc",
        "followup_outcome",
        "repeat_chat_kind",
        "followup_at_utc",
        "participant_reminder_opt_in",
        "owner_reminder_approved",
        "reminder_sent_at_utc",
    }
)

SERIAL_PATH_RE = re.compile(
    r"(?:/dev/(?:cu|tty)[A-Za-z0-9_.-]+|\bCOM[0-9]+\b)",
    re.IGNORECASE,
)
MAC_ADDR_RE = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
NODE_ID_RE = re.compile(r"![0-9a-fA-F]{8}\b")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
SECRET_RE = re.compile(r"(?:meshtastic\.org/e/#|\bprivate_?key\b)", re.IGNORECASE)


class GrowthSnapshotError(RuntimeError):
    """Raised when public snapshot, equal-window, cohort, or CSP link validation fails."""


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_non_negative_int(mapping: dict[str, object], key: str, label: str) -> int:
    if key not in mapping:
        raise GrowthSnapshotError(f"{label} is missing required integer counter {key!r}")
    value = mapping[key]
    if not _is_strict_int(value) or int(value) < 0:
        raise GrowthSnapshotError(f"{label}.{key} must be a non-negative integer, got {value!r}")
    return int(value)


def _require_exact_keys(
    mapping: dict[str, object],
    expected: frozenset[str],
    label: str,
) -> None:
    actual = set(mapping.keys())
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing or extra:
        raise GrowthSnapshotError(
            f"{label} key mismatch (missing={missing!r}, extra={extra!r})"
        )


def parse_utc(raw_value: object, label: str = "timestamp") -> datetime:
    if not isinstance(raw_value, str) or not UTC_TIMESTAMP_RE.fullmatch(raw_value):
        raise GrowthSnapshotError(
            f"{label} must be YYYY-MM-DDTHH:MM:SSZ, got {raw_value!r}"
        )
    try:
        return datetime.strptime(raw_value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError as error:
        raise GrowthSnapshotError(f"invalid {label}: {raw_value!r}") from error


def parse_utc_midnight(raw_value: object, label: str) -> datetime:
    if not isinstance(raw_value, str) or not UTC_MIDNIGHT_RE.fullmatch(raw_value):
        raise GrowthSnapshotError(
            f"{label} must be an exact UTC day boundary YYYY-MM-DDT00:00:00Z, got {raw_value!r}"
        )
    return parse_utc(raw_value, label)


def format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_published_timestamp(raw_value: object) -> float | None:
    if not isinstance(raw_value, str):
        return None
    text = raw_value.strip()
    if not text:
        return None
    try:
        date_match = PUBLISHED_DATE_RE.fullmatch(text)
        if date_match:
            year, month, day = map(int, date_match.groups())
            return datetime(year, month, day, tzinfo=timezone.utc).timestamp()
        if not PUBLISHED_DATETIME_RE.fullmatch(text):
            return None
        normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError:
        return None


def _launcherhub_displayed_version(versions: list[dict[str, object]]) -> str:
    if not versions:
        raise GrowthSnapshotError("LauncherHub entry contains an empty versions list")
    for item in versions:
        if not isinstance(item, dict) or not str(item.get("version") or "").strip():
            raise GrowthSnapshotError("LauncherHub version entry is missing a valid version string")

    def sort_key(item: dict[str, object]) -> tuple[int, float]:
        ts = _parse_published_timestamp(item.get("published_at"))
        return (1, 0.0) if ts is None else (0, -ts)

    # Timsort is stable: equal timestamps preserve original list order, matching verify_catalog_release.py.
    displayed = sorted(versions, key=sort_key)
    return str(displayed[0].get("version") or "").strip().lstrip("v")


def _scan_for_private_data(node: object, path: str = "root") -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            _scan_for_private_data(value, f"{path}.{key}")
        return
    if isinstance(node, list):
        for idx, item in enumerate(node):
            _scan_for_private_data(item, f"{path}[{idx}]")
        return
    if isinstance(node, str):
        for pattern, label in (
            (SERIAL_PATH_RE, "serial device path"),
            (MAC_ADDR_RE, "MAC address"),
            (NODE_ID_RE, "mesh node ID"),
            (IPV4_RE, "IPv4 address"),
            (SECRET_RE, "channel URL or private key marker"),
        ):
            if pattern.search(node):
                raise GrowthSnapshotError(
                    f"{label} must not appear in growth/cohort artifact at {path}"
                )


def _default_http_get_json(url: str, timeout: int = 30) -> object:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "User-Agent": "meshtastic-adv-growth-snapshot/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def _default_http_get_html(url: str, timeout: int = 20) -> tuple[int, str, str]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "text/html",
            "User-Agent": "meshtastic-adv-growth-snapshot/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        status = getattr(resp, "status", 200)
        body = resp.read(256 * 1024).decode("utf-8", errors="replace")
    return int(status), str(final_url), body


def _semver_key(raw_version: str) -> tuple[int, int, int] | None:
    cleaned = raw_version.strip()
    match = STABLE_TAG_RE.fullmatch(cleaned)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def collect_public_snapshot(
    *,
    repo: str = DEFAULT_REPO,
    launcherhub_fid: str = DEFAULT_LAUNCHERHUB_FID,
    legacy_m5burner_fid: str = DEFAULT_LEGACY_M5BURNER_FID,
    http_get_json=None,
    now_utc: datetime | None = None,
) -> dict[str, object]:
    fetch = http_get_json or _default_http_get_json
    recorded_at = format_utc(now_utc if now_utc is not None else datetime.now(timezone.utc))

    repo_data = fetch(f"{GITHUB_API_BASE}/repos/{repo}")
    if not isinstance(repo_data, dict):
        raise GrowthSnapshotError("GitHub repository API response is not a JSON object")
    stars = _require_non_negative_int(repo_data, "stargazers_count", "github_repo")
    forks = _require_non_negative_int(repo_data, "forks_count", "github_repo")
    watchers = _require_non_negative_int(repo_data, "subscribers_count", "github_repo")
    open_issues = _require_non_negative_int(repo_data, "open_issues_count", "github_repo")

    releases_list_raw: list[object] = []
    for page in range(1, 21):
        batch = fetch(f"{GITHUB_API_BASE}/repos/{repo}/releases?per_page=100&page={page}")
        if not isinstance(batch, list):
            raise GrowthSnapshotError("GitHub releases API response is not a JSON list")
        releases_list_raw.extend(batch)
        if len(batch) < 100:
            break

    total_merged = 0
    total_factory = 0
    total_unifont = 0
    latest_stable_key: tuple[int, int, int] | None = None
    latest_stable_tag = ""
    latest_stable_merged_plus_factory = 0
    non_draft_count = 0

    for rel_idx, rel in enumerate(releases_list_raw):
        if not isinstance(rel, dict):
            raise GrowthSnapshotError(f"github_releases[{rel_idx}] is not a JSON object")
        if rel.get("draft") is True:
            continue
        non_draft_count += 1
        tag = str(rel.get("tag_name") or "")
        is_prerelease = bool(rel.get("prerelease"))
        assets = rel.get("assets")
        if not isinstance(assets, list):
            raise GrowthSnapshotError(f"github_releases[{rel_idx}] ({tag}) is missing assets list")
        rel_merged = 0
        rel_factory = 0
        for asset_idx, asset in enumerate(assets):
            if not isinstance(asset, dict):
                raise GrowthSnapshotError(
                    f"github_releases[{rel_idx}].assets[{asset_idx}] is not a JSON object"
                )
            name = str(asset.get("name") or "")
            dl = _require_non_negative_int(
                asset,
                "download_count",
                f"github_releases[{tag}].assets[{name}]",
            )
            if name.endswith("-merged.bin"):
                total_merged += dl
                rel_merged += dl
            elif name.endswith(".factory.bin"):
                total_factory += dl
                rel_factory += dl
            elif name == "unifont.bin":
                total_unifont += dl
        sem_key = _semver_key(tag) if not is_prerelease else None
        if sem_key is not None and (latest_stable_key is None or sem_key > latest_stable_key):
            latest_stable_key = sem_key
            latest_stable_tag = tag
            latest_stable_merged_plus_factory = rel_merged + rel_factory

    if not latest_stable_tag:
        raise GrowthSnapshotError("GitHub releases feed contained no published stable release")

    lh_raw = fetch(LAUNCHERHUB_LIST_URL)
    lh_items = lh_raw.get("items") if isinstance(lh_raw, dict) else lh_raw
    if not isinstance(lh_items, list):
        raise GrowthSnapshotError("LauncherHub giveMeTheList response is not a JSON list")

    lh_matches = [
        item
        for item in lh_items
        if isinstance(item, dict) and str(item.get("fid") or "") == launcherhub_fid
    ]
    if len(lh_matches) != 1:
        raise GrowthSnapshotError(
            f"expected exactly 1 LauncherHub item for fid={launcherhub_fid}, got {len(lh_matches)}"
        )
    lh_entry = lh_matches[0]
    lh_downloads = _require_non_negative_int(lh_entry, "download", "launcherhub")
    lh_stars = _require_non_negative_int(lh_entry, "star", "launcherhub")
    lh_versions = lh_entry.get("versions")
    if not isinstance(lh_versions, list) or not lh_versions:
        raise GrowthSnapshotError("LauncherHub entry has no versions")

    legacy_section: dict[str, object]
    try:
        legacy_raw = fetch(LEGACY_M5BURNER_API_URL)
        if not isinstance(legacy_raw, list):
            legacy_section = {
                "status": "retired_or_unreachable",
                "fid": legacy_m5burner_fid,
                "downloads": None,
                "versions_count": None,
                "latest_version": None,
            }
        else:
            leg_matches = [
                item
                for item in legacy_raw
                if isinstance(item, dict) and str(item.get("fid") or "") == legacy_m5burner_fid
            ]
            if len(leg_matches) == 1:
                leg = leg_matches[0]
                leg_downloads = _require_non_negative_int(leg, "download", "m5burner_legacy")
                raw_leg_vers = leg.get("versions")
                if not isinstance(raw_leg_vers, list) or not raw_leg_vers:
                    raise GrowthSnapshotError("legacy M5Burner card is missing versions list")
                pub_vers = [
                    str(v.get("version") or "").strip().lstrip("v")
                    for v in raw_leg_vers
                    if isinstance(v, dict) and v.get("published") is not False
                ]
                if not pub_vers or not pub_vers[-1]:
                    raise GrowthSnapshotError("legacy M5Burner card has no published versions")
                sem_candidates = [
                    (key, ver)
                    for ver in pub_vers
                    if (key := _semver_key(ver)) is not None
                ]
                latest_leg_ver = (
                    max(sem_candidates, key=lambda pair: pair[0])[1]
                    if sem_candidates
                    else pub_vers[-1]
                )
                legacy_section = {
                    "status": "available",
                    "fid": legacy_m5burner_fid,
                    "downloads": leg_downloads,
                    "versions_count": len(pub_vers),
                    "latest_version": latest_leg_ver,
                }
            else:
                legacy_section = {
                    "status": "absent_or_retired",
                    "fid": legacy_m5burner_fid,
                    "downloads": None,
                    "versions_count": None,
                    "latest_version": None,
                }
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ):
        legacy_section = {
            "status": "retired_or_unreachable",
            "fid": legacy_m5burner_fid,
            "downloads": None,
            "versions_count": None,
            "latest_version": None,
        }

    homepage_raw = repo_data.get("homepage")
    homepage = str(homepage_raw).strip() if homepage_raw else None

    snapshot = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "contains_owner_private_traffic": False,
        "recorded_at_utc": recorded_at,
        "repo": repo,
        "sources": {
            "github_repo": {
                "stars": stars,
                "forks": forks,
                "watchers": watchers,
                "open_issues": open_issues,
                "homepage": homepage,
            },
            "github_releases": {
                "non_draft_release_count": non_draft_count,
                "latest_stable_tag": latest_stable_tag,
                "latest_stable_merged_plus_factory": latest_stable_merged_plus_factory,
                "merged_downloads": total_merged,
                "factory_downloads": total_factory,
                "merged_plus_factory_downloads": total_merged + total_factory,
                "unifont_downloads": total_unifont,
            },
            "launcherhub": {
                "fid": launcherhub_fid,
                "category": str(lh_entry.get("category") or ""),
                "downloads": lh_downloads,
                "stars": lh_stars,
                "versions_count": len(lh_versions),
                "displayed_version": _launcherhub_displayed_version(lh_versions),
            },
            "m5burner_legacy": legacy_section,
        },
    }
    validate_public_snapshot(snapshot)
    return snapshot


def validate_public_snapshot(snapshot: object, label: str = "snapshot") -> dict[str, object]:
    if not isinstance(snapshot, dict):
        raise GrowthSnapshotError(f"{label} must be a JSON object")
    if snapshot.get("contains_owner_private_traffic") is not False:
        raise GrowthSnapshotError(
            f"{label} contains owner-private traffic data and cannot be used in public reports"
        )
    _require_exact_keys(snapshot, SNAPSHOT_ROOT_KEYS, label)
    if snapshot.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise GrowthSnapshotError(
            f"{label}.schema_version must be {SNAPSHOT_SCHEMA_VERSION}"
        )
    if not isinstance(snapshot.get("repo"), str) or not str(snapshot["repo"]).strip():
        raise GrowthSnapshotError(f"{label}.repo must be a non-empty string")
    _scan_for_private_data(snapshot, label)
    parse_utc(snapshot.get("recorded_at_utc"), f"{label}.recorded_at_utc")

    sources = snapshot.get("sources")
    if not isinstance(sources, dict):
        raise GrowthSnapshotError(f"{label}.sources must be a JSON object")
    _require_exact_keys(
        sources,
        frozenset({"github_repo", "github_releases", "launcherhub", "m5burner_legacy"}),
        f"{label}.sources",
    )

    gh_repo = sources["github_repo"]
    if not isinstance(gh_repo, dict):
        raise GrowthSnapshotError(f"{label}.sources.github_repo must be an object")
    _require_exact_keys(gh_repo, GITHUB_REPO_SOURCE_KEYS, f"{label}.sources.github_repo")
    for int_key in ("stars", "forks", "watchers", "open_issues"):
        _require_non_negative_int(gh_repo, int_key, f"{label}.sources.github_repo")

    gh_rel = sources["github_releases"]
    if not isinstance(gh_rel, dict):
        raise GrowthSnapshotError(f"{label}.sources.github_releases must be an object")
    _require_exact_keys(gh_rel, GITHUB_RELEASES_SOURCE_KEYS, f"{label}.sources.github_releases")
    for int_key in (
        "non_draft_release_count",
        "latest_stable_merged_plus_factory",
        "merged_downloads",
        "factory_downloads",
        "merged_plus_factory_downloads",
        "unifont_downloads",
    ):
        _require_non_negative_int(gh_rel, int_key, f"{label}.sources.github_releases")
    if gh_rel["merged_plus_factory_downloads"] != gh_rel["merged_downloads"] + gh_rel["factory_downloads"]:
        raise GrowthSnapshotError(
            f"{label}.sources.github_releases.merged_plus_factory_downloads does not equal merged + factory"
        )

    lh = sources["launcherhub"]
    if not isinstance(lh, dict):
        raise GrowthSnapshotError(f"{label}.sources.launcherhub must be an object")
    _require_exact_keys(lh, LAUNCHERHUB_SOURCE_KEYS, f"{label}.sources.launcherhub")
    _require_non_negative_int(lh, "downloads", f"{label}.sources.launcherhub")
    _require_non_negative_int(lh, "stars", f"{label}.sources.launcherhub")
    _require_non_negative_int(lh, "versions_count", f"{label}.sources.launcherhub")
    if not isinstance(lh.get("fid"), str) or not lh["fid"]:
        raise GrowthSnapshotError(f"{label}.sources.launcherhub.fid must be non-empty")

    leg = sources["m5burner_legacy"]
    if not isinstance(leg, dict):
        raise GrowthSnapshotError(f"{label}.sources.m5burner_legacy must be an object")
    _require_exact_keys(leg, LEGACY_M5BURNER_SOURCE_KEYS, f"{label}.sources.m5burner_legacy")
    if leg.get("status") not in ALLOWED_LEGACY_STATUSES:
        raise GrowthSnapshotError(
            f"{label}.sources.m5burner_legacy.status must be one of {ALLOWED_LEGACY_STATUSES!r}"
        )
    if leg["status"] == "available":
        _require_non_negative_int(leg, "downloads", f"{label}.sources.m5burner_legacy")
        _require_non_negative_int(leg, "versions_count", f"{label}.sources.m5burner_legacy")
    elif (
        leg.get("downloads") is not None
        or leg.get("versions_count") is not None
        or leg.get("latest_version") is not None
    ):
        raise GrowthSnapshotError(
            f"{label}.sources.m5burner_legacy counters must be null when status={leg['status']!r}"
        )
    return snapshot


def _counter_delta(start_val: object, end_val: object, field_label: str) -> int:
    if not _is_strict_int(start_val) or not _is_strict_int(end_val):
        raise GrowthSnapshotError(f"{field_label} counters must be integers")
    if int(end_val) < int(start_val):
        raise GrowthSnapshotError(
            f"{field_label} cumulative counter decreased ({start_val} -> {end_val})"
        )
    return int(end_val) - int(start_val)


def compare_equal_windows(
    *,
    prev_start: dict[str, object],
    prev_end: dict[str, object],
    curr_start: dict[str, object],
    curr_end: dict[str, object],
    max_window_skew_seconds: int = 0,
) -> dict[str, object]:
    if not _is_strict_int(max_window_skew_seconds) or max_window_skew_seconds < 0:
        raise GrowthSnapshotError("max_window_skew_seconds must be a non-negative integer")
    labeled = (
        (prev_start, "prev_start"),
        (prev_end, "prev_end"),
        (curr_start, "curr_start"),
        (curr_end, "curr_end"),
    )
    for snap, lbl in labeled:
        validate_public_snapshot(snap, lbl)

    repos = {str(snap["repo"]) for snap, _ in labeled}
    lh_fids = {str(snap["sources"]["launcherhub"]["fid"]) for snap, _ in labeled}  # type: ignore[index]
    leg_fids = {str(snap["sources"]["m5burner_legacy"]["fid"]) for snap, _ in labeled}  # type: ignore[index]
    if len(repos) != 1 or len(lh_fids) != 1 or len(leg_fids) != 1:
        raise GrowthSnapshotError(
            "all four snapshots in compare_equal_windows must target the exact same repo and catalog fids"
        )

    t_ps = parse_utc(prev_start["recorded_at_utc"], "prev_start.recorded_at_utc")
    t_pe = parse_utc(prev_end["recorded_at_utc"], "prev_end.recorded_at_utc")
    t_cs = parse_utc(curr_start["recorded_at_utc"], "curr_start.recorded_at_utc")
    t_ce = parse_utc(curr_end["recorded_at_utc"], "curr_end.recorded_at_utc")

    prev_sec = int((t_pe - t_ps).total_seconds())
    curr_sec = int((t_ce - t_cs).total_seconds())
    if prev_sec < ONE_DAY_SECONDS or curr_sec < ONE_DAY_SECONDS:
        raise GrowthSnapshotError(
            f"each comparison window must span at least 1 full day ({ONE_DAY_SECONDS}s), "
            f"got prev={prev_sec}s, curr={curr_sec}s"
        )
    if t_cs < t_pe:
        raise GrowthSnapshotError(
            "current window overlaps previous window; windows must be non-overlapping"
        )
    skew_sec = abs(curr_sec - prev_sec)
    if skew_sec > max_window_skew_seconds or skew_sec * 100 > min(prev_sec, curr_sec):
        raise GrowthSnapshotError(
            f"refusing unequal window durations: previous={prev_sec}s vs current={curr_sec}s "
            f"(skew {skew_sec}s, allowed={max_window_skew_seconds}s and <=1% of window)"
        )

    def window_metrics(s0: dict[str, object], s1: dict[str, object], prefix: str) -> dict[str, object]:
        src0 = s0["sources"]
        src1 = s1["sources"]
        assert isinstance(src0, dict) and isinstance(src1, dict)
        gh_repo0, gh_repo1 = src0["github_repo"], src1["github_repo"]
        gh_rel0, gh_rel1 = src0["github_releases"], src1["github_releases"]
        lh0, lh1 = src0["launcherhub"], src1["launcherhub"]
        leg0, leg1 = src0["m5burner_legacy"], src1["m5burner_legacy"]

        leg_delta: int | None = None
        if leg0.get("status") == "available" and leg1.get("status") == "available":
            leg_delta = _counter_delta(
                leg0["downloads"],
                leg1["downloads"],
                f"{prefix}.m5burner_legacy.downloads",
            )

        return {
            "github_repo": {
                "stars_delta": int(gh_repo1["stars"]) - int(gh_repo0["stars"]),
                "forks_delta": int(gh_repo1["forks"]) - int(gh_repo0["forks"]),
            },
            "github_releases": {
                "merged_downloads_delta": _counter_delta(
                    gh_rel0["merged_downloads"],
                    gh_rel1["merged_downloads"],
                    f"{prefix}.github_releases.merged_downloads",
                ),
                "factory_downloads_delta": _counter_delta(
                    gh_rel0["factory_downloads"],
                    gh_rel1["factory_downloads"],
                    f"{prefix}.github_releases.factory_downloads",
                ),
                "merged_plus_factory_downloads_delta": _counter_delta(
                    gh_rel0["merged_plus_factory_downloads"],
                    gh_rel1["merged_plus_factory_downloads"],
                    f"{prefix}.github_releases.merged_plus_factory_downloads",
                ),
            },
            "launcherhub": {
                "downloads_delta": _counter_delta(
                    lh0["downloads"],
                    lh1["downloads"],
                    f"{prefix}.launcherhub.downloads",
                ),
                "displayed_version_end": lh1["displayed_version"],
            },
            "m5burner_legacy": {
                "status_end": leg1.get("status"),
                "downloads_delta": leg_delta,
            },
        }

    prev_m = window_metrics(prev_start, prev_end, "previous_window")
    curr_m = window_metrics(curr_start, curr_end, "current_window")

    leg_prev = prev_m["m5burner_legacy"]["downloads_delta"]
    leg_curr = curr_m["m5burner_legacy"]["downloads_delta"]

    return {
        "strictly_equal_window_duration": prev_sec == curr_sec,
        "window_skew_seconds": skew_sec,
        "cross_catalog_totals_omitted_by_design": True,
        "downloads_do_not_measure_unique_users": True,
        "previous_window": {
            "start_utc": prev_start["recorded_at_utc"],
            "end_utc": prev_end["recorded_at_utc"],
            "duration_seconds": prev_sec,
            "per_source": prev_m,
        },
        "current_window": {
            "start_utc": curr_start["recorded_at_utc"],
            "end_utc": curr_end["recorded_at_utc"],
            "duration_seconds": curr_sec,
            "per_source": curr_m,
        },
        "per_source_change": {
            "github_repo_stars_change": (
                curr_m["github_repo"]["stars_delta"] - prev_m["github_repo"]["stars_delta"]
            ),
            "github_releases_merged_plus_factory_change": (
                curr_m["github_releases"]["merged_plus_factory_downloads_delta"]
                - prev_m["github_releases"]["merged_plus_factory_downloads_delta"]
            ),
            "launcherhub_downloads_change": (
                curr_m["launcherhub"]["downloads_delta"] - prev_m["launcherhub"]["downloads_delta"]
            ),
            "m5burner_legacy_downloads_change": (
                (leg_curr - leg_prev)
                if (leg_prev is not None and leg_curr is not None)
                else None
            ),
        },
    }


def compare_local_private_traffic_windows(
    *,
    daily_buckets: list[object],
    prev_start_utc: str,
    prev_end_utc: str,
    curr_start_utc: str,
    curr_end_utc: str,
) -> dict[str, object]:
    """Compare owner-local GitHub daily traffic counts over complete equal UTC-day windows without summing uniques."""
    if not daily_buckets:
        raise GrowthSnapshotError("daily_buckets cannot be empty")
    t_ps = parse_utc_midnight(prev_start_utc, "prev_start_utc")
    t_pe = parse_utc_midnight(prev_end_utc, "prev_end_utc")
    t_cs = parse_utc_midnight(curr_start_utc, "curr_start_utc")
    t_ce = parse_utc_midnight(curr_end_utc, "curr_end_utc")

    prev_sec = int((t_pe - t_ps).total_seconds())
    curr_sec = int((t_ce - t_cs).total_seconds())
    if prev_sec <= 0 or curr_sec <= 0 or prev_sec != curr_sec or prev_sec % ONE_DAY_SECONDS != 0:
        raise GrowthSnapshotError(
            f"local traffic windows must span an identical positive number of full UTC days "
            f"(prev={prev_sec}s, curr={curr_sec}s)"
        )
    if t_cs < t_pe:
        raise GrowthSnapshotError("local traffic windows must not overlap")

    window_days = curr_sec // ONE_DAY_SECONDS
    counts_by_day: dict[datetime, int] = {}
    for idx, item in enumerate(daily_buckets):
        label = f"daily_buckets[{idx}]"
        if not isinstance(item, dict):
            raise GrowthSnapshotError(f"{label} must be a JSON object")
        ts = parse_utc_midnight(item.get("timestamp"), f"{label}.timestamp")
        if ts in counts_by_day:
            raise GrowthSnapshotError(f"duplicate daily traffic timestamp: {format_utc(ts)}")
        counts_by_day[ts] = _require_non_negative_int(item, "count", label)

    def sum_complete_window(win_start: datetime, win_label: str) -> int:
        total = 0
        missing_days: list[str] = []
        for offset in range(window_days):
            day_dt = win_start + timedelta(days=offset)
            if day_dt not in counts_by_day:
                missing_days.append(format_utc(day_dt))
            else:
                total += counts_by_day[day_dt]
        if missing_days:
            raise GrowthSnapshotError(
                f"{win_label} is missing daily traffic buckets (export complete daily series, "
                f"including zero-count days): {missing_days!r}"
            )
        return total

    prev_total_count = sum_complete_window(t_ps, "previous_window")
    curr_total_count = sum_complete_window(t_cs, "current_window")

    return {
        "contains_owner_private_traffic": True,
        "shareable_in_public_cross_review": False,
        "daily_uniques_omitted_cannot_be_summed_across_days": True,
        "window_days": window_days,
        "window_duration_seconds": curr_sec,
        "previous_window_total_count": prev_total_count,
        "current_window_total_count": curr_total_count,
        "total_count_change": curr_total_count - prev_total_count,
    }


def evaluate_cohorts(
    *,
    entries: list[object],
    experiment_start_utc: str,
    window_end_utc: str,
    owner_login: str = DEFAULT_OWNER_LOGIN,
) -> dict[str, object]:
    start_dt = parse_utc(experiment_start_utc, "experiment_start_utc")
    end_dt = parse_utc(window_end_utc, "window_end_utc")
    if end_dt < start_dt:
        raise GrowthSnapshotError("window_end_utc must be >= experiment_start_utc")

    day_60_cutoff_dt = start_dt + timedelta(seconds=SIXTY_DAYS_SECONDS)
    day_90_cutoff_dt = start_dt + timedelta(seconds=NINETY_DAYS_SECONDS)
    effective_end_dt = min(end_dt, day_90_cutoff_dt)
    effective_day_60_dt = min(effective_end_dt, day_60_cutoff_dt)

    owner_norm = owner_login.strip().lower()
    if not owner_norm:
        raise GrowthSnapshotError("owner_login must be non-empty")

    _scan_for_private_data(entries, "entries")

    events_by_account: dict[str, list[dict[str, object]]] = {}
    all_reminders_by_account: dict[str, list[datetime]] = {}
    earliest_opt_in_by_account: dict[str, datetime] = {}
    pre_experiment_first_chat_accounts: set[str] = set()
    excluded_owner_or_bot_entries = 0
    pre_experiment_entries_ignored = 0
    post_day_90_entries_excluded = 0

    for idx, raw_item in enumerate(entries):
        label = f"entries[{idx}]"
        if not isinstance(raw_item, dict):
            raise GrowthSnapshotError(f"{label} must be a JSON object")
        _require_exact_keys(raw_item, CHECKIN_ENTRY_KEYS, label)

        login_raw = str(raw_item.get("account_login") or "").strip()
        if not login_raw or not re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})",
            login_raw.removesuffix("[bot]"),
        ):
            raise GrowthSnapshotError(f"{label}.account_login is invalid")
        login_norm = login_raw.lower()

        setup = raw_item.get("hardware_setup")
        if setup not in ALLOWED_HARDWARE_SETUPS:
            raise GrowthSnapshotError(
                f"{label}.hardware_setup must be one of {ALLOWED_HARDWARE_SETUPS!r}"
            )
        install_path = raw_item.get("install_path")
        if install_path not in ALLOWED_INSTALL_PATHS:
            raise GrowthSnapshotError(
                f"{label}.install_path must be one of {ALLOWED_INSTALL_PATHS!r}"
            )
        adv_ver = str(raw_item.get("adv_version") or "")
        if _semver_key(adv_ver) is None:
            raise GrowthSnapshotError(f"{label}.adv_version must be X.Y.Z, got {adv_ver!r}")

        checkin_dt = parse_utc(raw_item.get("checkin_at_utc"), f"{label}.checkin_at_utc")
        if checkin_dt > end_dt:
            raise GrowthSnapshotError(f"{label}.checkin_at_utc is after window_end_utc")

        chat_kind = raw_item.get("first_chat_kind")
        if chat_kind not in ALLOWED_FIRST_CHAT_KINDS:
            raise GrowthSnapshotError(
                f"{label}.first_chat_kind must be one of {ALLOWED_FIRST_CHAT_KINDS!r}"
            )
        raw_first_chat_ts = raw_item.get("first_chat_at_utc")
        first_dt: datetime | None = None
        if chat_kind == "install_only_no_chat":
            if raw_first_chat_ts is not None:
                raise GrowthSnapshotError(
                    f"{label}.first_chat_at_utc must be null when first_chat_kind='install_only_no_chat'"
                )
        else:
            first_dt = parse_utc(raw_first_chat_ts, f"{label}.first_chat_at_utc")
            if first_dt > checkin_dt:
                raise GrowthSnapshotError(
                    f"{label}.first_chat_at_utc ({raw_first_chat_ts}) cannot be after "
                    f"checkin_at_utc ({raw_item.get('checkin_at_utc')})"
                )

        followup = raw_item.get("followup_outcome")
        if followup not in ALLOWED_FOLLOWUP_OUTCOMES:
            raise GrowthSnapshotError(
                f"{label}.followup_outcome must be one of {ALLOWED_FOLLOWUP_OUTCOMES!r}"
            )
        repeat_kind = raw_item.get("repeat_chat_kind")
        followup_raw_ts = raw_item.get("followup_at_utc")
        followup_dt: datetime | None = None
        if followup == "none":
            if followup_raw_ts is not None or repeat_kind is not None:
                raise GrowthSnapshotError(
                    f"{label} repeat_chat_kind and followup_at_utc must be null when followup_outcome='none'"
                )
        else:
            if first_dt is None:
                raise GrowthSnapshotError(
                    f"{label} cannot record followup_outcome={followup!r} without a qualifying first chat"
                )
            followup_dt = parse_utc(followup_raw_ts, f"{label}.followup_at_utc")
            if followup_dt < first_dt or followup_dt > end_dt:
                raise GrowthSnapshotError(
                    f"{label}.followup_at_utc must lie within [first_chat_at_utc, window_end_utc]"
                )
            if followup == "confirmed_repeat_chat":
                if repeat_kind not in QUALIFYING_CHAT_KINDS:
                    raise GrowthSnapshotError(
                        f"{label}.repeat_chat_kind must be one of {QUALIFYING_CHAT_KINDS!r} "
                        "for confirmed_repeat_chat"
                    )
                if (followup_dt - first_dt).total_seconds() < SEVEN_DAYS_SECONDS:
                    raise GrowthSnapshotError(
                        f"{label} claims confirmed_repeat_chat after less than 7 full days "
                        f"({int((followup_dt - first_dt).total_seconds())}s < {SEVEN_DAYS_SECONDS}s)"
                    )
            elif repeat_kind is not None:
                raise GrowthSnapshotError(
                    f"{label}.repeat_chat_kind must be null when followup_outcome='dropped'"
                )

        opt_in = raw_item.get("participant_reminder_opt_in")
        owner_ok = raw_item.get("owner_reminder_approved")
        rem_raw_ts = raw_item.get("reminder_sent_at_utc")
        if not isinstance(opt_in, bool) or not isinstance(owner_ok, bool):
            raise GrowthSnapshotError(f"{label} reminder approval flags must be booleans")

        rem_dt: datetime | None = None
        if rem_raw_ts is not None:
            rem_dt = parse_utc(rem_raw_ts, f"{label}.reminder_sent_at_utc")
            if not opt_in or not owner_ok:
                raise GrowthSnapshotError(
                    f"{label} recorded reminder_sent_at_utc without independent participant opt-in and owner approval"
                )
            if first_dt is None:
                raise GrowthSnapshotError(
                    f"{label} recorded reminder_sent_at_utc for an account without a qualifying first chat"
                )
            if (rem_dt - first_dt).total_seconds() < SEVEN_DAYS_SECONDS or rem_dt > end_dt:
                raise GrowthSnapshotError(
                    f"{label}.reminder_sent_at_utc must be at least 7 full days after first_chat_at_utc and <= window_end_utc"
                )

        if login_norm == owner_norm or login_norm.endswith("[bot]"):
            excluded_owner_or_bot_entries += 1
            continue

        if rem_dt is not None:
            account_rems = all_reminders_by_account.setdefault(login_norm, [])
            account_rems.append(rem_dt)
            if len(account_rems) > 1:
                raise GrowthSnapshotError(
                    "duplicate reminders recorded across entries for a single external account (max 1 reminder)"
                )

        if checkin_dt > day_90_cutoff_dt:
            if opt_in:
                prev_opt_dt = earliest_opt_in_by_account.get(login_norm)
                if prev_opt_dt is None or checkin_dt < prev_opt_dt:
                    earliest_opt_in_by_account[login_norm] = checkin_dt
            post_day_90_entries_excluded += 1
            continue

        if checkin_dt < start_dt or (first_dt is not None and first_dt < start_dt):
            if first_dt is not None and first_dt < start_dt:
                pre_experiment_first_chat_accounts.add(login_norm)
            pre_experiment_entries_ignored += 1
            continue

        if opt_in:
            prev_opt_dt = earliest_opt_in_by_account.get(login_norm)
            if prev_opt_dt is None or checkin_dt < prev_opt_dt:
                earliest_opt_in_by_account[login_norm] = checkin_dt

        events_by_account.setdefault(login_norm, []).append(
            {
                "index": idx,
                "hardware_setup": setup,
                "install_path": install_path,
                "checkin_dt": checkin_dt,
                "qualifies_first_chat": first_dt is not None,
                "first_chat_dt": first_dt,
                "followup_outcome": followup,
                "followup_dt": followup_dt,
                "reminder_dt": rem_dt,
            }
        )

    first_chat_confirmed = 0
    first_chat_confirmed_by_day_60 = 0
    install_only_without_chat = 0
    by_setup = {"standalone_mesh_kit": 0, "ble_companion": 0}
    under_7d_observation = 0
    eligible_7d_cohort = 0
    confirmed_repeat_7d = 0
    explicit_drop_7d = 0
    silent_7d = 0
    total_reminders_sent = 0

    for acc_login, rem_list in all_reminders_by_account.items():
        opt_dt = earliest_opt_in_by_account.get(acc_login)
        for r_dt in rem_list:
            if opt_dt is None or r_dt < opt_dt:
                raise GrowthSnapshotError(
                    f"reminder_sent_at_utc ({format_utc(r_dt)}) cannot precede the participant's "
                    "earliest opt-in check-in timestamp"
                )

    for pre_acc in pre_experiment_first_chat_accounts:
        if pre_acc in events_by_account:
            pre_experiment_entries_ignored += len(events_by_account.pop(pre_acc))

    for acc_events in events_by_account.values():
        reminder_timestamps = [ev["reminder_dt"] for ev in acc_events if ev["reminder_dt"] is not None]
        if len(reminder_timestamps) > 1:
            raise GrowthSnapshotError(
                "duplicate reminders recorded across entries for a single external account (max 1 reminder)"
            )

        qualifying = sorted(
            (
                ev
                for ev in acc_events
                if ev["qualifies_first_chat"]
                and ev["first_chat_dt"] is not None
                and ev["first_chat_dt"] <= effective_end_dt
            ),
            key=lambda ev: (ev["first_chat_dt"], int(ev["index"])),
        )
        if not qualifying:
            install_only_without_chat += 1
            continue

        earliest = qualifying[0]
        earliest_first_dt: datetime = earliest["first_chat_dt"]  # type: ignore[assignment]
        if reminder_timestamps:
            r_dt: datetime = reminder_timestamps[0]  # type: ignore[assignment]
            if (r_dt - earliest_first_dt).total_seconds() < SEVEN_DAYS_SECONDS:
                raise GrowthSnapshotError(
                    "reminder_sent_at_utc is less than 7 full days after earliest qualifying first chat"
                )
            if r_dt <= effective_end_dt:
                total_reminders_sent += 1

        first_chat_confirmed += 1
        by_setup[str(earliest["hardware_setup"])] += 1
        if any(
            ev["first_chat_dt"] <= effective_day_60_dt  # type: ignore[operator]
            and ev["checkin_dt"] <= effective_day_60_dt  # type: ignore[operator]
            for ev in qualifying
        ):
            first_chat_confirmed_by_day_60 += 1

        followups = [
            ev
            for ev in qualifying
            if ev["followup_outcome"] != "none"
            and ev["followup_dt"] is not None
            and ev["followup_dt"] <= effective_end_dt
        ]
        if any(
            ev["followup_dt"] is not None and ev["followup_dt"] > day_90_cutoff_dt
            for ev in qualifying
        ):
            post_day_90_entries_excluded += 1

        latest_outcome = "none"
        if followups:
            followups.sort(key=lambda ev: (ev["followup_dt"], int(ev["index"])))
            for f_ev in followups:
                f_dt: datetime = f_ev["followup_dt"]  # type: ignore[assignment]
                if (
                    f_ev["followup_outcome"] == "confirmed_repeat_chat"
                    and (f_dt - earliest_first_dt).total_seconds() < SEVEN_DAYS_SECONDS
                ):
                    raise GrowthSnapshotError(
                        "confirmed_repeat_chat follow-up is less than 7 full days after earliest first chat"
                    )
            latest_outcome = str(followups[-1]["followup_outcome"])

        age_sec = (effective_end_dt - earliest_first_dt).total_seconds()
        if age_sec < SEVEN_DAYS_SECONDS:
            under_7d_observation += 1
            continue
        eligible_7d_cohort += 1
        if latest_outcome == "confirmed_repeat_chat":
            confirmed_repeat_7d += 1
        elif latest_outcome == "dropped":
            explicit_drop_7d += 1
        else:
            silent_7d += 1

    elapsed_sec = int((effective_end_dt - start_dt).total_seconds())
    raw_elapsed_sec = int((end_dt - start_dt).total_seconds())
    summary = {
        "schema_version": COHORT_SCHEMA_VERSION,
        "contains_account_handles_or_pii": False,
        "experiment_start_utc": experiment_start_utc,
        "day_90_cutoff_utc": format_utc(day_90_cutoff_dt),
        "window_end_utc": window_end_utc,
        "effective_evaluation_end_utc": format_utc(effective_end_dt),
        "elapsed_days_within_90d": elapsed_sec // ONE_DAY_SECONDS,
        "unique_external_accounts_within_90d": len(events_by_account),
        "excluded_owner_or_bot_entries": excluded_owner_or_bot_entries,
        "pre_experiment_entries_ignored": pre_experiment_entries_ignored,
        "post_day_90_entries_excluded": post_day_90_entries_excluded,
        "install_only_without_chat_count": install_only_without_chat,
        "first_chat_confirmed_count": first_chat_confirmed,
        "first_chat_by_setup": by_setup,
        "under_7d_observation_count": under_7d_observation,
        "horizon_7d_plus": {
            "eligible_cohort_count": eligible_7d_cohort,
            "confirmed_repeat_count": confirmed_repeat_7d,
            "explicit_drop_count": explicit_drop_7d,
            "silent_count": silent_7d,
        },
        "total_opt_in_reminders_sent": total_reminders_sent,
        "benchmarks_90d": {
            "target_first_chats": TARGET_FIRST_CHATS,
            "target_repeat_7d_chats": TARGET_REPEAT_7D_CHATS,
            "first_chat_confirmed_by_day_60_count": first_chat_confirmed_by_day_60,
            "first_chat_target_met": first_chat_confirmed >= TARGET_FIRST_CHATS,
            "repeat_7d_target_met": confirmed_repeat_7d >= TARGET_REPEAT_7D_CHATS,
            "day_60_observed_sessions_recommended": (
                elapsed_sec >= SIXTY_DAYS_SECONDS and first_chat_confirmed_by_day_60 < 5
            ),
            "ninety_day_window_complete": raw_elapsed_sec >= NINETY_DAYS_SECONDS,
        },
    }
    _scan_for_private_data(summary)
    return summary


def wire_live_discussion_link(
    *,
    html_path: Path,
    discussion_url: str,
    expected_title_substring: str,
    owner_pinned_confirmed: bool,
    http_get_html=None,
) -> dict[str, object]:
    if not owner_pinned_confirmed:
        raise GrowthSnapshotError(
            "refusing to wire Discussion URL without --confirm-owner-pinned"
        )
    title_needle = expected_title_substring.strip()
    if len(title_needle) < 8:
        raise GrowthSnapshotError(
            "--expected-title-substring must contain at least 8 non-whitespace characters "
            "from the live pinned Discussion title"
        )

    cleaned_url = discussion_url.strip()
    match = DISCUSSION_URL_RE.fullmatch(cleaned_url)
    if not match:
        raise GrowthSnapshotError(
            "discussion URL must match exact https://github.com/anton-vinogradov/meshtastic-adv/discussions/<ID> "
            "with no query parameters or tracking fragments"
        )
    discussion_number = int(match.group(1))

    if not html_path.is_file() or html_path.is_symlink():
        raise GrowthSnapshotError(f"HTML file must be a regular non-symlink file: {html_path}")

    fetch_html = http_get_html or _default_http_get_html
    try:
        status, final_url, body = fetch_html(cleaned_url)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise GrowthSnapshotError(
            f"failed to verify live GitHub Discussion {cleaned_url}: {error}"
        ) from error
    if status != 200 or final_url.rstrip("/") != cleaned_url:
        raise GrowthSnapshotError(
            f"GitHub Discussion {cleaned_url} is not live (status={status}, final_url={final_url!r})"
        )
    if f"/anton-vinogradov/meshtastic-adv/discussions/{discussion_number}" not in body:
        raise GrowthSnapshotError(
            f"live response for {cleaned_url} did not confirm Discussion #{discussion_number}"
        )
    title_match = re.search(r"<title>(.*?)</title>", body, re.IGNORECASE | re.DOTALL)
    page_title = title_match.group(1) if title_match else ""
    if title_needle.lower() not in page_title.lower():
        raise GrowthSnapshotError(
            f"live Discussion #{discussion_number} <title> did not match expected title substring "
            f"{title_needle!r}"
        )

    original = html_path.read_text(encoding="utf-8")
    original_hashes = re.findall(r"\?sha256=[0-9a-f]{64}", original)
    matches = list(EXISTING_CHECKIN_RE.finditer(original))
    if len(matches) != 1:
        raise GrowthSnapshotError("expected one install-feedback-checkin paragraph")
    paragraph = matches[0]
    updated_paragraph, count = re.subn(
        r'href="https://github\.com/anton-vinogradov/meshtastic-adv/discussions/[1-9][0-9]*"',
        f'href="{cleaned_url}"',
        paragraph.group(),
    )
    if count != 1:
        raise GrowthSnapshotError("expected one project discussion link in the feedback paragraph")
    updated = original[:paragraph.start()] + updated_paragraph + original[paragraph.end():]

    if "script-src 'self'" not in updated or "connect-src 'self'" not in updated:
        raise GrowthSnapshotError("strict CSP directives missing from updated HTML")
    if re.findall(r"\?sha256=[0-9a-f]{64}", updated) != original_hashes:
        raise GrowthSnapshotError("asset ?sha256= bindings changed unexpectedly")

    if updated != original:
        tmp_path = html_path.with_name(f".{html_path.name}.tmp.{os.getpid()}")
        try:
            tmp_path.write_text(updated, encoding="utf-8")
            os.replace(tmp_path, html_path)
        finally:
            tmp_path.unlink(missing_ok=True)

    return {
        "updated": updated != original,
        "discussion_number": discussion_number,
        "discussion_url": cleaned_url,
        "verified_live": True,
    }


def _write_json_atomic(output_path: Path, payload: dict[str, object], *, mode: int = 0o644) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_name(f".{output_path.name}.tmp.{os.getpid()}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, output_path)
    finally:
        tmp.unlink(missing_ok=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    snap_p = sub.add_parser(
        "snapshot",
        help="collect a read-only public snapshot of GitHub Releases, repo stats, LauncherHub, and M5Burner",
    )
    snap_p.add_argument("--output", type=Path)
    snap_p.add_argument("--repo", default=DEFAULT_REPO)
    snap_p.add_argument("--launcherhub-fid", default=DEFAULT_LAUNCHERHUB_FID)
    snap_p.add_argument("--legacy-m5burner-fid", default=DEFAULT_LEGACY_M5BURNER_FID)

    cmp_p = sub.add_parser(
        "compare-windows",
        help="compare two non-overlapping equal-duration snapshot windows per source without summing catalogs",
    )
    cmp_p.add_argument("--prev-start", required=True, type=Path)
    cmp_p.add_argument("--prev-end", required=True, type=Path)
    cmp_p.add_argument("--curr-start", required=True, type=Path)
    cmp_p.add_argument("--curr-end", required=True, type=Path)
    cmp_p.add_argument("--max-window-skew-seconds", type=int, default=0)
    cmp_p.add_argument("--output", type=Path)

    traf_p = sub.add_parser(
        "compare-local-traffic",
        help="compare owner-only daily GitHub traffic counts over complete equal UTC-day windows",
    )
    traf_p.add_argument("--buckets", required=True, type=Path)
    traf_p.add_argument("--prev-start-utc", required=True)
    traf_p.add_argument("--prev-end-utc", required=True)
    traf_p.add_argument("--curr-start-utc", required=True)
    traf_p.add_argument("--curr-end-utc", required=True)
    traf_p.add_argument("--output", type=Path)

    coh_p = sub.add_parser(
        "evaluate-cohorts",
        help="compute deduplicated voluntary first-chat and 7+ day repeat/drop/silent cohorts within Day 0..90",
    )
    coh_p.add_argument(
        "--entries",
        required=True,
        type=Path,
        help="JSON list of manually verified structured check-in entries",
    )
    coh_p.add_argument("--experiment-start-utc", required=True)
    coh_p.add_argument("--window-end-utc", required=True)
    coh_p.add_argument("--owner-login", default=DEFAULT_OWNER_LOGIN)
    coh_p.add_argument("--output", type=Path)

    link_p = sub.add_parser(
        "set-discussion-link",
        help="verify a live owner-pinned GitHub Discussion URL over HTTPS and wire it CSP-safely into HTML",
    )
    link_p.add_argument("--html", required=True, type=Path)
    link_p.add_argument("--discussion-url", required=True)
    link_p.add_argument(
        "--expected-title-substring",
        required=True,
        help="exact substring from the pinned GitHub Discussion <title> verified over live HTTPS",
    )
    link_p.add_argument(
        "--confirm-owner-pinned",
        action="store_true",
        help="confirm the owner created and pinned this exact Discussion thread",
    )
    return parser


def _load_json_file(path: Path) -> object:
    if not path.is_file() or path.is_symlink():
        raise GrowthSnapshotError(f"input must be a regular non-symlink file: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GrowthSnapshotError(f"invalid UTF-8 JSON in {path}") from error


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "snapshot":
            result = collect_public_snapshot(
                repo=args.repo,
                launcherhub_fid=args.launcherhub_fid,
                legacy_m5burner_fid=args.legacy_m5burner_fid,
            )
            if args.output is not None:
                _write_json_atomic(args.output, result)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "compare-windows":
            result = compare_equal_windows(
                prev_start=_load_json_file(args.prev_start),  # type: ignore[arg-type]
                prev_end=_load_json_file(args.prev_end),  # type: ignore[arg-type]
                curr_start=_load_json_file(args.curr_start),  # type: ignore[arg-type]
                curr_end=_load_json_file(args.curr_end),  # type: ignore[arg-type]
                max_window_skew_seconds=args.max_window_skew_seconds,
            )
            if args.output is not None:
                _write_json_atomic(args.output, result)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "compare-local-traffic":
            raw_obj = _load_json_file(args.buckets)
            buckets = (
                raw_obj.get("views")
                if isinstance(raw_obj, dict) and "views" in raw_obj
                else raw_obj.get("clones")
                if isinstance(raw_obj, dict) and "clones" in raw_obj
                else raw_obj
            )
            if not isinstance(buckets, list):
                raise GrowthSnapshotError("--buckets must be a JSON list or GitHub views/clones object")
            result = compare_local_private_traffic_windows(
                daily_buckets=buckets,
                prev_start_utc=args.prev_start_utc,
                prev_end_utc=args.prev_end_utc,
                curr_start_utc=args.curr_start_utc,
                curr_end_utc=args.curr_end_utc,
            )
            if args.output is not None:
                _write_json_atomic(args.output, result, mode=0o600)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "evaluate-cohorts":
            raw_entries = _load_json_file(args.entries)
            if not isinstance(raw_entries, list):
                raise GrowthSnapshotError("--entries JSON root must be a list")
            result = evaluate_cohorts(
                entries=raw_entries,
                experiment_start_utc=args.experiment_start_utc,
                window_end_utc=args.window_end_utc,
                owner_login=args.owner_login,
            )
            if args.output is not None:
                _write_json_atomic(args.output, result)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "set-discussion-link":
            result = wire_live_discussion_link(
                html_path=args.html,
                discussion_url=args.discussion_url,
                expected_title_substring=args.expected_title_substring,
                owner_pinned_confirmed=args.confirm_owner_pinned,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    except (OSError, GrowthSnapshotError) as error:
        sys.exit(str(error))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
