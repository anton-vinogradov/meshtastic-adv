# From installation to a first chat

The useful outcome is someone getting a first message on a Cardputer ADV and choosing to use it again. The project already collects voluntary feedback in [Discussion #24](https://github.com/anton-vinogradov/meshtastic-adv/discussions/24). Keep the existing thread and its history. Both READMEs and both installer pages should lead to it. Ask which hardware and install path people used, whether their first chat worked and where they got stuck. Never ask for message text, addresses, keys or configuration exports.

## Before external outreach

1. Follow [the stable release checklist](catalog-maintenance.md). Check GitHub Latest, the English and Russian installer, classic M5Burner, WebBurner and LauncherHub. Verify the pinned feedback link on the live site.
2. Check both installation paths on the [M5Launcher spare-device bench](../hil/m5launcher-bench.md) and fresh pairing on the [BLE Companion bench](../hil/ble-companion-bench.md). Only describe hardware and behavior that the verified results support. Never use a working node for these tests.
3. Review the [Meshtastic licensing and trademark policy](https://meshtastic.org/docs/legal/licensing-and-trademark/) with the owner. Resolve the name and any required written permission before outreach. Changing the catalog title can create a second card. Keep the existing name and account intact pending that decision.
4. Get the owner's approval for the specific destination and text. Check the destination's current rules and existing entries. Publish one useful contribution at a time and record its URL. These steps do not authorize any post or message.

Start the 90-day observation window only when all four conditions hold and the first approved publication is live. Record its UTC timestamp. Earlier public snapshots are useful for checking the tools and must stay outside the campaign.

## Where the explanation helps

| Audience | What to show |
| --- | --- |
| Cardputer owners looking through `terremoth/awesome-m5stack-cardputer` | The keyboard workflow, supported ADV model and one direct installer link. |
| Mesh users looking through `ShakataGaNai/awesome-meshtastic` | The difference between Cap LoRa and a separate BLE-capable node. |
| M5Stack Community and Hackster | A short build walkthrough with antenna and backup precautions, plus first-boot recovery. |
| Cardputer and Meshtastic communities on Reddit | A single relevant demonstration for each audience. Disclose authorship and respect self-promotion rules. |

For a 30–45 second demonstration, show the hardware choice, open a synthetic conversation, find a contact, type a reply and show its status. Use the existing release demo where it suffices. Label injected events and simulated delivery. Keep real contacts, notifications, coordinates, keys and device identifiers out of frames and audio. Never transmit to a live channel for a recording.

## Measuring voluntary reports

- On day 0 and every seven days, save public counters at the same UTC time. Compare adjacent, complete windows of 604800 seconds for each source. A missed checkpoint leaves a gap. Do not combine catalog counters, count them as users, or infer installation success from downloads. Pages installs may never touch GitHub Release assets.
- Keep owner-only traffic, manual annotations and bench receipts local. Use a private directory with mode 0700 and files with mode 0600. For optional owner traffic reports use `compare-local-traffic` on complete UTC days. Never sum daily unique counts. Share only aggregate findings. Do not add firmware telemetry, web tracking or automated reminders.
- Read voluntary replies manually. Exclude the owner and bots. Deduplicate by account, separate BLE and standalone setups, and count an installation alone separately. Count a first chat only when the writer confirms reading a message, receiving a DM acknowledgement or sending a channel message. Do not assume a quote or a question describes use.
- Count a return only for an explicitly reported new chat at least seven full days after the first. Separate explicit drop-offs, silence and accounts still within seven days. Do not ping participants. At day 90 compare the counts with the targets of ten confirmed first chats and five confirmed returns. These are voluntary reports from a self-selected sample.

## Local examples

Use a distinct filename for each observation. After three complete checkpoints, supply the saved paths as `START`, `MIDDLE` and `END`.

```sh
umask 077
mkdir -p hil-artifacts/growth-90d
python3 scripts/growth_snapshot.py snapshot \
  --output "hil-artifacts/growth-90d/$(date -u +%Y%m%dT%H%M%SZ).json"
```

```sh
python3 scripts/growth_snapshot.py compare-windows \
  --prev-start "$START" --prev-end "$MIDDLE" --curr-start "$MIDDLE" --curr-end "$END" \
  --output hil-artifacts/growth-90d/comparison.json
```

The following fictional entries demonstrate the private `checkins.json` format. Save the array in `hil-artifacts/growth-90d/checkins.json`. The dates are examples.

```json
[
  {
    "account_login": "example-ble-pilot",
    "hardware_setup": "ble_companion",
    "install_path": "web_installer",
    "adv_version": "1.2.0",
    "checkin_at_utc": "2027-01-11T14:20:00Z",
    "first_chat_kind": "sent_dm_ack",
    "first_chat_at_utc": "2027-01-11T14:20:00Z",
    "followup_outcome": "confirmed_repeat_chat",
    "repeat_chat_kind": "read_message",
    "followup_at_utc": "2027-01-19T18:05:00Z",
    "participant_reminder_opt_in": false,
    "owner_reminder_approved": false,
    "reminder_sent_at_utc": null
  },
  {
    "account_login": "example-kit-flasher",
    "hardware_setup": "standalone_mesh_kit",
    "install_path": "m5launcher_sd",
    "adv_version": "1.2.0",
    "checkin_at_utc": "2027-01-12T09:00:00Z",
    "first_chat_kind": "install_only_no_chat",
    "first_chat_at_utc": null,
    "followup_outcome": "none",
    "repeat_chat_kind": null,
    "followup_at_utc": null,
    "participant_reminder_opt_in": false,
    "owner_reminder_approved": false,
    "reminder_sent_at_utc": null
  },
  {
    "account_login": "example-kit-silent",
    "hardware_setup": "standalone_mesh_kit",
    "install_path": "web_installer",
    "adv_version": "1.2.0",
    "checkin_at_utc": "2027-01-13T11:30:00Z",
    "first_chat_kind": "sent_channel_message",
    "first_chat_at_utc": "2027-01-13T11:30:00Z",
    "followup_outcome": "none",
    "repeat_chat_kind": null,
    "followup_at_utc": null,
    "participant_reminder_opt_in": false,
    "owner_reminder_approved": false,
    "reminder_sent_at_utc": null
  }
]
```

```sh
python3 scripts/growth_snapshot.py evaluate-cohorts \
  --entries hil-artifacts/growth-90d/checkins.json \
  --experiment-start-utc "2027-01-10T12:00:00Z" \
  --window-end-utc "2027-01-24T12:00:00Z" \
  --output hil-artifacts/growth-90d/cohorts-day14.json
```

The example has one installation without a chat and two first chats. Of those two accounts, one reported a second chat after seven days and one gave no update. No reminders were sent.
