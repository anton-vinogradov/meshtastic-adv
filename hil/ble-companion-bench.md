# BLE Companion Physical Bench Protocol

> **Execution status:** This document defines the reproducible physical bench
> procedure for **BLE Companion mode** (`Settings -> Radio -> Companion via BLE`)
> on a **dedicated, previously unpaired blank spare `M5Stack Cardputer ADV`**
> (with `Cap LoRa-1262` detached and no microSD settings profile) paired to a
> **dedicated, previously unpaired owned stock BLE Meshtastic test node**. **No
> new automated or physical BLE GATT bench run is claimed by the presence of
> this file.** Keep the local receipt strictly under gitignored
> `hil-artifacts/ble-companion-bench/` and validate it with
> `python3 scripts/verify_ble_companion_bench.py verify`.

## 1. Reader's task, hardware isolation, and sub-GHz emission prerequisites

Automated USB release HIL (`m5stack-cardputer-adv-advui-hil`, see
[hil/README.md](README.md)) compiles the physical BLE scan, connect, queue, and
GATT-write paths fail-closed so automated runs never talk to a nearby node.
Physical verification of BLE Companion (`2.4 GHz` Bluetooth GATT) requires an
owner-approved bench pair meeting **all** isolation prerequisites **before**
power-on:

1. **Dedicated blank spare Cardputer ADV, previously unpaired (`adv_is_dedicated_blank_spare_without_sd_profile: true`, `pair_is_previously_unpaired_with_no_saved_peer_addr: true`):**
   an owner-allocated spare `M5Stack Cardputer ADV` running the target stable
   release (`v1.2.0` for this procedure) in `Onboard (Cap LoRa)` mode with **zero saved
   companion peer address**, **no prior ESP32 BLE bond with the test peer**,
   **`Cap LoRa-1262` physically detached while powered off**, and **no microSD
   card inserted** (so `/meshtastic-adv/<id>/` cannot auto-restore a personal
   profile or be overwritten).
2. **Dedicated owned stock BLE test node, pre-isolated on sub-GHz BEFORE power-on (`peer_is_dedicated_owned_test_node: true`):**
   an owner-allocated test board already running stock Meshtastic firmware
   (`peer_firmware_version`, for example `"2.7.26"` or `"2.7.26.54e0d8d"`), with
   either its sub-GHz antenna or a `50 Ω` coaxial dummy load attached before
   power-on (`peer_lora_antenna_or_50ohm_load_attached_before_power: true`).
   Never touch production/daily-carry nodes, `meshtastic-zoo` nodes, or
   unowned hardware.

### Why refraining from manual sends does NOT prevent sub-GHz LoRa transmissions

- **Upstream stock firmware transmits on boot and periodically unless sub-GHz TX is already disabled or shielded:**
  on stock Meshtastic (`v2.7.26.54e0d8d`), `NodeInfoModule.cpp:206-223`
  automatically schedules a `NodeInfo` broadcast shortly after boot, and
  `DeviceTelemetry.cpp:21-40` schedules periodic telemetry packets when enabled.
  `2.4 GHz` BLE itself is also active radio. Simply avoiding `Enter` in `Chats`
  therefore **does not** prove sub-GHz RF silence!
- **Mandatory pre-power sub-GHz isolation prerequisite (`peer_subghz_isolation_mode`):**
  before powering on the dedicated stock BLE test node, confirm that **one** of
  these two pre-existing conditions already holds (and continues to hold across
  the peer reboot in section 3 step 5,
  `peer_subghz_isolation_verified_before_power_and_across_reboot: true`):
  1. `"peer_subghz_tx_already_disabled_across_reboots"` — the dedicated test
     board was **already** provisioned before this bench with sub-GHz LoRa
     transmission disabled across reboots (for example `Region = UNSET` or
     `lora.tx_enabled = false` persisted in flash), **or**
  2. `"physically_rf_isolated_shield_or_dummy_load"` — the dedicated test board
     operates inside a shielded RF enclosure / Faraday test box or into a
     terminated `50 Ω` coaxial load physically isolated from any live mesh.
  **Stop rule:** if neither condition is already confirmed before power-on,
  **stop immediately** — do **not** power on the node and do **not** edit or
  reset configurations on working nodes.
