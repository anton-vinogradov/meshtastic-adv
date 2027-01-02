# Meshtastic ADV project rules

## Shipping a stable release

The release owner tracks each tag through the [publication checklist](docs/catalog-maintenance.md). Record the tag, commit, Actions run and attempt, merged SHA-256, UTC check time, public links and a separate result for each channel. Keep private evidence outside Git. Distinguish **released**, **submitted for moderation** and **verified in both catalogs** in every handoff.

1. Use the tag workflow. Require passing host checks, both firmware builds and the exact tag's hardware tests. Preserve device identity, settings and filesystem. Never move a tag, substitute a local build, interrupt recovery or rerun hardware to fix a publication failure.
2. Check classic M5Burner, GitHub Pages in English and Russian (current installer, version archive and media), then GitHub Releases (public Latest, notes and all five assets). Check hashes against the same run. Stop on any mismatch and follow the recovery instructions.
3. For each new stable Latest, check the existing WebBurner card `1897200000000001593` and submit the released merged image once if missing. Track the moderation outcome for each pending version. After a timeout, inspect the version list before any retry.
4. Verify the public WebBurner download and LauncherHub feed and file independently. Keep any stale-version notice accurate in both READMEs and both installer pages until both storefronts serve the current version and match the released bytes. Record the evidence and any remaining follow-up.
5. Check the pinned [installation discussion](https://github.com/anton-vinogradov/meshtastic-adv/discussions/24) and relevant issues. Where the owner authorized a reply, reread the thread, mention the requester once, link the verified release and explain what changed and what was tested. Avoid duplicate replies or automatic closure. For an issue about a particular catalog, wait for that catalog to be verified.

Prereleases stay on GitHub and never replace stable downloads. Historical repairs must preserve the newer Latest. External announcements, directory submissions, shared listing edits and device tests require their own scope. Follow the [community plan](docs/community-rollout.md) before outreach. Do not send mesh messages, enable telemetry or publish device data as part of distribution.
