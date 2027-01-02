# M5Launcher 3.1.0 Blank-Spare-Device Bench Protocol

> **Execution status:** This document defines the reproducible physical bench
> procedure for `M5Launcher 3.1.0` on an owner-selected blank spare
> `M5Stack Cardputer ADV`. **No physical `M5Launcher 3.1.0` bench run is claimed
> by the presence of this file.** Claims about launcher behavior in
> ([README.md](../README.md#install), [README.ru.md](../README.ru.md#установка),
> [docs/index.html](../docs/index.html#other-title) and [docs/ru.html](../docs/ru.html#other-title)) must only be updated
> after a real bench receipt passes
> `python3 scripts/verify_m5launcher_bench.py verify`.

## 1. Reader's task and technical boundaries

This procedure tests both official `M5Launcher 3.1.0` installation paths on a
blank spare `M5Stack Cardputer ADV` starting from official **`M5Launcher 3.1.0`**
(`Launcher-m5stack-cardputer.bin`, `1,386,928` bytes, SHA-256
`5f3f74c8db15e83af428aaed6e51bfe7d7d2b11f555838293a4e13e18fecb25a`):

1. **Test A — MicroSD `Install`** using `meshtastic-adv-cardputer-adv-merged.bin`
   (`SD -> meshtastic-adv-cardputer-adv-merged.bin -> Install`, recorded as
   `menu_action: "sd_install"`).
2. **Test B — Online Wi-Fi OTA catalog `Install`** from `M5Launcher 3.1.0`
   (`menu_action: "ota_launcherhub_install"`) after `WebBurner` and
   `LauncherHub` publicly serve the target stable release (never stale `0.4.36`).

Why strict rules apply at each step:

- **Blank spare device only:** `scripts/backup-node.sh` rejects partial key-only
  dumps (`PARTIAL`, exit `1`), and even a full `OK` config export (`exit 0`)
  **does not save** the flash partition table, `M5Launcher`, neighbouring
  launcher apps, non-Meshtastic NVS keys, or internal LittleFS chat history.
  Never run this destructive flash bench on any device that holds user data or a
  mesh identity.
- **No disturbance to other nodes or processes:** run on an explicitly chosen
  blank spare Cardputer ADV and dedicated clean FAT32 microSD card. Never
  unplug, reset, or query other attached USB nodes, `meshtastic-zoo`, or lab
  processes, and never execute `meshtastic` CLI commands or any mesh, admin, or
  chat writes.
- **Passive USB descriptor check before opening any port:** opening an ESP32-S3
  serial port with `esptool` toggles reset lines, so a typo in `SPARE_PORT`
  would reset a neighbouring node if `flash-id` ran first.
  `scripts/verify_m5launcher_bench.py assert-spare-device` inspects OS USB
  descriptors (`VID=0x303A`, `PID=0x1001`, full 6-byte USB serial MAC) **before**
  opening any port, then parses `esptool 5.3.1` `flash-id` (`Chip type:`,
  `MAC:`, and `Detected flash size: 8MB`).
- **Sub-GHz LoRa silence vs 2.4 GHz Wi-Fi OTA:** while powered off before the
  bench, **physically remove `Cap LoRa-1262` for the entire bench** and keep
  Meshtastic `Region` at `UNSET` so zero sub-GHz LoRa transmissions can occur.
  Test B uses 2.4 GHz Wi-Fi during `M5Launcher 3.1.0` OTA download (and
  ESP32-S3 BLE advertising runs when Wi-Fi is off).
- **Auto-reboot and `Enter` boot-window key in `M5Launcher 3.1.0`:** in
  `bmorcelli/Launcher` `3.1.0` (`src/sd_functions.cpp:985-992` and
  `src/onlineLauncher.cpp:659-667`), finishing an SD or OTA install triggers an
  automatic `ESP.restart()`. On `m5stack-cardputer` (`src/main.cpp:407-445` and
  `boards/m5stack-cardputer/interface.cpp:235,349`), ordinary power-on waits
  briefly for **`Enter`** during the `M5Launcher` splash window and then calls
  `launcherBootCurrentApp()`. Test **both** hands-off cold boot and active
  **`Enter`** menu entry during the boot splash window, and inspect the live
  flash layout via read-only `esptool` dumps before claiming whether
  `M5Launcher` was preserved or replaced.
- **Partition-table-resolved `AUF2` readback vs visible glyph rendering:**
  `AdvFont.cpp` looks up the `data` partition labeled `font`, checks only the
  4-byte `AUF1`/`AUF2` header, and `AdvUI.cpp` collapses every unmapped error
  state into `Settings -> Device -> Font: not installed` (while the **Tab**
  emoji palette always renders from compiled-in `EmotesData.cpp` XBM bitmaps).
  In `Meshtastic ADV`'s own merged image (`partitions-advui.csv`), `data/font`
  starts at `0x340000`, whereas an `M5Launcher` install may keep a different
  layout. Always read the complete `0xc00`-byte live partition table at `0x8000`
  first, validate its bounds, alignment, terminator, and non-overlapping ranges
  with `inspect-partitions`, and read `2,264,068` bytes from the resolved
  `data/font` offset to compare against `docs/unifont.bin` (SHA-256
  `8b01cfee4f3ce422942f6db33634fb44885eddb570d3a923b5107823e7277ffa`). Visible
  non-built-in glyph rendering remains a separate observation
  (`unverified_no_writes` on a write-free bench).

## 2. Preparation and exclusive bench workspace

1. Power off the blank spare `M5Stack Cardputer ADV`, **physically detach any
   `Cap LoRa-1262`**, and keep it detached for the entire bench.
2. Prepare a dedicated empty FAT32 microSD card and keep all local dumps and
   `receipt.json` strictly under gitignored `hil-artifacts/m5launcher-bench/`.
3. Set your private local shell variables in the terminal (`SPARE_PORT` and full
   6-byte `SPARE_MAC` stay only in shell memory and are never written to files):

```sh
SPARE_PORT="/dev/cu.usbmodemXXXX"
SPARE_MAC="aa:bb:cc:dd:ee:ff"
LAUNCHER_BIN="/path/to/Launcher-m5stack-cardputer.bin"
LAUNCHER_SHA256="5f3f74c8db15e83af428aaed6e51bfe7d7d2b11f555838293a4e13e18fecb25a"
TAG="v1.2.0"
MERGED_SHA256="905745b17a58a115b5cb540676fd6b4300650166d1dd65ca2bd04670d912c1af"
UNIFONT_SHA256="8b01cfee4f3ce422942f6db33634fb44885eddb570d3a923b5107823e7277ffa"
BENCH_ROOT="hil-artifacts/m5launcher-bench/$(date -u +%Y%m%dT%H%M%SZ)"
```

4. Run the atomic preparation subshell `( set -eu; ... )` so any failed checksum,
   existing directory, or device-identity mismatch aborts immediately before any
   later command runs:

```sh
(
  set -eu
  umask 077
  mkdir -p hil-artifacts/m5launcher-bench
  mkdir "$BENCH_ROOT"
  test "$(wc -c < "$LAUNCHER_BIN" | tr -d ' ')" = "1386928"
  test "$(shasum -a 256 "$LAUNCHER_BIN" | awk '{print $1}')" = "$LAUNCHER_SHA256"
  test "$(wc -c < docs/unifont.bin | tr -d ' ')" = "2264068"
  test "$(shasum -a 256 docs/unifont.bin | awk '{print $1}')" = "$UNIFONT_SHA256"
  python3 scripts/verify_m5launcher_bench.py assert-spare-device \
    --port "$SPARE_PORT" \
    --expected-mac "$SPARE_MAC"
  python3 scripts/verify_catalog_release.py prepare-published \
    --tag "$TAG" \
    --expected-sha256 "$MERGED_SHA256" \
    --listing docs/m5burner-card.txt \
    --output-dir "$BENCH_ROOT/staged-release"
  python3 scripts/verify_m5launcher_bench.py init-receipt \
    --output "$BENCH_ROOT/receipt.json" \
    --adv-version "${TAG#v}" \
    --merged-sha256 "$MERGED_SHA256"
)
```

## 3. Shared clean `M5Launcher 3.1.0` baseline (run after setting `ATTEMPT_NAME`)

Run this shared baseline subshell after setting `ATTEMPT_NAME="attempt-sd"` in
section 4, and **again from scratch** after setting `ATTEMPT_NAME="attempt-ota"`
in section 5, with the microSD card physically removed from the spare Cardputer
ADV. Do **not** hardcode `ATTEMPT_NAME` inside this block. Creating
`"$BENCH_ROOT/$ATTEMPT_NAME"` exclusively via `mkdir` **before** `erase-flash`
ensures a reused attempt directory stops immediately before touching flash, and
`set -eu` prevents `write-flash` from running if `erase-flash` or either
identity check fails:

```sh
(
  set -eu
  umask 077
  case "${ATTEMPT_NAME:-}" in
    attempt-sd|attempt-ota) ;;
    *) echo "ATTEMPT_NAME must be attempt-sd or attempt-ota" >&2; exit 1 ;;
  esac
  mkdir "$BENCH_ROOT/$ATTEMPT_NAME"
  python3 scripts/verify_m5launcher_bench.py assert-spare-device \
    --port "$SPARE_PORT" \
    --expected-mac "$SPARE_MAC"
  esptool --chip esp32s3 --port "$SPARE_PORT" erase-flash
  python3 scripts/verify_m5launcher_bench.py assert-spare-device \
    --port "$SPARE_PORT" \
    --expected-mac "$SPARE_MAC"
  esptool --chip esp32s3 --port "$SPARE_PORT" write-flash 0x0 "$LAUNCHER_BIN"
)
```

Power-cycle the blank spare Cardputer ADV and confirm `M5Launcher` boots and
shows **`3.1.0`** on screen.

## 4. Test A — MicroSD `Install` (`ATTEMPT_NAME="attempt-sd"`)

1. Select the SD attempt name once for Test A and run section 3 with the microSD
   card removed:

```sh
ATTEMPT_NAME="attempt-sd"
```

2. Stage `meshtastic-adv-cardputer-adv-merged.bin` onto the clean FAT32 microSD
   card inside a fail-closed `( set -eu; ... )` subshell that verifies neither
   `/unifont.bin` nor `/meshtastic-adv` exists on the card and confirms the
   flushed SD copy's SHA-256 matches `"$MERGED_SHA256"`:

```sh
SD_MOUNT="/Volumes/BENCH_SD"
(
  set -eu
  test -d "$SD_MOUNT"
  test ! -e "$SD_MOUNT/unifont.bin"
  test ! -e "$SD_MOUNT/meshtastic-adv"
  cp "$BENCH_ROOT/staged-release/meshtastic-adv-cardputer-adv-merged.bin" \
    "$SD_MOUNT/meshtastic-adv-cardputer-adv-merged.bin"
  sync
  test "$(shasum -a 256 "$SD_MOUNT/meshtastic-adv-cardputer-adv-merged.bin" | awk '{print $1}')" = "$MERGED_SHA256"
)
```

3. Safely eject the microSD card from the computer, insert it into the spare
   Cardputer ADV running `M5Launcher 3.1.0`, open **`SD`** ->
   **`meshtastic-adv-cardputer-adv-merged.bin`** -> **`Install`** (recorded in
   `attempts.sd.menu_action` as `"sd_install"`), and let flash writing finish
   completely — **never cut power while writing is in progress**.
4. **Catch the automatic post-install reboot before `Meshtastic ADV` starts:**
   - When `Install` completes, `M5Launcher 3.1.0` automatically calls
     `ESP.restart()`.
   - Hold or press **`Enter`** during the initial `M5Launcher 3.1.0` boot splash
     window so the device stops inside the `M5Launcher 3.1.0` menu before
     `Meshtastic ADV` boots, then switch hardware power **OFF** and remove the
     microSD card (`attempts.sd.sd_card_removed_before_adv_boot = true`).
   - If `Meshtastic ADV` already started booting with the microSD card still
     inserted, **do not** set `sd_card_removed_before_adv_boot` to `true`:
     record `false`. If `M5Launcher 3.1.0` is still enterable via **`Enter`**
     (you simply missed the reboot window), start a fresh `BENCH_ROOT` and
     repeat Test A cleanly from section 3. Only if `Install` overwrote `0x0` so
     no `M5Launcher` splash exists on reboot (`launcher_menu_entry_on_boot = "not_enterable"`
     and `full_0x0_header_matches_merged = true`), switch power **OFF**, remove
     the microSD card before running section 6, and keep
     `sd_card_removed_before_adv_boot = false`.
5. With `ATTEMPT_NAME` still set to `"attempt-sd"` and the **microSD card
   removed**, run section 6.

## 5. Test B — Online Wi-Fi OTA catalog `Install` (`ATTEMPT_NAME="attempt-ota"`)

1. **Pre-flight catalog gate (mandatory before Test B):** confirm both
   `WebBurner` and `LauncherHub` (`fid = 1897200000000001593`,
   `category = cardputer-adv`, `install.format = merged`) serve `"${TAG#v}"`
   (never stale `0.4.36`) by completing section 4 of
   [docs/catalog-maintenance.md](../docs/catalog-maintenance.md#4-verify-webburner-and-launcherhub-separately)
   (`scripts/verify_catalog_release.py verify` must exit `0`).
2. Select the OTA attempt name once for Test B and run section 3 from scratch so
   Test B creates `"$BENCH_ROOT/attempt-ota"` exclusively and reflashes clean
   `M5Launcher 3.1.0` at `0x0`:

```sh
ATTEMPT_NAME="attempt-ota"
```

3. Keep the microSD card removed (or, if `M5Launcher 3.1.0` requires an empty
   FAT32 card for temporary OTA staging, verify `( set -eu; test ! -e "$SD_MOUNT/unifont.bin"; test ! -e "$SD_MOUNT/meshtastic-adv" )`
   first; when OTA writing finishes and auto-reboots, hold **`Enter`** during the
   `M5Launcher 3.1.0` splash window to stop in the `M5Launcher` menu, switch
   power **OFF**, and remove the microSD card before `Meshtastic ADV` boots so
   `attempts.ota.sd_card_removed_before_adv_boot = true`).
4. In `M5Launcher 3.1.0`, connect to Wi-Fi, open the online OTA catalog
   (`cardputer-adv` -> `Meshtastic ADV — Cardputer keyboard client`), record the
   displayed version in `attempts.ota.catalog_displayed_version` (must equal
   `"${TAG#v}"`), run **`Install`** (`menu_action: "ota_launcherhub_install"`),
   ensure the **microSD card is removed**, and run section 6 with `ATTEMPT_NAME`
   still set to `"attempt-ota"`.

## 6. Mandatory post-install and cold-reboot checks (`microSD` removed, zero writes)

Execute every check below identically for Test A (`ATTEMPT_NAME="attempt-sd"`)
and Test B (`ATTEMPT_NAME="attempt-ota"`) with **Cap LoRa-1262 detached**,
**microSD card removed**, and **zero `meshtastic` CLI commands**:

1. **First-boot `Region` onboarding and warm UI check:**
   - Power on. On a fresh `UNSET` install, right after the splash screen
     `Meshtastic ADV` opens the **`Region` picker** (`AdvUI.cpp` first-boot
     onboarding — normal behaviour, **not** a boot failure).
   - Press **`ESC` once** to dismiss the `Region` picker without selecting a
     region: `Meshtastic ADV` transitions into **`Settings`** while keeping
     `Settings -> LoRa -> Region` equal to **`UNSET`**.
   - Open `Settings -> LoRa` and confirm `Region` displays **`UNSET`**.
   - Open `Settings -> About` and record the exact version string shown in
     `about_version_before_cold_reboot` (must equal `"${TAG#v}"`).
   - Open `Settings -> Device` and record the **exact literal string** shown on
     the `Font` row in `font_ui_before_cold_reboot` (`flash` or `not installed`).
   - Toggle `Settings -> Device -> Names` from **`Long`** to **`Short`** (to test
     LittleFS UI preference persistence across cold power-off), press `ESC` out
     to `Chats`, verify `Tab` (`Chats` <-> `Nodes`), search typing, and `Fn+H`
     (`RU keys 1/2` and `2/2`), and record `keyboard_ok_before_cold_reboot`.
2. **Hands-off cold power-cycle check:**
   - Unplug USB-C, switch the hardware power switch **OFF** for 5 seconds, then
     switch it **ON** without touching any keys.
   - Record `ordinary_cold_boot_target`:
     - `meshtastic_adv` if `Meshtastic ADV` boots directly (this alone does
       **not** prove `M5Launcher` was erased, because `M5Launcher 3.1.0`
       auto-boots the current app via `launcherBootCurrentApp()` after its splash
       timeout);
     - `m5launcher_menu` if the device stops in the `M5Launcher` menu;
     - `boot_failed` if the device loops, hangs, or fails to boot.
   - If `Meshtastic ADV` boots (directly or after launching from `M5Launcher`),
     press `ESC` past the `Region` prompt (`Region` remains **`UNSET`**), and
     record:
     - `about_version_after_cold_reboot` (`Settings -> About`);
     - `font_ui_after_cold_reboot` (exact literal `Settings -> Device -> Font`
       string after cold start);
     - `keyboard_ok_after_cold_reboot` (`Tab`, typing, `Fn+H`, `ESC` — checked
       independently even when `Font` is `not installed`);
     - `littlefs_pref_persisted_across_cold_reboot` (`Settings -> Device -> Names`
       still displays **`Short`**).
3. **Separate cold-boot `M5Launcher 3.1.0` menu-entry check (`Enter` key):**
   - Switch power **OFF** for 5 seconds, switch power **ON**, and actively hold
     or press **`Enter`** during the initial `M5Launcher 3.1.0` boot splash
     window (`src/main.cpp:407-445`).
   - Record `launcher_menu_entry_on_boot` (`"not_tested"` is rejected for an
     executed attempt):
     - `entered_m5launcher_3_1_0` if `M5Launcher 3.1.0` opens its menu (proves
       `M5Launcher` is **preserved** even if step 2 booted `Meshtastic ADV`
       directly);
     - `not_enterable` if pressing **`Enter`** during power-on shows no
       `M5Launcher` splash or menu.
4. **Read-only live partition-table inspection first, then `AUF2` and safe header slices:**
   - Connect USB-C to the spare Cardputer ADV and read **only** the `0xc00`-byte
     partition table at `0x8000` into `"$BENCH_ROOT/$ATTEMPT_NAME"` first (never
     hardcoding `attempt-sd`), validating its terminator, bounds, alignment, and
     non-overlapping layout before reading any other flash range:

```sh
(
  set -eu
  umask 077
  case "${ATTEMPT_NAME:-}" in
    attempt-sd|attempt-ota) ;;
    *) echo "ATTEMPT_NAME must be attempt-sd or attempt-ota" >&2; exit 1 ;;
  esac
  ATTEMPT_DIR="$BENCH_ROOT/$ATTEMPT_NAME"
  test -d "$ATTEMPT_DIR"
  test ! -e "$ATTEMPT_DIR/partition-table.bin"
  python3 scripts/verify_m5launcher_bench.py assert-spare-device \
    --port "$SPARE_PORT" \
    --expected-mac "$SPARE_MAC"
  esptool --chip esp32s3 --port "$SPARE_PORT" \
    read-flash 0x8000 0xc00 "$ATTEMPT_DIR/partition-table.bin"
  python3 scripts/verify_m5launcher_bench.py inspect-partitions \
    --partition-table "$ATTEMPT_DIR/partition-table.bin" \
    > "$ATTEMPT_DIR/partitions.json"
  shasum -a 256 "$ATTEMPT_DIR/partition-table.bin"
)
```

   - Inspect `"$BENCH_ROOT/$ATTEMPT_NAME/partitions.json"` (never read a
     hardcoded `0x340000` on an unknown partition layout):
     - If `.font_partition.present == false`: record
       `"font_partition_readback_status": "absent_from_partition_table"` and set
       `font_partition_offset`, `font_partition_size`, and
       `font_partition_readback_sha256` to `null`.
     - If `.font_partition.present == true` and `.font_partition.supports_auf2 == false`:
       record `"font_partition_readback_status": "partition_too_small"` with
       `.font_partition.offset_hex` and `.font_partition.size`, and set
       `font_partition_readback_sha256` to `null`.
     - If `.font_partition.supports_auf2 == true`: read back **exact `2,264,068`
       bytes** from `.font_partition.offset_hex` and compare its SHA-256 against
       `docs/unifont.bin` (`$UNIFONT_SHA256`):

```sh
(
  set -eu
  umask 077
  ATTEMPT_DIR="$BENCH_ROOT/$ATTEMPT_NAME"
  test "$(jq -r .font_partition.supports_auf2 "$ATTEMPT_DIR/partitions.json")" = "true"
  FONT_OFFSET="$(jq -r .font_partition.offset_hex "$ATTEMPT_DIR/partitions.json")"
  test ! -e "$ATTEMPT_DIR/font-readback.bin"
  python3 scripts/verify_m5launcher_bench.py assert-spare-device \
    --port "$SPARE_PORT" \
    --expected-mac "$SPARE_MAC"
  esptool --chip esp32s3 --port "$SPARE_PORT" \
    read-flash "$FONT_OFFSET" 2264068 "$ATTEMPT_DIR/font-readback.bin"
  shasum -a 256 "$ATTEMPT_DIR/font-readback.bin"
)
```

       Record `"verified_auf2_sha256"` if the digest equals
       `8b01cfee4f3ce422942f6db33634fb44885eddb570d3a923b5107823e7277ffa`, or
       `"sha256_mismatch"` with the observed 64-hex digest if any byte differs.
   - If `launcher_menu_entry_on_boot` was `not_enterable`, prove full `0x0`
     overwrite by reading **only** the two NVS-free slices `0x0..0x9000`
     (bootloader + partition table, stopping before `0x9000` NVS) and
     `0x10000..0x20000` (`app0` header, only after confirming
     `.safe_for_0x10000_app_header_slice == true` in `partitions.json`):

```sh
(
  set -eu
  umask 077
  ATTEMPT_DIR="$BENCH_ROOT/$ATTEMPT_NAME"
  test "$(jq -r .safe_for_0x10000_app_header_slice "$ATTEMPT_DIR/partitions.json")" = "true"
  test ! -e "$ATTEMPT_DIR/flash-0x0-0x9000.bin"
  test ! -e "$ATTEMPT_DIR/flash-0x10000-0x20000.bin"
  python3 scripts/verify_m5launcher_bench.py assert-spare-device \
    --port "$SPARE_PORT" \
    --expected-mac "$SPARE_MAC"
  esptool --chip esp32s3 --port "$SPARE_PORT" \
    read-flash 0x0 0x9000 "$ATTEMPT_DIR/flash-0x0-0x9000.bin"
  python3 scripts/verify_m5launcher_bench.py assert-spare-device \
    --port "$SPARE_PORT" \
    --expected-mac "$SPARE_MAC"
  esptool --chip esp32s3 --port "$SPARE_PORT" \
    read-flash 0x10000 0x10000 "$ATTEMPT_DIR/flash-0x10000-0x20000.bin"
  python3 - "$BENCH_ROOT/staged-release/meshtastic-adv-cardputer-adv-merged.bin" \
    "$ATTEMPT_DIR/flash-0x0-0x9000.bin" \
    "$ATTEMPT_DIR/flash-0x10000-0x20000.bin" <<'PY'
import pathlib, sys
merged = pathlib.Path(sys.argv[1]).read_bytes()
low = pathlib.Path(sys.argv[2]).read_bytes()
app_hdr = pathlib.Path(sys.argv[3]).read_bytes()
matches = (low == merged[:0x9000]) and (app_hdr == merged[0x10000:0x20000])
print(f"full_0x0_header_matches_merged={str(matches).lower()}")
PY
)
```

## 7. Populate `receipt.json`, validate against live dumps, and map verdicts

Keep `"$BENCH_ROOT/receipt.json"` and all binary dumps strictly local in
gitignored `hil-artifacts/m5launcher-bench/` (never paste serial device paths,
MAC addresses, node IDs, or private endpoints; publish only the verified
`verdict` and `launcher_status` conclusions).

1. **Populate `"$BENCH_ROOT/receipt.json"` generated by `init-receipt`:**
   - **Root fields:**
     - `bench_status`: change from `"template_not_executed"` to
       `"executed_on_blank_spare_device"` only after the physical bench run completes.
     - `recorded_at_utc`: UTC completion timestamp in `"YYYY-MM-DDTHH:MM:SSZ"`
       format (`date -u +%Y-%m-%dT%H:%M:%SZ`).
     - Safety guard booleans (`other_nodes_and_processes_untouched`,
       `lora_cap_physically_removed_before_power`,
       `mac_chip_8mb_verified_before_every_esptool_command`,
       `zero_meshtastic_cli_or_admin_writes`,
       `separate_attempt_directories_without_overwrite`): set each to `true`
       only when observed throughout the bench.
   - **Each executed attempt (`attempts.sd` and `attempts.ota`):**
     - `attempt_state`: set to `"executed"` only after completing section 6 for
       that path (leave `"not_executed"` or `"incomplete"` if not completed).
     - Pre-flight & SD booleans: set
       `clean_launcher_baseline_flashed_before_attempt`,
       `launcher_version_confirmed_on_screen`, `sd_clean_fat32_verified`,
       `sd_unifont_bin_absent`, and `sd_meshtastic_adv_profile_absent` to `true`
       (plus `sd_staged_merged_sha256_verified: true` on `sd`, or
       `catalog_verified_before_ota: true` and
       `catalog_displayed_version: "<X.Y.Z>"` on `ota`).
     - `menu_action`: `"sd_install"` for `attempts.sd`;
       `"ota_launcherhub_install"` for `attempts.ota`.
     - `install_completed` and `sd_card_removed_before_adv_boot`: booleans per
       sections 4 and 5 (`sd_card_removed_before_adv_boot` must be `true`
       whenever `M5Launcher 3.1.0` remained enterable via **`Enter`**).
     - Warm-boot fields: if `boots_into_adv_ui` is `true`, set
       `first_boot_region_picker_escaped_unset: true`,
       `about_version_before_cold_reboot: "<X.Y.Z>"`,
       `keyboard_ok_before_cold_reboot: true|false`, and
       `font_ui_before_cold_reboot: "flash"|"not installed"`. If
       `boots_into_adv_ui` is `false`, all four fields **must be `null`**.
     - Cold-boot & **`Enter`** menu fields: set `ordinary_cold_boot_target`
       (`"meshtastic_adv"`, `"m5launcher_menu"`, or `"boot_failed"`),
       `launcher_menu_entry_on_boot` (`"entered_m5launcher_3_1_0"` or
       `"not_enterable"` — never `"not_tested"` on an executed attempt), and
       `cold_power_cycle_boots_adv` (`true|false`). If
       `cold_power_cycle_boots_adv` is `true`, set
       `about_version_after_cold_reboot: "<X.Y.Z>"`,
       `keyboard_ok_after_cold_reboot: true|false`,
       `font_ui_after_cold_reboot: "flash"|"not installed"`, and
       `littlefs_pref_persisted_across_cold_reboot: true|false`; if `false`, all
       four fields **must be `null`**.
     - Flash readback fields: set `partition_table_sha256` to the 64-hex SHA-256
       of `"$ATTEMPT_DIR/partition-table.bin"`, set
       `full_0x0_header_matches_merged` to `true`/`false` (or `null` when
       `entered_m5launcher_3_1_0` made the `0x0` overwrite check unnecessary),
       and set `font_partition_readback_status` + `font_partition_offset` +
       `font_partition_size` + `font_partition_readback_sha256` per section 6.4
       (`offset`, `size`, and `sha256` **must be `null`** for
       `"absent_from_partition_table"`, and `sha256` **must be `null`** for
       `"partition_too_small"`). Keep `visible_non_builtin_glyph_render` at
       `"unverified_no_writes"` on this write-free bench.

2. **Run `verify` against both live `0xc00` `partition-table.bin` dumps and the
   complete staged `merged.bin` image** (`verify` checks the full-file SHA-256,
   `0x8000` partition table, and embedded `AUF2` `data/font` bytes of
   `--reference-image` before validating the receipt):

```sh
python3 scripts/verify_m5launcher_bench.py verify \
  --receipt "$BENCH_ROOT/receipt.json" \
  --launcher-version 3.1.0 \
  --expected-launcher-sha256 "$LAUNCHER_SHA256" \
  --adv-version "${TAG#v}" \
  --expected-merged-sha256 "$MERGED_SHA256" \
  --sd-partition-table "$BENCH_ROOT/attempt-sd/partition-table.bin" \
  --ota-partition-table "$BENCH_ROOT/attempt-ota/partition-table.bin" \
  --reference-image "$BENCH_ROOT/staged-release/meshtastic-adv-cardputer-adv-merged.bin"
```

Update [README.md](../README.md#install),
[README.ru.md](../README.ru.md#установка),
[docs/index.html](../docs/index.html#other-title), [docs/ru.html](../docs/ru.html#other-title), and
[docs/m5burner-card.txt](../docs/m5burner-card.txt) strictly within what the
validated receipt proves:

| `verdict` | `launcher_status` | `visible_non_builtin_glyph_render` | Allowed public documentation statement |
|---|---|---|---|
| `supported_with_flash_font` | `preserved` | `unverified_no_writes` or `rendered` | Document the exact `M5Launcher 3.1.0` `Install` path as verified on a blank spare Cardputer ADV (`Font: flash` + exact `2,264,068`-byte `AUF2` `data/font` partition verified, `M5Launcher 3.1.0` preserved and enterable via `Enter` on boot). When `visible_non_builtin_glyph_render == "unverified_no_writes"`, state only that `Font: flash` and exact `AUF2` partition bytes were verified on the write-free bench without claiming separate visual CJK/SMP glyph verification. |
| `supported_with_flash_font` | `replaced` | `unverified_no_writes` or `rendered` | Document the exact `M5Launcher 3.1.0` `Install` path as verified on a blank spare Cardputer ADV (`Font: flash` + exact `AUF2` partition bytes verified), and state explicitly that it writes from `0x0` and **replaces `M5Launcher`**. Apply the same `unverified_no_writes` scope note for visual non-built-in glyph rendering. |
| `supported_with_flash_font` | `unknown` | any | State only that `Meshtastic ADV` booted and verified `Font: flash` + `AUF2` bytes after that `Install` path; **do not** claim either that `M5Launcher` is preserved or that `M5Launcher` is replaced until `launcher_status` is proven. |
| `supported_without_flash_font` | `preserved` / `replaced` / `unknown` | `unverified_no_writes` | State explicitly that `Meshtastic ADV` boots and its keyboard/LittleFS survive cold reboot, **without** a flash `font` partition (`Font: not installed`), so non-built-in CJK/BMP/SMP glyphs require either a full `0x0` install (Web Installer / `esptool`) or opt-in `/unifont.bin` on SD (~32 KiB heap cost that disables Wi-Fi/MQTT). Do not state `M5Launcher` preservation/replacement if `launcher_status == "unknown"`. |
| `unsupported` | any | any | Do **not** recommend that `Install` path; warn about the observed failure mode (boot failure, dead keyboard, cold-reboot drift, or missing/corrupt `data/font` bytes) and direct users to the Web Installer or full `0x0` `esptool` flash. |

## 8. Failure handling without hiding evidence

- **`assert-spare-device` fails (USB descriptor mismatch, wrong port, non-`ESP32-S3`, non-`8MB`, or MAC mismatch):**
  the `( set -eu; ... )` subshell aborts before opening or mutating flash. Do
  not probe other `/dev/cu.*` or `/dev/tty*` ports.
- **Test B displays `0.4.36` in the `M5Launcher 3.1.0` online catalog:**
  abort Test B before installing; complete WebBurner moderation and confirm
  `scripts/verify_catalog_release.py verify --version "${TAG#v}" ...` exits `0`
  first.
- **`Settings -> Device -> Font` differs before vs after cold reboot, or `font-readback.bin` differs from `docs/unifont.bin`:**
  record each observation **independently and literally** without substituting
  one for the other: write the exact observed on-screen strings in
  `font_ui_before_cold_reboot` and `font_ui_after_cold_reboot`, and record
  `font_partition_readback_status` strictly from the actual `inspect-partitions`
  and `font-readback.bin` SHA-256 result (`verified_auf2_sha256`,
  `sha256_mismatch`, `partition_too_small`, or `absent_from_partition_table`).
  `verify_m5launcher_bench.py` detects cold `Font` drift and `AUF2` byte
  mismatch separately and classifies either defect as `unsupported`.
