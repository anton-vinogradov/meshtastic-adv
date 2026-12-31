# Interface — the on-device app

**English** | [Русский](interface.ru.md)

The advui firmware replaces the stock Meshtastic screen with a keyboard-first UI built
for the Cardputer ADV. This is the guide to what's on screen and how to drive it.

Routing, crypto and the Client API underneath remain upstream Meshtastic, so the node still
behaves like a normal Meshtastic device on the mesh. The build applies a small, reviewed set
of integration patches for startup, USB reliability and low-memory operation around this UI.
In **companion mode** the same UI drives a *different* node's radio over Bluetooth instead
(see the end).

## Screens at a glance

<p align="center">
  <a href="img/demo.gif"><img src="img/hero.png" width="720" alt="Synthetic release-HIL conversation: unread chat, emoji, delivery ACK, incoming reply, reaction and quoted Cyrillic reply"></a><br>
  <sub><a href="img/demo.gif">▶ open the 16-second screen demo</a></sub>
</p>

The release-generated demo above is captured from the real framebuffer with
synthetic, RAM-only identities and messages. The guide below covers the rest of
the interface: Chats, node list, conversation, emoji and reactions, Unicode,
settings, LoRa/WiFi/MQTT/UTC and companion pairing/status.

## Screens

### Splash

On boot you get a branded **`Meshtastic ADV`** splash for ~2 seconds (or until you press a
key) while the mesh engine comes up. Then it drops into Chats.

### Chats (home)

Your recent conversations — DMs and channels mixed, newest first.

```
 Chats                     [2 new]  78%    <- title · unread badge · our battery
 ------------------------------------------
 ✉ SPb Gate                        14:02   <- unread envelope · name · last-msg time
   hi, anyone near Nevsky?                 <- preview of the last message
 # MediumFast                      13:47
   KSV: back online
   Neva Bridge                     12:30
   > see you there                         <- ">" = the last message is ours
 Enter open   Tab nodes  Type find  Del erase
```

- The blue row with a cyan edge is the cursor. A yellow star marks each favourite. A red envelope marks unread messages. A row can show both.
- If a new message changes the order, the cursor follows the same chat, node or channel. In search, **Del** removes one letter and **Esc** returns to Chats.
- Channels start with `#`. Their previews include the sender’s short name. A `>` marks your own messages.
- In Chats, **Del** shows the conversation you are about to erase. **Enter** deletes its messages and archive on this Cardputer. **Esc** cancels.
- **Enter** opens the conversation **at the first unread message**.
- **← / →** favourite / un-favourite the selected contact or channel.
- **Type** to search known nodes and channels, or press **Tab** to browse the full list.
  For a direct message, choose the recipient’s node. Rows marked `#` are channels.
- In companion mode a small **Bluetooth rune** next to the title shows the link state
  (green when ready, yellow while connecting, pairing or syncing, red when offline).

### Node list (Tab)

Enabled channels appear first, followed by known nodes. Each row opens a conversation.

```
 42 nodes                  [2 new]  78%    <- nodes known to the mesh · battery
 ------------------------------------------
 ✉ ksv-relay      ▂▄▆_   →1   4m    CLI
 * SPb Gate       ▂▄▆█   →0   now   RTR    <- * favourite (yellow)
   Neva Bridge    ▁___   →3   12m   RTR
 Enter open  ← star  Type find  Tab chats
```

- **Sort:** unread first → favourites → nodes you talk to → everyone else by hop distance.
- **↑ / ↓** move (the list scrolls), **Enter** opens the node, **← / →** manage favourites,
  **typing** filters by name, **ESC** or **Tab** returns to Chats.

Reading a row:

| Field       | Meaning                                                                        |
| ----------- | ------------------------------------------------------------------------------ |
| **name**    | long name (falls back to short name, then `!nodenum`); yellow = favourite       |
| **signal**  | 0–4 bars from the last direct SNR (green strong → orange weak); empty = heard only via relays |
| **`→N`**    | hops away: `→0` direct neighbour · `→?` unknown                                 |
| **age**     | last heard: `now` · `5m` · `2h` · `3d`; green fresh, grey stale                 |
| **role**    | `CLI` client · `RTR` router · `RPT` repeater · `TRK` tracker · `SEN` sensor · `TAK` |

### Conversation

The thread view — a DM or a channel. The header repeats the node/channel row, messages fill
the middle, the compose bar sits at the bottom.

