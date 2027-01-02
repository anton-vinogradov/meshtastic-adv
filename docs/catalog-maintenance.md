# Stable release publication checklist

Use this checklist for each new stable **GitHub Latest**. The build summary and the recovery workflow point here. The release owner records the result of each check with the tag, UTC time, run URL, attempt, commit and merged SHA-256. A public release can still have outstanding catalog work.

## 1. Confirm the release and the two automatic destinations

| Destination | Required evidence |
| --- | --- |
| [GitHub Releases](https://github.com/anton-vinogradov/meshtastic-adv/releases/latest) | Public stable Latest, correct notes, exact factory image, font, merged image, hero GIF and demo GIF. |
| [Web installer](https://anton-vinogradov.github.io/meshtastic-adv/) and [Russian installer](https://anton-vinogradov.github.io/meshtastic-adv/ru.html) | Both show the same current tag. Verify the version picker, archived factory image and font, `docs/manifest.json`, `?sha256=` links, hero and demo. Check the repository Website link too. |
| Classic M5Burner | The existing card `78f98d6ec06fe700fa9edced6434a3f0` offers this stable version with a pixel match against the reviewed 1000 × 1000 cover and a byte-identical merged image. |

Review the successful tag run or its verified recovery. Inspect the results of `verify_github_release.py`, `verify_web_publish.py` and `m5burner_publish.py`. The workflow verifies the draft, updates classic M5Burner and the site, then makes the verified GitHub release Latest. If any step failed, see section 6.

## 2. Prepare the public upload

Run the following blocks in order from a clean, current `main` checkout. Use Bash, GitHub CLI, jq and a Python environment with the pinned release dependencies. Use the tag recorded in the release handoff. Stop if a newer version has replaced it.

```sh
set -euo pipefail
umask 077
REPO=anton-vinogradov/meshtastic-adv
TAG=$(gh api "repos/$REPO/releases/latest" --jq .tag_name)
python3 scripts/release_tag.py "$TAG" | grep -qx prerelease=false
git fetch --tags origin main:refs/remotes/origin/main
test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)"
git diff --quiet HEAD -- docs
git merge-base --is-ancestor "$TAG" HEAD
gh api "repos/$REPO" --jq .homepage
gh release view "$TAG" --repo "$REPO" --json url,tagName,assets --jq '{url,tagName,files:[.assets[].name]}'
```

New runs also save `release-catalog-bundle` before the first catalog write. Its manifest binds the merged image, cover and listing to the tag, commit and run. Use the installed cover on the corresponding `main` commit. The tag itself can still contain the previous cover because CI generates the new one after HIL.

```sh
STAGE_DIR=$(mktemp -d)
BIN="$STAGE_DIR/meshtastic-adv-cardputer-adv-merged.bin"
COVER=docs/img/m5burner-cover.png
LISTING="$STAGE_DIR/m5burner-card.txt"
git show "$TAG:docs/m5burner-card.txt" > "$LISTING"
python3 scripts/verify_catalog_release.py prepare-published \
  --tag "$TAG" --listing "$LISTING" --output-dir "$STAGE_DIR"
shasum -a 256 "$BIN" "$COVER"
```

Compare the output with the release evidence, including the cover. Use the merged image, which contains the font. Never upload the factory image alone. To recheck the classic catalog without writing anything, run

```sh
python3 scripts/m5burner_publish.py --verify-existing-latest-only \
  --version "${TAG#v}" --bin "$BIN" --cover "$COVER" --listing "$LISTING"
```

## 3. Submit the version once and follow moderation

Open [WebBurner version history](https://burner.m5stack.com/developer/firmware/1897200000000001593/versions) as the existing author. Select **Meshtastic ADV — Cardputer keyboard client**, card `1897200000000001593`, category `cardputer-adv`. Check the version history first.

- **Missing** — add `${TAG#v}` once with the exact merged file, the matching version notes and the reviewed cover if requested. Leave the project name and shared description intact. An authorized description edit uses only the body after the `---` separator in [the listing](m5burner-card.txt). It affects older versions too.
- **Pending** — record the version and time. Recheck the owner list and both public destinations every six hours using the existing monitor. Keep one entry per pending version. After an upload timeout, refresh and check the owner list before considering another submission.
- **Approved** — perform section 4. An older version approved later can change which version appears first. Check again after each decision.
- **Rejected or missing after an error** — save the reason privately, check the existing card and resolve the specific problem before retrying. Do not create a second card or delete other versions.

## 4. Verify WebBurner and LauncherHub separately

Open [public WebBurner search](https://burner.m5stack.com/firmwares?keyword=Meshtastic+ADV) outside the author dashboard. Confirm a single matching card, the **displayed latest version**, title, description and cover. Download its public binary to a new file. Never copy or link the GitHub asset into the download path. Set `PUBLIC_BIN` to the actual browser download.

```sh
read -r -p "Path to the public WebBurner download: " PUBLIC_BIN
test -f "$PUBLIC_BIN"
cmp "$BIN" "$PUBLIC_BIN"
```

Only set these confirmations after observing each property. If a separate original cover download is available, replace `--cover-confirmed` with `--downloaded-cover "$PUBLIC_COVER"`. This creates a timestamped record of a human observation.

```sh
python3 scripts/verify_catalog_release.py record-webburner \
  --version "${TAG#v}" --fid 1897200000000001593 \
  --downloaded-bin "$PUBLIC_BIN" --expected-bin "$BIN" \
  --listing "$LISTING" --cover "$COVER" --single-card-confirmed \
  --latest-version-confirmed --listing-confirmed --cover-confirmed \
  --output "$STAGE_DIR/webburner-evidence.json"
```

Check the receipt, the actual WebBurner file and the live LauncherHub listing, display order, cover and binary. The receipt expires after 24 hours. If it expires, repeat the public check with a fresh download.

```sh
test "$(gh api "repos/$REPO/releases/latest" --jq .tag_name)" = "$TAG"
python3 scripts/verify_catalog_release.py verify \
  --version "${TAG#v}" --bin "$BIN" --listing "$LISTING" --cover "$COVER" \
  --webburner-evidence "$STAGE_DIR/webburner-evidence.json" \
  --webburner-downloaded-bin "$PUBLIC_BIN"
```

For a repeatable read-only check on GitHub, dispatch the following workflow on `main`. Its input is visible to repository operators. Supply only the generated public receipt. Never include a path, account data, cookies, credentials or private logs.

```sh
gh workflow run verify-catalogs.yml --ref main --repo "$REPO" \
  -f tag="$TAG" \
  -f webburner_evidence_json="$(jq -c . "$STAGE_DIR/webburner-evidence.json")"
```

Inspect the completed run and record its URL. Dispatch alone proves nothing. CI rechecks the WebBurner receipt and downloads the LauncherHub binary. The original WebBurner observation remains manual. Neither path tests an actual M5Launcher installation.

## 5. Finish the handoff

Keep separate entries for classic M5Burner, GitHub, Pages, WebBurner moderation, public WebBurner and LauncherHub. If a catalog lags, point readers to the current installer and keep the warning accurate. Once **both** checks pass for the current Latest, update `README.md`, `README.ru.md`, `docs/index.html`, `docs/ru.html` and the matching expectations in `tests/python/test_check_docs.py` together. Preserve installation and backup guidance. Recheck the live pages after deployment.

```sh
python3 scripts/check-docs.py
python3 scripts/check-installer.py docs
python3 scripts/verify.py --quick --artifacts hil-artifacts/post-release
```

Follow [the project rules](../AGENTS.md) for issue replies and the existing [pinned discussion](https://github.com/anton-vinogradov/meshtastic-adv/discussions/24). Record links to authorized replies, unresolved issues and the next check. Stop tracking a version only after its outcome is recorded. Keep the monitor active for any other pending versions.

## 6. Recover a failed distribution

- A failed build, HIL or incomplete recovery blocks publication. Preserve the recovery vault and the hardware job. Never improvise a replacement build or flash.
- For a failed publishing job after green host, firmware and HIL jobs, inspect the exact tag, commit, failed run, attempt and artifact IDs. Use [repair-m5burner.yml](../.github/workflows/repair-m5burner.yml) only for a classic catalog failure. Use `cover_only` only for a verified previous-cover mismatch. Then use [finish-release.yml](../.github/workflows/finish-release.yml) from `main` with the same `tag` and `source_run_id`. Both workflows require intact evidence including the staged bundle. Stop for review if artifacts expired, are ambiguous or predate the bundle.
- If the release is already public and only moderation or catalog sync remains, follow sections 3–5. Do not rerun HIL, move the tag, publish a new release, or run a repair workflow for a moderation delay.