- **Why `F` (`forget`) cannot substitute for a previously unpaired bench pair:**
  in `AdvUI.cpp:7414-7431` and `AdvBle.cpp:1021-1042`, pressing `F` on
  `Companion link` disconnects GATT, clears `g_peerAddr` in ADV's radio
  preference file, and starts a scan, **without erasing stored ESP32 BLE bond
  keys**. Moreover, if an old `g_peerAddr` is saved, `AdvUI.cpp:8337` already
  starts auto-connecting on boot before the operator can press `F`. **Stop
  rule:** if the spare ADV already has a saved companion address or an existing
  BLE bond with the test peer, **stop** and request an unpaired spare pair from
  the owner rather than running destructive resets or config wipes.
- **Zero configuration mutations and zero operator sends in baseline scope (`zero_remote_admin_or_config_writes: true`, `zero_operator_chat_or_channel_sends: true`):**
  inspect mirrored settings in `Settings` strictly read-only, and send zero
  chat, DM, or channel packets (`two_way_dm_rf_scope: "not_in_current_no_operator_tx_scope"`,
  with `dm_delivery_confirmed_on_third_test_node: null` and
  `dm_routing_ack_on_adv: null`). Note that a private Meshtastic channel PSK
  encrypts payload bytes on air without isolating RF, and a channel `✓` is only
  an implicit neighbor-rebroadcast observation, not recipient delivery proof.
  Proving outbound DM delivery + routing ACK requires a **separate owner
  authorization** for a 3-device physically RF-isolated bench
  (`two_way_dm_rf_scope: "isolated_three_device_rf_lab_authorized"`, requiring
  `peer_subghz_isolation_mode: "physically_rf_isolated_shield_or_dummy_load"`).

## 2. Pre-power verification and exclusive local receipt

1. Before powering either device, confirm **all** stop-rule prerequisites:
   - Dedicated blank spare `M5Stack Cardputer ADV`, powered off, **no microSD
     card inserted**, **`Cap LoRa-1262` physically detached**, previously
     unpaired with the test peer, and flashed at `0x0` with the target stable
     release (`v1.2.0` for this procedure).
   - Dedicated owned stock BLE test node, powered off, antenna or `50 Ω` dummy
     load attached, previously unpaired with the spare ADV, with
     `peer_subghz_isolation_mode` **already** in place without editing working
     nodes, and its existing test state already carrying a local contact or
     message with ASCII, Cyrillic (`Счёт`), and Nordic Latin-1 (`ÄÅÖäåö`) for
     read-only `#111` rendering check (do **not** mutate node configs during
     the bench; if no suitable pre-provisioned isolated test pair is ready,
     **stop here**).
   - Record the test peer's stock firmware version (`peer_firmware_version`) and
     how its BLE PIN is presented: `"screen_passkey"` (6-digit passkey shown on
     the peer's screen) or `"configured_fixed_pin"` (a fixed PIN already
     configured on that test board — never assume all screenless boards default
     to `123456`, and never write the PIN digits into `receipt.json`).
2. Ensure the dedicated test peer has no competing BLE client so the peer's
   single BLE client slot is free (`phone_app_disconnected_during_bench: true`),
   leave all unrelated USB/Wi-Fi/`meshtastic-zoo` nodes untouched
   (`other_nodes_and_processes_untouched: true`), and create an exclusive `0600`
   starter receipt:

```sh
TAG="v1.2.0"
BENCH_DIR="hil-artifacts/ble-companion-bench/$(date -u +%Y%m%dT%H%M%SZ)"
(
  set -eu
  umask 077
  mkdir -p hil-artifacts/ble-companion-bench
  mkdir "$BENCH_DIR"
  python3 scripts/verify_ble_companion_bench.py init-receipt \
    --output "$BENCH_DIR/receipt.json" \
    --adv-version "${TAG#v}"
)
```

## 3. Step-by-step physical verification checklist

1. **Absent-Cap onboard stability (`#110`), version check, and clean-state check:**
   - Power on the spare Cardputer ADV (no Cap, no SD card). If first-boot
     `Region` onboarding appears, press **`ESC`** once to enter `Settings`
     (leaving local `Region` at `UNSET`).
   - Confirm the `Radio` row on `Settings` displays **`onboard`**
     (`AdvUI.cpp:5324`; **`Onboard (Cap LoRa)`** is the option label inside the
     `Radio` picker list, `AdvUI.cpp:1867, 7490`). If the `Radio` row instead
     shows `BLE: ...` or the device booted into `AdvUI.cpp:8337` saved-peer
     auto-connect, **stop** — the spare ADV is not in a clean unpaired state.
   - Open `Settings -> About` and confirm the version equals `"${TAG#v}"`
     (`adv_about_version`).
   - Open `Settings -> Device` and record `Font` (`font_ui_value`: `"flash"` or
     `"not installed"`).
   - Leave the spare Cardputer ADV running in onboard mode (`Radio: onboard`)
     with no Cap attached for at least **60 seconds** while toggling `Chats` /
     `Nodes` (`Tab`). Record `absent_cap_onboard_60s_stable: true` if zero
     freezes or reboots occur.