```
 SPb Gate         ▂▄▆█   →0   now   RTR
 ------------------------------------------
 13:58 > Are you around?             ✓     <- our message · delivery check
 [13:58 > Are you around?]                 <- framed quote of the original
 14:02 < yes! near the bridge              <- their reply to it
 14:03 > 👍
 _                                    RU   <- compose bar · input-mode badge
 Enter send  Fn+L lang  Fn+H keys  Esc drop
```

- **Every message** carries a compact local `HH:MM` (set your UTC offset in Settings) and a
  direction mark: `>` sent, `<` received. In channels received messages also show the
  sender's short name. Messages that arrive before the clock has synced are remembered by
  their uptime moment and get their real stamps backfilled the instant time arrives (within
  the same boot; across a power loss the arrival time is genuinely unknowable and stays blank).
- **Delivery**. A yellow dot means the node is waiting for confirmation. Check the time beside the status, especially if you have sent more than one message.
  - **Direct message**. A green ✓ and `Delivered to node` mean the recipient’s node acknowledged delivery. The app cannot tell whether the person read it. With `No ACK`, the message may still have arrived.
  - **Channel**. A green ✓ and `Relay heard` mean a neighbour repeated the packet. `No relay heard` means your node heard no repeat. Neither tells you how many people received it. A cyan ✓ marks an older, untracked broadcast.
  - **Retry a direct message**. At `Enter review retry`, press **Enter** to preview the latest failed DM. Check the recipient, time and text. **Esc** cancels. A second **Enter** resends it and may create a duplicate. If a late ACK arrives or the record disappears, the retry is cancelled.
  - If the local queue rejects a draft, the error, quote and text stay visible. **Enter** tries again. **Esc** discards the draft.
- **↑ / ↓** scroll the history — **hold to keep scrolling** (arrows auto-repeat everywhere,
  and so does backspace while erasing text); opening a thread auto-jumps to the first unread.
- **Scrolling past the top pages into the flash archive**: messages evicted from the live
  window aren't gone — the newest 256 land in an archive on internal flash, and ↑ at the top
  of the thread walks back through them 8 at a time. While the footer shows `History N/K`,
  **↓** moves forward and **Enter** returns to the latest messages. Typing also returns
  to the latest messages. The first key does not enter text. **Esc** leaves the chat.
  Deleting a chat also erases its archive.
- **Type** and hit **Enter** to send. **Fn+L** toggles the Cyrillic transliteration layer
  (the `RU`/`EN` badge on the compose bar; the choice persists). It's phonetic:
  `zh`→ж · `sh`→ш · `ch`→ч · `sch`→сч · `w`/`shch`→щ · `ya`→я · `yu`→ю · `yo`→ё · `ye`→э · `y`→ы ·
  `j`→й · `x`→ъ · `'`→ь · `h`→х · `c`→ц · `e`→е · `q`→я. **Tab** opens the emoji
  palette (~24 icons, arrows + Enter to insert; emoji render inline in text).
  For example, `Schyot` → «Счёт» and `Wuka` → «Щука». Since v1.1.1, use
  `w` (or `shch`) instead of `sch` for щ; `shh` stays шх (`Ashhabad` → «Ашхабад»).
  The same rules apply to node/channel name editors.
- **Fn+H** opens the complete two-page Cyrillic key map without changing the draft,
  quote or pending letter; **← / →** switch pages and **Esc** returns to the exact
  editor. Also available at **Settings → Device → RU keys**. Shift capitalizes the
  first letter of a combination (`Shch` → Щ, or simply `W`); digits and punctuation pass through.
- **Quote or react** — in the open conversation, press **←** for a quoted reply or **→** for a reaction.
  Use **↑ / ↓** to select a message, then press **Enter**. The selection stays on that message as new ones arrive.
  - **Reply** — type your reply and press **Enter** to send. If the original is still loaded, a framed excerpt appears above your reply.
  - **React** — choose an emoji with **← / →** and press **Enter** to send it. Reactions appear under the original message.
  - If the footer shows `No packet ID.`, the message lacks the packet ID needed for both actions. Select another message or press **Esc**.
- **Esc** goes back. While reading, the bottom right shows the Cardputer battery.

### Settings (long-press ESC anywhere)

Two levels: the top menu shows sections with a live preview of the key value; Enter opens
a section (or WiFi / MQTT / Radio directly), ESC steps back up.

