# Meshtastic ADV

**English** | [Русский](README.ru.md)

[![Build](https://github.com/anton-vinogradov/meshtastic-adv/actions/workflows/build.yml/badge.svg)](https://github.com/anton-vinogradov/meshtastic-adv/actions/workflows/build.yml)
[![Release](https://img.shields.io/github/v/release/anton-vinogradov/meshtastic-adv)](https://github.com/anton-vinogradov/meshtastic-adv/releases/latest)
[![License](https://img.shields.io/github/license/anton-vinogradov/meshtastic-adv)](LICENSE)

**Use the [M5Stack Cardputer ADV](https://shop.m5stack.com/products/m5stack-cardputer-adv-version-esp32-s3) keyboard to chat on [Meshtastic®](https://meshtastic.org/) networks without a phone.**

This unofficial client works with a Cap LoRa-1262 or [a compatible node over Bluetooth LE](#companion-mode-drive-another-node-over-ble). Both setups use the same firmware.

<p align="center">
  <img src="docs/img/demo.gif?sha256=7ef43e013061143d445d719ebd2af241db2637c94c0412653c99bf1a5002cdfd" width="72%" alt="Meshtastic ADV: opening an unread chat, typing with emoji, receiving an acknowledgement and reply, reacting, then sending a quoted Cyrillic reply"/>
  <br/><sub>16-second demo · real firmware UI with a synthetic conversation</sub>
</p>

> **[▶ Install in your browser](https://anton-vinogradov.github.io/meshtastic-adv/)** with desktop Chrome or Edge.
>
> [Try a chat without a device](https://anton-vinogradov.github.io/meshtastic-adv/#practice)
>
> [Send your first direct message](#first-direct-message) · [Tell us what worked or where you got stuck](https://github.com/anton-vinogradov/meshtastic-adv/discussions/24)

## Why

The Cardputer has a real keyboard, a colour screen, a speaker and an SD card — but the stock on-device Meshtastic UI barely uses any of it, and typing a message on it is painful. This project keeps the upstream Meshtastic radio, routing, PKI and protobuf stack underneath, and builds a clean chat experience around the keyboard.

You get a device that boots straight into a usable messenger: pick a contact, type, hit enter.

## What it does

- **🗨️ Recent chats home** — boots into your conversations (DMs + channels), newest first, each with a last-message preview, time and unread badge. Opening one jumps straight to the first unread message.
- **💬 Direct messages** — open a node, type, send. PKI-encrypted DMs like the phone app.
- **📢 Channels** — read and broadcast to any channel, right alongside your DMs.
- **✅ Delivery status** — a yellow dot means pending. A green ✓ confirms delivery to the other node for a DM or a relay by a neighbour for a channel. A red ✗ marks a failed send.
- **⌨️ Cyrillic input + 😀 emoji** — type Russian on the Latin keyboard via a live transliteration layer (**Fn+L**); receive/render non-Latin text and inline emoji bitmaps; a **Tab** palette inserts emoji.
- **🈶 Broad Unicode glyph coverage** — ASCII, Cyrillic and Latin-1 / Latin Extended-A letters (including Ä/Å/Ö) are built in, even without SD or a Unicode partition. CJK, Greek, Hebrew, Arabic and the rest of the Basic Multilingual Plane, plus emoji blocks, use the GNU Unifont partition the installer flashes automatically. The renderer is intentionally simple: complex-script shaping and bidirectional layout are not implemented, so Arabic/Hebrew display in code-point order.
- **📇 Node list** — press **Tab** for the nodes currently known on-device, with a signal-bar meter (from SNR), hop count, last-heard age and role, in fixed columns.
- **🔎 Contact search** — start typing to find a known node and start a new chat.
- **⭐ Favourites** — flag contacts and channels; they get priority alerts.
- **🔔 Sound + light** — a single beep **and** a green LED flash from a favourite; a blue flash for everyone else (no buzzing on every packet).
- **🕘 Timestamps** — compact local `HH:MM` on every message, with a UTC-offset (city) picker and a manual clock setting for meshes with no time source.
- **📡 WiFi + MQTT, on-device** — join WiFi and bridge the mesh to the internet over MQTT (default public broker or your own), configured right on the device — no phone needed. WiFi also sets the clock via NTP.
- **💾 History that survives reboots — and eviction** — the live conversation window is persisted to flash, and older messages move to a 256-deep flash archive you can page back into right in the thread.
- **🛟 Automatic SD settings profile** — identity and keys, channels, radio/WiFi/MQTT configuration, companion choice, UI preferences and every favourite are synchronized in the background and restored automatically after a clean ADV reinstall. Messages stay private to internal flash and are not copied.
- **⚙️ On-device settings** — name, region, modem preset, frequency, channel, role, hop limit, TX power, rebroadcast mode, UTC, WiFi and MQTT, all editable on the device (long-press **ESC**).
- **🔋 Screen auto-off** — the display powers down after 15 s…5 min idle (your pick); any key wakes it, alerts still beep and flash the LED while it's dark.
- **📱 Phone app** — in **Onboard** mode you can pair the official Meshtastic app with the Cardputer when Bluetooth is enabled and free. The pairing PIN appears on the Cardputer.
- **🔗 Companion mode** — [connect to a compatible Meshtastic node over Bluetooth LE](#companion-mode-drive-another-node-over-ble) and use its radio without a LoRa cap.

<p align="center"><b><a href="docs/interface.md#screens-at-a-glance">▶ See every screen with captions →</a></b></p>

## Tested before release

Every `v*` tag is held until the exact source passes the hardware-free tests,
both firmware builds and size budgets, then a real Cardputer ADV on a trusted
runner. The physical gate is radio-silent and identity-bound; it replays ordinary
serialized `FromRadio` traffic through the production decoder, drives the real UI,
overflows and reloads persistent history, checks 53 framebuffer captures, reboots,
and finally restores and verifies the exact application bytes users will receive.
That restored production image must then survive repeated complete, read-only WiFi
config/NodeDB downloads for at least two minutes without a reconnect or reboot.
See the honest [HIL coverage matrix](hil/README.md#coverage-matrix), including what
still needs a camera, key jig or controlled RF lab for physical proof.
Release hardening changes and migration notes are kept in the [changelog](CHANGELOG.md).

## Install

Use the **[web installer](https://anton-vinogradov.github.io/meshtastic-adv/#install)** on a computer with Chrome or Edge. Check that you have a **Cardputer ADV**. The original Cardputer uses a different keyboard.

**To keep M5Launcher, stop here.** The browser installer replaces it.

1. If using a Cap LoRa-1262, **attach the antenna before powering it on**. Export your Meshtastic configuration from the official app. A full erase removes settings and chat history.
2. Connect the Cardputer with a USB-C data cable. Click **Connect & Install**. If the port is missing, hold **G0/BOOT** while connecting, then release.
3. After installation, hold **ESC** to open **Settings**. Choose the setup that matches your hardware.

| Setup | What to do in Settings |
|---|---|
| **Standalone Mesh Kit** with Cap LoRa-1262 | Use **Radio → Onboard (Cap LoRa)**. Set **Region** for your location and choose your **UTC** offset. |
| **BLE Companion** without a cap | Disconnect the phone app from the other node. Select **Radio → Companion via BLE**, then [pair with your node](#companion-mode-drive-another-node-over-ble). |

### First direct message

1. In **Chats**, start typing a contact’s name or press **Tab** to browse known nodes and channels.
2. Select the intended node with **↑ / ↓**. Rows marked `#` are channels. Press **Enter** to open the conversation.
3. Check the name at the top. Type your message and press **Enter** to send. A green ✓ confirms that the node acknowledged delivery. It does not tell you whether anyone read the message.

[Delivery errors, retries and replies](docs/interface.md#conversation)

### Installing from a catalog or SD card

- **WebBurner, M5Burner and M5Launcher** — compare the catalog version with the [latest GitHub release](https://github.com/anton-vinogradov/meshtastic-adv/releases/latest). If you see 0.4.36, wait for the catalog update or use the browser installer if you don't need to keep M5Launcher.
- **M5Launcher and SD cards** — `meshtastic-adv-cardputer-adv-merged.bin` includes the firmware and font. Do not write it to an app slot. Writing it directly at `0x0` replaces M5Launcher. We have yet to verify the SD and online install options in M5Launcher 3.1.0.

Prefer the CLI? Grab `meshtastic-adv-vX.Y.Z.factory.bin` from the [latest release](https://github.com/anton-vinogradov/meshtastic-adv/releases) and flash it at offset `0x0` with esptool; add `unifont.bin` at `0x340000` for broad Unicode glyph coverage (or drop it on the SD card root instead) — or just take `meshtastic-adv-cardputer-adv-merged.bin`, which contains both in one file.

### Automatic settings restore from SD

Leave a microSD card inserted and ADV maintains three checked generations under
`/meshtastic-adv/<device-id>/`. The first profile appears after this version has
booted with the card and remained storage/API-idle for about ten seconds; later
settings changes are synchronized after the same short quiet period. A phone or
WiFi configuration dump safely postpones SD work until its heap-heavy stream
finishes. On a clean ADV
installation, the newest valid generation is restored before the UI starts and
the device reboots once — there is no Restore button to press. A missing card,
read error or corrupt profile never causes defaults to overwrite the backup;
the firmware keeps the internal settings and retries later.

The profile includes Meshtastic identity/private keys, owner, channels, LoRa,
Bluetooth, WiFi and MQTT settings, plus ADV radio mode, UI preferences and up to
the full 150-node favourite set. It deliberately excludes messages, history,
the learned node cache and transient crash guards. One card can hold profiles
for several Cardputers because every directory is bound to the hardware ID.
Restored favourite IDs also mark matching nodes in the onboard NodeDB, including
nodes discovered later; phone favourite changes update the same portable set.

> **Security:** the profile contains network, channel and identity secrets and is
> not encrypted. Treat the SD card like a private-key backup; do not share its
> `meshtastic-adv` directory or attach it to bug reports.

## How to drive it

Everything is keyboard-driven. The footer of each screen shows the live hints.

| Where | Key | Action |
|---|---|---|
| Chats (home) | **↑ / ↓** · **Enter** | move · open the conversation |
| Chats (home) | **← / →** | favourite / un-favourite |
| Chats (home) | *type* | search known nodes and channels |
| Chats (home) | **Tab** | switch to the full node list (and back) |
| Conversation | *type* · **Enter** | write a reply · send |
| Failed direct message | **Enter** · **Enter** | review the recipient and text, then resend. **Esc** cancels |
| Conversation | **Fn+L** | toggle Cyrillic (translit) input |
| Lists / conversation / editor | **Fn+H** | complete Cyrillic key map; Esc returns without changing the draft |
| Conversation | **Tab** | emoji palette |
| Conversation | **↑ / ↓** | scroll through history |
| Conversation | **ESC** | back |
| Anywhere | **long-press ESC** | open Settings |

In Settings, use **↑/↓** to move the cursor and **Enter** to edit or toggle an item. Check the target in the header before you save. After a WiFi or MQTT change, **Esc** saves and restarts the Cardputer. Enabling WiFi disables Bluetooth.

## Companion mode: drive another node over BLE

The Cardputer uses the same Bluetooth API as the Meshtastic phone app. You can keep the existing firmware on your radio node.

1. Make sure the node's LoRa antenna is attached before powering it on. Disconnect the phone app and keep it disconnected while using the Cardputer. Both clients need the same Bluetooth connection.
2. Hold **ESC** and choose **Settings → Radio → Companion via BLE**. The Cardputer restarts and scans for nodes on first use.
3. Select your node and press **Enter**. If prompted, enter the six-digit **PIN** displayed or configured on that node. Press **Enter**. Once contacts and channels sync, **Chats** opens.

If the link drops, the Cardputer tries to reconnect automatically. To check the connection, select **Settings → Radio → Companion via BLE** again. Press **R** to reconnect or **F** to clear the saved peer address and scan again. Switch back with **Radio → Onboard (Cap LoRa)**.

You can also **configure the linked node from the Cardputer**, like the phone app does: Settings shows the *node's* values, **Name / Short / Channel** apply instantly over the link, and **Region / Preset / Frequency** make the node save and reboot itself while the link recovers on its own.

## Architecture

The UI and the mesh engine talk over the **same protobuf Client API** (`ToRadio` / `FromRadio`) the phone app uses — but in-process, on the same ESP32-S3, via a custom `PhoneAPI` implementation.

```
  ┌─────────────────────────────┐        ToRadio / FromRadio        ┌──────────────────────────┐
  │  UI (this project, scratch) │  ───────────────────────────────▶ │  Meshtastic mesh engine  │
  │  keyboard · screen · sound  │  ◀─────────────  protobuf  ─────── │     (upstream core)      │
  └─────────────────────────────┘                                   │  LoRa · routing · crypto │
                                                                    └──────────────────────────┘
```

- **Same Client API** — the UI uses the stock wire protocol, so the official phone app remains compatible.
- **UI is fully ours** — the stock `Screen` / canned-message / input modules are disabled.
- **Memory follows the selected radio** — the fixed BLE companion mirror and transport queues are allocated only in companion mode, returning about 8.4 KiB to the normal onboard-LoRa build.
- **No long-lived firmware fork** — upstream `meshtastic/firmware` is a pinned git submodule; our code lives in `overlay/` and the build applies a small, deterministic integration patch set for startup, USB reliability and low-memory operation.

See [docs/interface.md](docs/interface.md) for the on-screen details and [HARDWARE.md](HARDWARE.md) for the Cap LoRa-1262 pinout.

## Hardware

| Part | Detail |
|---|---|
| MCU | M5Stack Cardputer ADV — Stamp-S3A (ESP32-S3FN8, 8 MB flash, **no PSRAM**) |
| Radio | Cap LoRa-1262 — Semtech **SX1262**, 868–923 MHz, external antenna — or a compatible Meshtastic node over BLE |
| Display | 1.14" 240×135 IPS |
| Input | 56-key QWERTY |
| Audio | ES8311 codec + speaker |
| Extras | microSD, RGB LED, RTC, battery |

> ⚠️ Never power the LoRa cap without the antenna attached — the PA can be permanently damaged.

## Build from source

```sh
git clone --recursive https://github.com/anton-vinogradov/meshtastic-adv
cd meshtastic-adv
scripts/flash.sh        # syncs the overlay, builds, uploads, resets
```

Requires PlatformIO. The embedded engine is pinned to upstream beta `v2.7.26.54e0d8d`; the 2.8 development line is deliberately not the release base yet. The build env is `m5stack-cardputer-adv-advui`. `scripts/sync-overlay.sh` copies `overlay/` into the submodule and applies the integration patches; `scripts/flash.sh` also handles the native-USB reset dance. With more than one ESP device attached it deliberately refuses to guess — use `scripts/flash.sh --port /dev/cu.usbmodemXXXX`.

Run syntax and unit tests, sanitizers, both firmware builds and their flash/DRAM/IRAM budgets with:

```sh
python3 scripts/verify.py
```

Host checks require a C++17 compiler with AddressSanitizer/UBSan and `jq`;
release-workflow regressions execute the actual evidence filters.

Hardware remains an explicit opt-in; commands, fixture safeguards and the coverage matrix live in [hil/](hil/README.md). The private RF runner is a separate integration diagnostic, not a re-test of the embedded Meshtastic routing engine. When moving back from a 2.8 development build, ADV discards only its incompatible, rebuildable node cache; node identity, channels and radio settings remain untouched. Take a verified configuration backup before any physical flash anyway.

## Status

The read **and** write paths are done and running on real hardware: node list, DMs, channels, delivery status, Cyrillic, emoji, reactions, replies, favourites, sound, timestamps, persisted history, on-device settings and BLE companion mode all work today. Companion mode has been manually exercised end-to-end over BLE (encrypted DM through the linked node and routing ACK back); the actual BLE GATT transport is not yet part of the automated release fixture.

Stable releases use the same hardware checks. Current work
focuses on field reliability, memory headroom and small usability improvements.

## License

GPL-3.0 (matches the upstream Meshtastic firmware this builds on). The bundled Unicode font is [GNU Unifont](https://unifoundry.com/unifont/) (SIL OFL 1.1 / GPLv2+ with the font-embedding exception).

*Meshtastic® is a registered trademark of Meshtastic LLC. This is an unofficial, community project, not affiliated with or endorsed by Meshtastic LLC.*