2. **BLE scan, fresh PIN pairing, and automatic transition to `Chats` (`AdvUI.cpp:8358`):**
   - Power on the pre-isolated dedicated stock BLE test node.
   - On the spare Cardputer ADV, open **long-press `ESC` -> `Settings` ->
     `Radio` -> select `Companion via BLE` -> press `Enter`**. The device
     reboots into `BLE scanning...`. Wait for the dedicated node in the
     list, then record `scan_discovered_peer: true`. Use the selection
     counter and `Enter link` to connect to that node only.
   - Confirm that `BLE pairing` asks for the six-digit PIN. If the prompt
     never appears, stop. The test requires a fresh pairing. The footer
     offers `Enter submit` once all six digits are present. Type the
     passkey displayed by the node (`"screen_passkey"`,
     preserving leading zeros) or the board's pre-configured fixed PIN
     (`"configured_fixed_pin"`), then press **`Enter`**
     (`pin_pairing_succeeded: true`).
   - Watch **`Companion link`** stream initial `FromRadio` config packets. As
     soon as initial `config_complete` finishes, `AdvUI.cpp:8358`
     **automatically jumps straight to `Chats`** (do **not** press `ESC` during
     initial sync). Record `auto_jumped_to_chats_after_first_sync: true`.
   - Confirm the Bluetooth rune in the **`Chats`** header is green
     (`chats_header_bt_rune_green: true`).
3. **Read-only built-in Cyrillic and Nordic Latin-1 (`ÄÅÖ`, `#111`) rendering without SD:**
   - The Cardputer ADV keyboard layout and `Fn+L` Russian transliteration layer
     cannot input Nordic `ÄÅÖ` on-device.
   - With **no microSD card inserted**, inspect the synced contact or existing
     message from the pre-provisioned test peer in `Chats` / `Nodes` (`Tab`) and
     confirm ASCII, Cyrillic (`Счёт`), and built-in 3 KiB Latin-1 / Extended-A
     Nordic letters (`ÄÅÖäåö`) render without tofu boxes
     (`inbound_cyrillic_and_nordic_latin1_rendered_without_sd: true`). Do
     **not** send any message (`zero_operator_chat_or_channel_sends: true`).
4. **Opening `Companion link` for manual `R` reconnect (`AdvUI.cpp:7504, 7414-7419`):**
   - From `Chats`, open **`Companion link`** via **long-press `ESC` ->
     `Settings` -> `Radio` -> select `Companion via BLE` -> press `Enter`**.
   - **Privacy warning.** `Companion link` displays the saved BLE address
     at the top right even when the peer has a name. An unnamed peer also
     shows the address in the title. The node ID appears after sync
     (`AdvUI.cpp:5778-5791, 5814-5817`). Keep this screen out of photos,
     screenshots and video. Never copy either identifier into notes or the receipt.
   - Press **`R`** (`R reconnect`): confirm the GATT link cleanly reconnects and
     resyncs (`Ready`; press `ESC` back to `Chats` if still
     on `Companion link`). Record
     `manual_r_reconnect_from_companion_link_ok: true`. (Do **not** press `F`.)
5. **Peer reboot auto-reconnect, ADV cold-boot bond reuse, and read-only settings mirror:**
   - From **`Chats`**, power-cycle or reset the dedicated stock BLE test node
     for 10 seconds while keeping its pre-power sub-GHz disablement or physical
     RF isolation intact
     (`peer_subghz_isolation_verified_before_power_and_across_reboot: true`):
     confirm the spare Cardputer ADV stays responsive and automatically restores
     the green Bluetooth rune (`peer_reboot_auto_reconnect_ok: true`).
   - Switch the spare Cardputer ADV hardware power **OFF** for 5 seconds, then
     **ON**: confirm it automatically reconnects using the newly stored BLE bond
     **without** re-prompting for the PIN
     (`adv_cold_reboot_bond_reconnect_ok: true`).
   - Open **long-press `ESC` -> `Settings`** and inspect `Name`, `Short`,
     `Region`, `Preset`, and `Channel` **strictly read-only**: confirm they
     mirror the dedicated test peer
     (`readonly_remote_settings_mirror_verified: true`), then press **`ESC`**
     without modifying any setting (`zero_remote_admin_or_config_writes: true`).