| Section | Rows |
| ------- | ---- |
| **Node**   | **Name** and **Short** — the node's long/short names (text editor)         |
| **LoRa**   | **Region** (required on first boot) · **Preset** (LongFast, MediumFast, …) · **Frequency** (SX1262 override, 150–960 MHz; leave blank for automatic) · **Channel** (primary name; key kept) · **Role** (Client, Client Mute/Hidden, Router (Late), Repeater, Tracker, Sensor, TAK) · **Hops** (1–7) · **Power** (region-aware values up to the region maximum, including 26 dBm where supported) · **Rebroadcast** (All / Local only / Known only / Core ports only / None) |
| **WiFi**   | join a network (NTP time comes with it); enabling WiFi turns Bluetooth off |
| **MQTT**   | bridge the mesh to the internet: default public broker or your own         |
| **Device** | **UTC** — offset picker with city labels, drives all timestamps · **Clock** — the device time, `not set` until it syncs; type `HH:MM` to set it by hand when there's no phone, NTP or GPS node around (the clock resets on every reboot, and messages received while it's unset stay timeless) · **Screen** — auto-off timeout (15 s … 5 min or never; default 5 min) · **Font** — where the Unicode font came from (`flash` / `sd` / `off`), read-only |
| **Radio**  | **Onboard (Cap LoRa)** or **Companion via BLE** — see below                |

Use **↑/↓** to move the cursor. **Enter** edits a value or toggles a switch. Check the target in the header. After a WiFi or MQTT change, **Esc** saves and restarts the Cardputer. The Radio picker warns before a mode switch. If you use BLE and see the region picker on first boot, press **Esc** and choose **Radio → Companion via BLE**.

In **companion mode** the Node and LoRa sections show — and edit — **the linked node**
instead (see below); WiFi / MQTT / Device / Radio stay local to the Cardputer.

### Companion mode (Settings → Radio → Companion via BLE)

The Cardputer uses a compatible Meshtastic node over Bluetooth LE. You can keep the node’s firmware and leave the Cap off.
Disconnect the phone app first and keep it disconnected while the Cardputer uses the link.

1. **BLE scan** shows five rows at a time. Use **↑/↓** to browse up to eight results. For duplicate names, compare the selected address. **Enter** connects, **R** scans again and **Esc** opens Settings.
2. **BLE pairing** masks the digits. Use the six-digit PIN displayed or configured on the node. **Del** corrects a digit. Press **Enter** once all six digits are in.
3. **Syncing** means the link is up and contacts and channels are loading. Chats opens when the node is ready.

Select the current companion mode in **Settings → Radio** to check the connection, node ID, signal and external battery. **Esc** opens Chats and leaves the link active. After a drop, the Cardputer retries automatically. **R** retries now and **F** forgets the peer. Both keys are unavailable during connection and pairing.

You can edit the linked node after it connects and finishes syncing. The node applies name and channel edits live. Changes to its region, preset or frequency restart that node. Wait for reconnection.

> 📱 The node has a single Bluetooth slot — close the Meshtastic phone app while the
> Cardputer is linked, or they'll steal the connection from each other.

## Odds and ends

- **History survives reboots** — the message ring (with reactions and reply links) is
  persisted to flash, as are all settings.
- **Sound + light:** one beep + green LED flash for favourites, a blue flash for everyone
  else — never a buzz per packet.
- **Screen auto-off** cuts the whole display rail after the configured idle time. Any key
  wakes it (that key is swallowed); incoming messages don't light it up — the beep and the
  LED do the notifying, the unread badges are there when you wake it.
- **Broad Unicode glyph coverage:** messages and names in any BMP script (CJK, Greek,
  Hebrew, Arabic, …) render by code point; complex-script shaping and bidirectional layout
  are not implemented. Coverage also includes **the emoji blocks** (U+1F000–U+1FBFF — so reactions and messages from phone users
  render as Unifont glyphs instead of tofu boxes; invisible modifiers like variation
  selectors, ZWJ and skin tones are skipped) via GNU Unifont — the installer flashes it
  into a dedicated partition, no user action; esptool users write `unifont.bin` at
  `0x340000` or drop it on the SD card root. Latin and Cyrillic stay on the fast embedded
  font either way.
- **Phone app:** the stock Bluetooth API is untouched, so the official Meshtastic app pairs
  with the Cardputer like with any node — a passkey screen pops up (waking the display) with
  the PIN to type on the phone. WiFi turns Bluetooth off, as in stock.
- The header counts **nodes heard in the last 24 hours** from a flash-backed 2,048-entry
  identity ledger. It is independent of the smaller hot-list caps and replaces the oldest
  identity when full (until the clock syncs it falls back to the stored-identity count).
  The list itself shows the 200 most current nodes with full data; in companion mode it
  mirrors the 64 most recently heard while the header counts the linked node's whole DB
  from the sync stream.
- Other nodes' battery levels aren't stored by this build's compact node DB — only our own
  battery (header/footer) and, in companion mode, the linked node's.
