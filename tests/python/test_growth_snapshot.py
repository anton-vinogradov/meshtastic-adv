import contextlib
import copy
from datetime import datetime, timezone
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class GrowthSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.gs = _load_module("growth_snapshot", "scripts/growth_snapshot.py")
        cls.check_docs = _load_module("check_docs_for_growth", "scripts/check-docs.py")
        cls.check_installer = _load_module(
            "check_installer_for_growth", "scripts/check-installer.py"
        )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_snapshot(
        self,
        ts: str,
        *,
        stars: int = 53,
        merged_dl: int = 2684,
        factory_dl: int = 394,
        lh_dl: int = 400,
        lh_ver: str = "0.4.36",
        lh_vers_count: int = 23,
        legacy_dl: int | None = 1087,
        legacy_vers_count: int | None = 37,
        legacy_status: str = "available",
    ) -> dict[str, object]:
        return {
            "schema_version": 1,
            "contains_owner_private_traffic": False,
            "recorded_at_utc": ts,
            "repo": "anton-vinogradov/meshtastic-adv",
            "sources": {
                "github_repo": {
                    "stars": stars,
                    "forks": 3,
                    "watchers": 2,
                    "open_issues": 2,
                    "homepage": "https://anton-vinogradov.github.io/meshtastic-adv/",
                },
                "github_releases": {
                    "non_draft_release_count": 82,
                    "latest_stable_tag": "v1.1.2",
                    "latest_stable_merged_plus_factory": 2438,
                    "merged_downloads": merged_dl,
                    "factory_downloads": factory_dl,
                    "merged_plus_factory_downloads": merged_dl + factory_dl,
                    "unifont_downloads": 252,
                },
                "launcherhub": {
                    "fid": "1897200000000001593",
                    "category": "cardputer-adv",
                    "downloads": lh_dl,
                    "stars": 0,
                    "versions_count": lh_vers_count,
                    "displayed_version": lh_ver,
                },
                "m5burner_legacy": {
                    "status": legacy_status,
                    "fid": "78f98d6ec06fe700fa9edced6434a3f0",
                    "downloads": legacy_dl if legacy_status == "available" else None,
                    "versions_count": legacy_vers_count if legacy_status == "available" else None,
                    "latest_version": "1.1.2" if legacy_status == "available" else None,
                },
            },
        }

    def _entry(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "account_login": "mesh-user-1",
            "hardware_setup": "ble_companion",
            "install_path": "web_installer",
            "adv_version": "1.1.2",
            "checkin_at_utc": "2027-01-02T10:00:00Z",
            "first_chat_kind": "sent_dm_ack",
            "first_chat_at_utc": "2027-01-02T10:00:00Z",
            "followup_outcome": "none",
            "repeat_chat_kind": None,
            "followup_at_utc": None,
            "participant_reminder_opt_in": False,
            "owner_reminder_approved": False,
            "reminder_sent_at_utc": None,
        }
        base.update(overrides)
        return base

    def test_collect_public_snapshot_parses_real_give_me_the_list_top_level_array(self):
        seen_urls: list[str] = []
        lh_versions = [
            {"version": f"0.4.{14 + idx}", "published_at": f"2026-07-{1 + idx:02d}"}
            for idx in range(23)
        ]
        legacy_versions = [
            {"version": f"0.4.{idx}", "published": True} for idx in range(36)
        ] + [{"version": "1.1.2", "published": True}]

        def fake_get(url: str):
            seen_urls.append(url)
            if url == "https://api.github.com/repos/anton-vinogradov/meshtastic-adv":
                return {
                    "stargazers_count": 53,
                    "forks_count": 3,
                    "subscribers_count": 2,
                    "open_issues_count": 2,
                    "homepage": None,
                }
            if url.startswith("https://api.github.com/repos/anton-vinogradov/meshtastic-adv/releases?"):
                return [
                    {
                        "tag_name": "v1.1.2",
                        "draft": False,
                        "prerelease": False,
                        "assets": [
                            {"name": "meshtastic-adv-cardputer-adv-merged.bin", "download_count": 2044},
                            {"name": "meshtastic-adv-v1.1.2.factory.bin", "download_count": 394},
                            {"name": "unifont.bin", "download_count": 252},
                        ],
                    },
                    {
                        "tag_name": "v1.2.0-rc.1",
                        "draft": False,
                        "prerelease": True,
                        "assets": [
                            {"name": "meshtastic-adv-cardputer-adv-merged.bin", "download_count": 5}
                        ],
                    },
                ]
            if url == "https://api.launcherhub.net/giveMeTheList":
                return [
                    {
                        "fid": "1897200000000001593",
                        "category": "cardputer-adv",
                        "download": 400,
                        "star": 0,
                        "versions": lh_versions,
                    }
                ]
            if url == "https://m5burner-api.m5stack.com/api/firmware":
                return [
                    {
                        "fid": "78f98d6ec06fe700fa9edced6434a3f0",
                        "download": 1087,
                        "versions": legacy_versions,
                    }
                ]
            raise AssertionError(url)

        snap = self.gs.collect_public_snapshot(
            http_get_json=fake_get,
            now_utc=datetime(2026, 12, 27, 16, 0, 0, tzinfo=timezone.utc),
        )
        self.assertIn("https://api.launcherhub.net/giveMeTheList", seen_urls)
        self.assertEqual(snap["sources"]["launcherhub"]["versions_count"], 23)
        self.assertEqual(snap["sources"]["launcherhub"]["displayed_version"], "0.4.36")
        self.assertEqual(snap["sources"]["m5burner_legacy"]["versions_count"], 37)
        self.assertEqual(snap["sources"]["m5burner_legacy"]["latest_version"], "1.1.2")

    def test_launcherhub_displayed_version_preserves_first_entry_on_equal_published_at_dates(self):
        versions = [
            {"version": "1.1.2", "published_at": "2026-12-28"},
            {"version": "1.1.1", "published_at": "2026-12-28"},
            {"version": "0.4.36", "published_at": "2026-08-05"},
        ]
        self.assertEqual(self.gs._launcherhub_displayed_version(versions), "1.1.2")

    def test_collect_public_snapshot_rejects_missing_download_counters_without_zero_fallback(self):
        def fake_missing_lh_download(url: str):
            if url.endswith("/repos/anton-vinogradov/meshtastic-adv"):
                return {
                    "stargazers_count": 53,
                    "forks_count": 3,
                    "subscribers_count": 2,
                    "open_issues_count": 2,
                    "homepage": None,
                }
            if "/releases?" in url:
                return [
                    {
                        "tag_name": "v1.1.2",
                        "draft": False,
                        "prerelease": False,
                        "assets": [
                            {"name": "meshtastic-adv-cardputer-adv-merged.bin", "download_count": 10}
                        ],
                    }
                ]
            if url == "https://api.launcherhub.net/giveMeTheList":
                return [
                    {
                        "fid": "1897200000000001593",
                        "category": "cardputer-adv",
                        "star": 0,
                        "versions": [{"version": "0.4.36", "published_at": "2026-08-05"}],
                    }
                ]
            raise AssertionError(url)

        with self.assertRaisesRegex(
            self.gs.GrowthSnapshotError,
            "launcherhub is missing required integer counter 'download'",
        ):
            self.gs.collect_public_snapshot(http_get_json=fake_missing_lh_download)

    def test_collect_public_snapshot_handles_html_or_retired_legacy_m5burner_with_null_counters(self):
        def fake_html_legacy(url: str):
            if url.endswith("/repos/anton-vinogradov/meshtastic-adv"):
                return {
                    "stargazers_count": 53,
                    "forks_count": 3,
                    "subscribers_count": 2,
                    "open_issues_count": 2,
                    "homepage": None,
                }
            if "/releases?" in url:
                return [
                    {
                        "tag_name": "v1.1.2",
                        "draft": False,
                        "prerelease": False,
                        "assets": [
                            {"name": "meshtastic-adv-cardputer-adv-merged.bin", "download_count": 10}
                        ],
                    }
                ]
            if url == "https://api.launcherhub.net/giveMeTheList":
                return [
                    {
                        "fid": "1897200000000001593",
                        "category": "cardputer-adv",
                        "download": 400,
                        "star": 0,
                        "versions": [{"version": "1.1.2", "published_at": "2026-12-28"}],
                    }
                ]
            if url == "https://m5burner-api.m5stack.com/api/firmware":
                raise json.JSONDecodeError("<html>Service Retired</html>", "<html>", 0)
            raise AssertionError(url)

        snap = self.gs.collect_public_snapshot(
            http_get_json=fake_html_legacy,
            now_utc=datetime(2027, 1, 8, 0, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(snap["sources"]["m5burner_legacy"]["status"], "retired_or_unreachable")
        self.assertIsNone(snap["sources"]["m5burner_legacy"]["downloads"])

        t0 = self._make_snapshot("2027-01-01T00:00:00Z", legacy_status="available", legacy_dl=1087)
        t1 = self._make_snapshot("2027-01-08T00:00:00Z", legacy_status="available", legacy_dl=1090)
        t2 = self._make_snapshot("2027-01-15T00:00:00Z", legacy_status="retired_or_unreachable")
        cmp_res = self.gs.compare_equal_windows(
            prev_start=t0,
            prev_end=t1,
            curr_start=t1,
            curr_end=t2,
        )
        self.assertIsNone(cmp_res["current_window"]["per_source"]["m5burner_legacy"]["downloads_delta"])
        self.assertIsNone(cmp_res["per_source_change"]["m5burner_legacy_downloads_change"])

    def test_compare_equal_windows_computes_isolated_per_source_deltas_for_exact_7d_windows(self):
        t0 = self._make_snapshot("2027-01-01T00:00:00Z", stars=53, merged_dl=2600, factory_dl=400, lh_dl=400)
        t1 = self._make_snapshot("2027-01-08T00:00:00Z", stars=56, merged_dl=2640, factory_dl=405, lh_dl=430)
        t2 = self._make_snapshot("2027-01-15T00:00:00Z", stars=62, merged_dl=2710, factory_dl=415, lh_dl=490)

        res = self.gs.compare_equal_windows(
            prev_start=t0,
            prev_end=t1,
            curr_start=t1,
            curr_end=t2,
        )
        self.assertTrue(res["strictly_equal_window_duration"])
        self.assertTrue(res["downloads_do_not_measure_unique_users"])
        self.assertNotIn("total_downloads", json.dumps(res))
        self.assertEqual(
            res["per_source_change"]["github_releases_merged_plus_factory_change"],
            35,
        )
        self.assertEqual(res["per_source_change"]["launcherhub_downloads_change"], 30)

    def test_compare_equal_windows_rejects_1s_vs_3601s_and_any_unequal_duration_by_default(self):
        s_0 = self._make_snapshot("2027-01-01T00:00:00Z")
        s_1s = self._make_snapshot("2027-01-01T00:00:01Z")
        s_3602s = self._make_snapshot("2027-01-01T01:00:02Z")
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "at least 1 full day"):
            self.gs.compare_equal_windows(
                prev_start=s_0,
                prev_end=s_1s,
                curr_start=s_1s,
                curr_end=s_3602s,
            )

        t0 = self._make_snapshot("2027-01-01T00:00:00Z")
        t7 = self._make_snapshot("2027-01-08T00:00:00Z")
        t14_plus_1m = self._make_snapshot("2027-01-15T00:01:00Z")
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "refusing unequal window durations"):
            self.gs.compare_equal_windows(
                prev_start=t0,
                prev_end=t7,
                curr_start=t7,
                curr_end=t14_plus_1m,
            )

    def test_compare_equal_windows_rejects_overlapping_windows(self):
        t0 = self._make_snapshot("2027-01-01T00:00:00Z")
        t7 = self._make_snapshot("2027-01-08T00:00:00Z")
        t_overlap = self._make_snapshot("2027-01-05T00:00:00Z")
        t_overlap_end = self._make_snapshot("2027-01-12T00:00:00Z")
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "overlaps previous window"):
            self.gs.compare_equal_windows(
                prev_start=t0,
                prev_end=t7,
                curr_start=t_overlap,
                curr_end=t_overlap_end,
            )

    def test_compare_equal_windows_rejects_owner_private_traffic_flag(self):
        t0 = self._make_snapshot("2027-01-01T00:00:00Z")
        t7 = self._make_snapshot("2027-01-08T00:00:00Z")
        private_snap = copy.deepcopy(t0)
        private_snap["contains_owner_private_traffic"] = True
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "owner-private traffic"):
            self.gs.compare_equal_windows(
                prev_start=private_snap,
                prev_end=t7,
                curr_start=t7,
                curr_end=self._make_snapshot("2027-01-15T00:00:00Z"),
            )

    def test_compare_local_private_traffic_windows_rejects_empty_buckets_and_missing_utc_days(self):
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "cannot be empty"):
            self.gs.compare_local_private_traffic_windows(
                daily_buckets=[],
                prev_start_utc="2027-01-01T00:00:00Z",
                prev_end_utc="2027-01-03T00:00:00Z",
                curr_start_utc="2027-01-03T00:00:00Z",
                curr_end_utc="2027-01-05T00:00:00Z",
            )

        gapped_buckets = [
            {"timestamp": "2027-01-01T00:00:00Z", "count": 10},
            # Missing 2027-01-02T00:00:00Z
            {"timestamp": "2027-01-03T00:00:00Z", "count": 20},
            {"timestamp": "2027-01-04T00:00:00Z", "count": 25},
        ]
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "missing daily traffic buckets"):
            self.gs.compare_local_private_traffic_windows(
                daily_buckets=gapped_buckets,
                prev_start_utc="2027-01-01T00:00:00Z",
                prev_end_utc="2027-01-03T00:00:00Z",
                curr_start_utc="2027-01-03T00:00:00Z",
                curr_end_utc="2027-01-05T00:00:00Z",
            )

    def test_compare_local_private_traffic_windows_sums_complete_contiguous_utc_days_without_uniques(self):
        buckets = [
            {"timestamp": f"2027-01-{day:02d}T00:00:00Z", "count": 10 if day <= 7 else 25, "uniques": 9}
            for day in range(1, 15)
        ]
        res = self.gs.compare_local_private_traffic_windows(
            daily_buckets=buckets,
            prev_start_utc="2027-01-01T00:00:00Z",
            prev_end_utc="2027-01-08T00:00:00Z",
            curr_start_utc="2027-01-08T00:00:00Z",
            curr_end_utc="2027-01-15T00:00:00Z",
        )
        self.assertTrue(res["contains_owner_private_traffic"])
        self.assertFalse(res["shareable_in_public_cross_review"])
        self.assertEqual(res["window_days"], 7)
        self.assertEqual(res["previous_window_total_count"], 70)
        self.assertEqual(res["current_window_total_count"], 175)
        self.assertEqual(res["total_count_change"], 105)

    def test_evaluate_cohorts_counts_structured_first_and_7d_repeat_chats_without_pii(self):
        entries = [
            self._entry(account_login="anton-vinogradov"),
            self._entry(
                account_login="early-bird",
                checkin_at_utc="2026-12-25T10:00:00Z",
                first_chat_at_utc="2026-12-25T10:00:00Z",
            ),
            self._entry(
                account_login="flasher-only",
                first_chat_kind="install_only_no_chat",
                first_chat_at_utc=None,
            ),
            self._entry(
                account_login="AliceMesh",
                hardware_setup="ble_companion",
                checkin_at_utc="2027-01-02T10:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
                participant_reminder_opt_in=True,
            ),
            self._entry(
                account_login="alicemesh",
                hardware_setup="ble_companion",
                checkin_at_utc="2027-01-10T12:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
                followup_outcome="confirmed_repeat_chat",
                repeat_chat_kind="read_message",
                followup_at_utc="2027-01-10T12:00:00Z",
                participant_reminder_opt_in=True,
                owner_reminder_approved=True,
                reminder_sent_at_utc="2027-01-09T15:00:00Z",
            ),
            self._entry(
                account_login="bob-kit",
                hardware_setup="standalone_mesh_kit",
                checkin_at_utc="2027-01-02T12:00:00Z",
                first_chat_at_utc="2027-01-02T12:00:00Z",
                followup_outcome="dropped",
                followup_at_utc="2027-01-11T00:00:00Z",
            ),
            self._entry(
                account_login="carol-silent",
                hardware_setup="ble_companion",
                checkin_at_utc="2027-01-03T00:00:00Z",
                first_chat_at_utc="2027-01-03T00:00:00Z",
            ),
            self._entry(
                account_login="dave-new",
                hardware_setup="standalone_mesh_kit",
                checkin_at_utc="2027-01-13T00:00:00Z",
                first_chat_at_utc="2027-01-13T00:00:00Z",
            ),
        ]

        summary = self.gs.evaluate_cohorts(
            entries=entries,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-01-15T00:00:00Z",
        )
        self.assertFalse(hasattr(self.gs, "extract_checkins_from_discussion_comments"))
        self.assertNotIn("alicemesh", json.dumps(summary).lower())
        self.assertEqual(summary["excluded_owner_or_bot_entries"], 1)
        self.assertEqual(summary["pre_experiment_entries_ignored"], 1)
        self.assertEqual(summary["install_only_without_chat_count"], 1)
        self.assertEqual(summary["first_chat_confirmed_count"], 4)
        self.assertEqual(
            summary["first_chat_by_setup"],
            {"standalone_mesh_kit": 2, "ble_companion": 2},
        )
        self.assertEqual(summary["under_7d_observation_count"], 1)
        self.assertEqual(
            summary["horizon_7d_plus"],
            {
                "eligible_cohort_count": 3,
                "confirmed_repeat_count": 1,
                "explicit_drop_count": 1,
                "silent_count": 1,
            },
        )
        self.assertEqual(summary["total_opt_in_reminders_sent"], 1)

    def test_evaluate_cohorts_excludes_later_posts_from_pre_experiment_first_chat_account(self):
        entries = [
            self._entry(
                account_login="existing-pilot",
                checkin_at_utc="2026-12-20T10:00:00Z",
                first_chat_at_utc="2026-12-20T10:00:00Z",
            ),
            self._entry(
                account_login="EXISTING-PILOT",
                checkin_at_utc="2027-01-05T10:00:00Z",
                first_chat_at_utc="2027-01-05T10:00:00Z",
            ),
            self._entry(
                account_login="new-pilot",
                checkin_at_utc="2027-01-06T10:00:00Z",
                first_chat_at_utc="2027-01-06T10:00:00Z",
            ),
        ]
        summary = self.gs.evaluate_cohorts(
            entries=entries,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-01-15T00:00:00Z",
        )
        self.assertEqual(summary["pre_experiment_entries_ignored"], 2)
        self.assertEqual(summary["first_chat_confirmed_count"], 1)

    def test_evaluate_cohorts_rejects_first_chat_after_checkin_timestamp(self):
        impossible_future_chat = [
            self._entry(
                checkin_at_utc="2026-12-20T10:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
            )
        ]
        with self.assertRaisesRegex(
            self.gs.GrowthSnapshotError,
            "cannot be after checkin_at_utc",
        ):
            self.gs.evaluate_cohorts(
                entries=impossible_future_chat,
                experiment_start_utc="2027-01-01T00:00:00Z",
                window_end_utc="2027-04-05T00:00:00Z",
            )

    def test_evaluate_cohorts_excludes_late_post_day_90_checkin_even_if_claiming_early_chat(self):
        late_form = [
            self._entry(
                checkin_at_utc="2027-04-04T00:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
            )
        ]
        summary = self.gs.evaluate_cohorts(
            entries=late_form,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-04-05T00:00:00Z",
        )
        self.assertEqual(summary["first_chat_confirmed_count"], 0)
        self.assertEqual(summary["post_day_90_entries_excluded"], 1)

    def test_evaluate_cohorts_post_day_90_entry_claiming_pre_experiment_chat_does_not_erase_early_entry(self):
        entries = [
            self._entry(
                account_login="steady-user",
                checkin_at_utc="2027-01-02T10:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
            ),
            self._entry(
                account_login="steady-user",
                checkin_at_utc="2027-04-04T00:00:00Z",
                first_chat_at_utc="2026-12-24T00:00:00Z",
            ),
        ]
        summary = self.gs.evaluate_cohorts(
            entries=entries,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-04-05T00:00:00Z",
        )
        self.assertEqual(summary["first_chat_confirmed_count"], 1)
        self.assertEqual(summary["post_day_90_entries_excluded"], 1)
        self.assertEqual(summary["pre_experiment_entries_ignored"], 0)

    def test_evaluate_cohorts_rejects_reminder_sent_before_earliest_opt_in_checkin(self):
        reminder_before_opt_in = [
            self._entry(
                checkin_at_utc="2027-02-01T10:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
                participant_reminder_opt_in=True,
                owner_reminder_approved=True,
                reminder_sent_at_utc="2027-01-10T10:00:00Z",
            )
        ]
        with self.assertRaisesRegex(
            self.gs.GrowthSnapshotError,
            "cannot precede the participant's earliest opt-in check-in timestamp",
        ):
            self.gs.evaluate_cohorts(
                entries=reminder_before_opt_in,
                experiment_start_utc="2027-01-01T00:00:00Z",
                window_end_utc="2027-02-10T00:00:00Z",
            )

        two_rows_without_early_opt_in = [
            self._entry(
                account_login="late-optin-user",
                checkin_at_utc="2027-01-02T10:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
                participant_reminder_opt_in=False,
            ),
            self._entry(
                account_login="late-optin-user",
                checkin_at_utc="2027-01-10T12:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
                participant_reminder_opt_in=True,
                owner_reminder_approved=True,
                reminder_sent_at_utc="2027-01-09T15:00:00Z",
            ),
        ]
        with self.assertRaisesRegex(
            self.gs.GrowthSnapshotError,
            "cannot precede the participant's earliest opt-in check-in timestamp",
        ):
            self.gs.evaluate_cohorts(
                entries=two_rows_without_early_opt_in,
                experiment_start_utc="2027-01-01T00:00:00Z",
                window_end_utc="2027-01-15T00:00:00Z",
            )

    def test_evaluate_cohorts_preserves_early_valid_entry_when_post_day_90_addendum_arrives(self):
        entries = [
            self._entry(
                account_login="early-responder",
                checkin_at_utc="2027-01-03T10:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
            ),
            self._entry(
                account_login="early-responder",
                checkin_at_utc="2027-04-04T12:00:00Z",
                first_chat_at_utc="2027-01-02T10:00:00Z",
                followup_outcome="confirmed_repeat_chat",
                repeat_chat_kind="read_message",
                followup_at_utc="2027-04-04T12:00:00Z",
            ),
        ]
        summary = self.gs.evaluate_cohorts(
            entries=entries,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-04-05T00:00:00Z",
        )
        self.assertEqual(summary["first_chat_confirmed_count"], 1)
        self.assertEqual(summary["horizon_7d_plus"]["confirmed_repeat_count"], 0)
        self.assertEqual(summary["horizon_7d_plus"]["silent_count"], 1)
        self.assertEqual(summary["post_day_90_entries_excluded"], 1)

    def test_evaluate_cohorts_enforces_exact_day_90_second_boundary(self):
        # Day 90 exact second: 2027-04-01T00:00:00Z; 1 second after: 2027-04-01T00:00:01Z.
        entries = [
            self._entry(
                account_login="at-exact-cutoff",
                checkin_at_utc="2027-04-01T00:00:00Z",
                first_chat_at_utc="2027-04-01T00:00:00Z",
            ),
            self._entry(
                account_login="one-second-late",
                checkin_at_utc="2027-04-01T00:00:01Z",
                first_chat_at_utc="2027-04-01T00:00:00Z",
            ),
        ]
        summary = self.gs.evaluate_cohorts(
            entries=entries,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-04-02T00:00:00Z",
        )
        self.assertEqual(summary["first_chat_confirmed_count"], 1)
        self.assertEqual(summary["post_day_90_entries_excluded"], 1)

    def test_evaluate_cohorts_enforces_hard_day_90_cutoff_on_late_chats_and_followups(self):
        # Experiment starts 2027-01-01T00:00:00Z -> Day 90 cutoff is 2027-04-01T00:00:00Z.
        entries = [
            self._entry(
                account_login="within-window",
                checkin_at_utc="2027-01-10T00:00:00Z",
                first_chat_at_utc="2027-01-10T00:00:00Z",
                followup_outcome="confirmed_repeat_chat",
                repeat_chat_kind="sent_dm_ack",
                followup_at_utc="2027-04-05T00:00:00Z",  # Day 94 -> excluded from 90d repeat
            ),
            self._entry(
                account_login="after-day-90",
                checkin_at_utc="2027-04-02T00:00:00Z",
                first_chat_at_utc="2027-04-02T00:00:00Z",  # Day 91 -> excluded from 90d first chat
            ),
        ]
        summary = self.gs.evaluate_cohorts(
            entries=entries,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-04-10T00:00:00Z",
        )
        self.assertEqual(summary["day_90_cutoff_utc"], "2027-04-01T00:00:00Z")
        self.assertEqual(summary["elapsed_days_within_90d"], 90)
        self.assertEqual(summary["first_chat_confirmed_count"], 1)
        self.assertEqual(summary["horizon_7d_plus"]["confirmed_repeat_count"], 0)
        self.assertEqual(summary["horizon_7d_plus"]["silent_count"], 1)
        self.assertEqual(summary["post_day_90_entries_excluded"], 2)

    def test_evaluate_cohorts_anchors_day_60_observed_sessions_to_chats_known_by_day_60(self):
        # Day 60 is 2027-03-02T00:00:00Z. Five chats arriving on Day 61..63 must NOT erase the Day 60 trigger.
        late_wave = [
            self._entry(
                account_login=f"day61-user-{idx}",
                checkin_at_utc="2027-03-03T12:00:00Z",
                first_chat_at_utc="2027-03-03T12:00:00Z",
            )
            for idx in range(5)
        ]
        summary_late = self.gs.evaluate_cohorts(
            entries=late_wave,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-03-05T00:00:00Z",
        )
        self.assertEqual(summary_late["first_chat_confirmed_count"], 5)
        self.assertEqual(
            summary_late["benchmarks_90d"]["first_chat_confirmed_by_day_60_count"],
            0,
        )
        self.assertTrue(summary_late["benchmarks_90d"]["day_60_observed_sessions_recommended"])

        early_wave = [
            self._entry(
                account_login=f"day30-user-{idx}",
                checkin_at_utc="2027-01-31T12:00:00Z",
                first_chat_at_utc="2027-01-31T12:00:00Z",
            )
            for idx in range(5)
        ]
        summary_early = self.gs.evaluate_cohorts(
            entries=early_wave,
            experiment_start_utc="2027-01-01T00:00:00Z",
            window_end_utc="2027-03-05T00:00:00Z",
        )
        self.assertEqual(
            summary_early["benchmarks_90d"]["first_chat_confirmed_by_day_60_count"],
            5,
        )
        self.assertFalse(summary_early["benchmarks_90d"]["day_60_observed_sessions_recommended"])

    def test_evaluate_cohorts_rejects_confirmed_repeat_without_repeat_chat_kind_or_before_7_days(self):
        no_kind = [
            self._entry(
                followup_outcome="confirmed_repeat_chat",
                repeat_chat_kind=None,
                followup_at_utc="2027-01-10T10:00:00Z",
            )
        ]
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "repeat_chat_kind"):
            self.gs.evaluate_cohorts(
                entries=no_kind,
                experiment_start_utc="2027-01-01T00:00:00Z",
                window_end_utc="2027-01-15T00:00:00Z",
            )

        too_early = [
            self._entry(
                first_chat_at_utc="2027-01-02T10:00:00Z",
                followup_outcome="confirmed_repeat_chat",
                repeat_chat_kind="sent_dm_ack",
                followup_at_utc="2027-01-06T10:00:00Z",
            )
        ]
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "less than 7 full days"):
            self.gs.evaluate_cohorts(
                entries=too_early,
                experiment_start_utc="2027-01-01T00:00:00Z",
                window_end_utc="2027-01-15T00:00:00Z",
            )

    def test_evaluate_cohorts_requires_independent_approvals_and_max_one_reminder(self):
        missing_owner = [
            self._entry(
                participant_reminder_opt_in=True,
                owner_reminder_approved=False,
                reminder_sent_at_utc="2027-01-10T10:00:00Z",
            )
        ]
        with self.assertRaisesRegex(
            self.gs.GrowthSnapshotError,
            "independent participant opt-in and owner approval",
        ):
            self.gs.evaluate_cohorts(
                entries=missing_owner,
                experiment_start_utc="2027-01-01T00:00:00Z",
                window_end_utc="2027-01-15T00:00:00Z",
            )

        duplicate_reminders = [
            self._entry(
                account_login="same-user",
                participant_reminder_opt_in=True,
                owner_reminder_approved=True,
                reminder_sent_at_utc="2027-01-09T12:00:00Z",
            ),
            self._entry(
                account_login="SAME-USER",
                checkin_at_utc="2027-01-10T12:00:00Z",
                participant_reminder_opt_in=True,
                owner_reminder_approved=True,
                reminder_sent_at_utc="2027-01-11T12:00:00Z",
            ),
        ]
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "duplicate reminders"):
            self.gs.evaluate_cohorts(
                entries=duplicate_reminders,
                experiment_start_utc="2027-01-01T00:00:00Z",
                window_end_utc="2027-01-15T00:00:00Z",
            )

    def test_evaluate_cohorts_rejects_private_identifiers_in_entries(self):
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "mesh node ID"):
            self.gs.evaluate_cohorts(
                entries=[self._entry(adv_version="1.1.2 !aabbccdd")],
                experiment_start_utc="2027-01-01T00:00:00Z",
                window_end_utc="2027-01-15T00:00:00Z",
            )

    def test_set_discussion_link_cli_has_no_offline_flag_and_requires_owner_pin_confirmation(self):
        parser = self.gs.build_parser()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(
                [
                    "set-discussion-link",
                    "--html",
                    "docs/index.html",
                    "--discussion-url",
                    "https://github.com/anton-vinogradov/meshtastic-adv/discussions/120",
                    "--expected-title-substring",
                    "Quick check-in",
                    "--offline",
                ]
            )

        html_copy = self.root / "index.html"
        html_copy.write_text((ROOT / "docs/index.html").read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaisesRegex(self.gs.GrowthSnapshotError, "--confirm-owner-pinned"):
            self.gs.wire_live_discussion_link(
                html_path=html_copy,
                discussion_url="https://github.com/anton-vinogradov/meshtastic-adv/discussions/120",
                expected_title_substring="Quick check-in",
                owner_pinned_confirmed=False,
                http_get_html=lambda u: (
                    200,
                    u,
                    "<title>Using it on Cardputer ADV? Quick check-in · anton-vinogradov/meshtastic-adv/discussions/120</title>",
                ),
            )

    def test_wire_preserves_both_languages_and_refuses_ambiguous_feedback_links(self):
        def wire(path, number):
            return self.gs.wire_live_discussion_link(
                html_path=path,
                discussion_url=f"https://github.com/anton-vinogradov/meshtastic-adv/discussions/{number}",
                expected_title_substring="Quick check-in",
                owner_pinned_confirmed=True,
                http_get_html=lambda u: (
                    200, u, f"<title>Quick check-in · Discussion #{number}</title>"
                    f"<link href='/anton-vinogradov/meshtastic-adv/discussions/{number}'>",
                ),
            )

        for name in ("index.html", "ru.html"):
            with self.subTest(page=name), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / name
                original = (ROOT / "docs" / name).read_text()
                path.write_text(original)
                self.assertFalse(wire(path, 24)["updated"])
                self.assertTrue(wire(path, 125)["updated"])
                self.assertEqual(path.read_text(), original.replace("/discussions/24", "/discussions/125"))
                for bad in (original + original, original.replace("/discussions/24", "/other")):
                    path.write_text(bad)
                    with self.assertRaises(self.gs.GrowthSnapshotError):
                        wire(path, 125)
                    self.assertEqual(path.read_text(), bad)

    def test_worked_checkins_example_in_community_rollout_doc_evaluates_cleanly(self):
        doc_text = (ROOT / "docs/community-rollout.md").read_text(encoding="utf-8")
        json_blocks = re.findall(r"```json\n(.*?)```", doc_text, re.S)
        self.assertEqual(len(json_blocks), 1)
        entries = json.loads(json_blocks[0])
        summary = self.gs.evaluate_cohorts(
            entries=entries,
            experiment_start_utc="2027-01-10T12:00:00Z",
            window_end_utc="2027-01-24T12:00:00Z",
        )
        self.assertEqual(summary["install_only_without_chat_count"], 1)
        self.assertEqual(summary["first_chat_confirmed_count"], 2)
        self.assertEqual(
            summary["horizon_7d_plus"],
            {
                "eligible_cohort_count": 2,
                "confirmed_repeat_count": 1,
                "explicit_drop_count": 0,
                "silent_count": 1,
            },
        )
        self.assertEqual(summary["total_opt_in_reminders_sent"], 0)


if __name__ == "__main__":
    unittest.main()