## 4. Populate and validate `receipt.json` (`schema_version = 2`)

1. Edit `"$BENCH_DIR/receipt.json"` strictly from your physical observations:
   - `bench_status`: `"executed_on_dedicated_spare_ble_bench"`.
   - `recorded_at_utc`: `"YYYY-MM-DDTHH:MM:SSZ"` (`date -u +%Y-%m-%dT%H:%M:%SZ`).
   - `adv_about_version`: `"${TAG#v}"`.
   - `font_ui_value`: `"flash"` or `"not installed"`.
   - `peer_hardware_family`: `"heltec"`, `"lilygo_tbeam"`, `"rak_wisblock"`,
     `"seeed_t1000e"`, `"m5stack"`, or `"other_stock_ble"`.
   - `peer_firmware_version`: stock Meshtastic version (`"X.Y.Z"` or
     `"X.Y.Z.<hex>"`, e.g. `"2.7.26.54e0d8d"`).
   - `pin_kind`: `"screen_passkey"` or `"configured_fixed_pin"`.
   - `peer_subghz_isolation_mode`:
     `"peer_subghz_tx_already_disabled_across_reboots"` or
     `"physically_rf_isolated_shield_or_dummy_load"`.
   - `two_way_dm_rf_scope`: `"not_in_current_no_operator_tx_scope"`, with
     `zero_operator_chat_or_channel_sends: true`,
     `dm_delivery_confirmed_on_third_test_node: null`, and
     `dm_routing_ack_on_adv: null` (use
     `"isolated_three_device_rf_lab_authorized"` **only** when the owner
     separately authorizes a 3-device physically RF-isolated bench under
     `"physically_rf_isolated_shield_or_dummy_load"`).
   - Safety guards (all 9 must be `true`):
     `adv_is_dedicated_blank_spare_without_sd_profile`,
     `peer_is_dedicated_owned_test_node`,
     `pair_is_previously_unpaired_with_no_saved_peer_addr`,
     `lora_cap_physically_detached_from_adv`,
     `peer_lora_antenna_or_50ohm_load_attached_before_power`,
     `peer_subghz_isolation_verified_before_power_and_across_reboot`,
     `phone_app_disconnected_during_bench`,
     `zero_remote_admin_or_config_writes`, and
     `other_nodes_and_processes_untouched`.
   - Core observations (set `true` or `false` per step):
     `absent_cap_onboard_60s_stable`,
     `scan_discovered_peer`,
     `pin_pairing_succeeded`,
     `auto_jumped_to_chats_after_first_sync`,
     `chats_header_bt_rune_green`,
     `inbound_cyrillic_and_nordic_latin1_rendered_without_sd`,
     `manual_r_reconnect_from_companion_link_ok`,
     `peer_reboot_auto_reconnect_ok`,
     `adv_cold_reboot_bond_reconnect_ok`, and
     `readonly_remote_settings_mirror_verified`.
2. Run the validator:

```sh
python3 scripts/verify_ble_companion_bench.py verify \
  --receipt "$BENCH_DIR/receipt.json" \
  --adv-version "${TAG#v}"
```

Only when `verify` exits `0` with
`"verdict": "verified_ble_companion_without_operator_tx"` (or
`"verified_ble_companion_with_isolated_rf_dm"` for a separately authorized
3-device physically RF-isolated DM bench) may release notes or rollout copy
claim a completed physical BLE Companion pass for `"${TAG#v}"` on that tested
peer family.

3. **If a prerequisite or `verify` check fails:**
   - **Pre-power isolation or unpaired-state prerequisite not met:** stop before
     powering or modifying devices; do not wipe configs or use `F` as a bond
     reset (`F` only clears ADV's saved peer address without deleting ESP32 BLE
     bond keys).
   - **Peer absent from BLE scan:** confirm the Meshtastic phone app is quit or
     Bluetooth-disconnected on nearby phones (single BLE peripheral slot) and
     press **`R`** (`R rescan`).
   - **`verify` exits `1`:** keep `"$BENCH_DIR/receipt.json"` untouched as
     diagnostic evidence and use a fresh timestamped `BENCH_DIR` after fixing
     the underlying setup or firmware issue.
