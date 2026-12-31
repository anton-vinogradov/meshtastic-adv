#pragma once

#include "AdvDisplay.h"
#include "AdvExtDisplay.h"
#include "AdvKeyboard.h"
#include "concurrency/OSThread.h"
#include "mesh/PhoneAPI.h"
#include <cstddef>
#include <cstdint>

namespace advui
{

enum class SendFailure : uint8_t {
    NONE = 0,
    LINK_DOWN,
    QUEUE_FULL,
    ENCODE_FAILED,
    RADIO_REJECTED,
};

/**
 * Our own UI layer, replacing the stock graphics::Screen — additive overlay.
 *
 * Runs as an OSThread (scheduler-driven, no main-loop edits). Screens:
 *  - splash (branded boot screen while the mesh comes up)
 *  - node list: unread first; Smart uses favourites -> hops -> freshness
 *  - contact picker (ESC / type): query bar + filtered node list, a moving
 *    selection cursor (up/down), Enter opens the node
 *  - node view (per-node detail; the future conversation lives here)
 * Keyboard input comes from our own AdvKeyboard (TCA8418), polled here.
 */
class AdvUI : public concurrency::OSThread
{
  public:
    AdvUI();
    /// Entry point for AdvRxModule: a decoded mesh packet (wrapped as FromRadio),
    /// delivered on the main thread. Replaces the old PhoneAPI queue drain.
    void onMeshPacket(const meshtastic_FromRadio &fr);

  protected:
    int32_t runOnce() override;

  private:
    enum Mode : uint8_t {
        MODE_CHATS, // home: recent conversations with previews
        MODE_NODES,
        MODE_PICKER,
        MODE_NODE,
        MODE_COMPOSE,
        MODE_SETNAME,
        MODE_SETTINGS,
        MODE_PICKLIST,
        MODE_REBOOT,
        MODE_EMOJI,
        MODE_NETPAGE, // WiFi / MQTT sub-settings page
        MODE_BLESCAN, // companion: find a Meshtastic node over BLE
        MODE_BLEPIN,  // companion: enter the pairing PIN shown on the node
        MODE_BLELINK, // companion: link status (connecting/pairing/connected)
        MODE_BTPIN,   // local: show the PIN a pairing phone must enter (we ARE the node)
        MODE_INPUTHELP
    };

    struct Conv {         // a recent conversation (a channel or a node DM)
        bool isChan;
        uint8_t ch;       // channel index (isChan)
        uint32_t node;    // peer node num (!isChan)
        int lastIdx;      // ring index of its most recent message
        int order;        // arrival order of that message (higher = more recent)
    };

    void initHardware();
    void drawSplash();
    void drawKbMissing(); // wrong-device notice (no TCA8418 on the bus)
    void drawNodeList();
    void drawPicker();
    void drawNode();
    void extInit();
    void extStop();
    void pushFrame(); // finished frame -> built-in panel, and the external one when on
    void drawAbout(lgfx::LGFXBase *g);
    void drawSettings();
    void openSetting(int item); // dispatch a settings item (flat index) to its editor/picker
    void drawSetName();
    void drawPickList();
    void drawReboot();
    void drawEmoji();
    void openInputHelp();
    void drawInputHelp();
    void drawNetPage();        // WiFi / MQTT sub-settings
    void drawBleScan();        // companion: node scan list
    void drawBlePin();         // companion: pairing-PIN entry
    void drawBleLink();        // companion: link status
    void drawBtPin();          // local: passkey for a phone pairing with us
    void drawChats();          // home: recent conversations
    void buildConversations(); // fill conv[]/convCount, newest first
    void openConv(int i);      // open conversation conv[i]
    void deleteConversation(const Conv &c); // drop all its messages from the ring
#ifdef ADVUI_SCREENSHOT
    void screenshot(const char *name); // dump the current canvas over serial
    void runDemoDump();                // render each screen with sample data + dump, then reboot
#endif
#ifdef ADVUI_HIL
    const char *hilModeName() const;
    void hilState();       // machine-readable state for host assertions
    void hilReactionState(); // on-demand reaction identity diagnostics (kept out of hot Q path)
    void hilMemoryState(); // on-demand persistence/heap diagnostics
    void hilFrameDigest(); // cheap visual assertion without transferring a full frame
    void hilHome();        // deterministic, non-persistent navigation reset
    void hilInject(const uint8_t *bytes, uint16_t len); // real FromRadio protobuf ingress
    void hilInjectCompanion(const uint8_t *bytes, uint16_t len); // stock BLE config-stream ingress
    void hilClearData();   // erase all HIL-namespaced fixture/config files
    void hilPersist();     // force the HIL message store to disk for reboot tests
    void hilLoadLegacyStore(); // write/load a synthetic AVS4 migration fixture
    void hilSeenSaturation(); // prove a full recency ledger admits a fresh sender
    void hilSeedFavouriteNodes(); // deterministic two-node list for key-repeat assertions
#endif
    bool applyName(); // returns true if it scheduled a reboot (frequency/channel)
    void applyLoRa(int target, int value);
    bool rebuildFiltered();
    void rememberListRow();
    uint32_t focusedNode = 0;
    int focusedChannel = -1;
    bool chatFocus = false, chatLost = false;
    int buildNodeList(uint16_t *out, int max, const char *query);
    int buildChannels(const char *query);
    void drawListKeys(lgfx::LGFXBase *g, bool search);
    void drawChannelRow(int chIdx, int y);
    void openEntry(int s); // open the combined-list entry at index s (channel or node)
    int firstUnreadIdx();  // ring index of the first unread message in the open thread, or -1
    uint32_t nodeNumAt(int i);
    void favNode(uint32_t num, bool on);
    void favEntry(int s, bool on);
    void favSelectedEntry(bool on); // keep the cursor bound to the same row after favourite sorting
    bool handleFromRadio(const meshtastic_FromRadio &fr); // true only when visible message state changed
    SendFailure sendMessage(uint32_t to, const char *text, uint32_t replyId = 0);
    SendFailure sendChannel(int chIdx, const char *text, uint32_t replyId = 0);
    SendFailure sendReaction(int msgIdx, const char *label); // tapback on g_msgs[msgIdx]
    bool inThread(uint32_t from, uint32_t to, uint8_t channel) const;
    int matchedFromNewest(int back); // ring index of the thread's back-th newest message
    void handleKey(char c);
    void screenSleep(); // cut the display power rail (auto-off)
    void screenWake();  // rail up + full panel re-init

    AdvDisplay display;
    AdvKeyboard kb;
    lgfx::LGFX_Sprite canvas{&display}; // off-screen frame buffer

    Mode mode = MODE_CHATS;
    Mode inputHelpReturn = MODE_CHATS;
    uint8_t inputHelpPage = 0;
    char query[24] = {0};
    uint8_t queryLen = 0;

    static constexpr int kMaxFiltered = 150; // all nodes in the supported onboard hot store
    uint16_t filtered[kMaxFiltered] = {}; // node DB indices, sorted + query-matched (picker)
    int filteredCount = 0;
    uint8_t chanList[8] = {}; // enabled channel indices shown above the nodes
    int chanCount = 0;
    static constexpr int kMaxConv = 32;
    Conv conv[kMaxConv] = {}; // recent conversations (MODE_CHATS)
    int convCount = 0;
    int sel = 0;          // cursor into the current list (chats / combined nodes+channels)
    int scrollTop = 0;    // first visible row
    uint32_t selectedNum = 0; // node chosen with Enter (MODE_NODE)
    int selectedChannel = -1; // >= 0 when the open thread is a channel (else a node DM)
    int chatScroll = 0;       // thread view: lines scrolled up from the bottom (0 = newest)
    int chatAnchorMsgIdx = -1; // on open: ring index to scroll to (first unread), -1 = bottom
    // Flash-archive depth: the thread renders ONE continuous timeline — a staged
    // slice of up to 8 archived messages followed by the live ring whenever the
    // slice touches the seam. Scrolling at the window edges slides it deeper or
    // back toward live; the view anchor below keeps the reading position still
    // across slides, so there are no page swaps to see.
    int histDepth = 0;    // archived messages included above the seam (0 = live only)
    int histCount = 0;    // messages currently staged in g_arch
    bool histSeam = true; // staged slice touches the live seam (live part rendered too)
    int histAvail = -1;   // archive matches for the open thread; -1 = not counted yet (lazy)
    bool chatAtTop = false; // the last draw was clamped at the top of the thread
    // While scrolled up, the view anchors to a MESSAGE, not to a bottom distance:
    // arrivals/evictions and window slides rebuild the lines, and without this
    // the content slides under the reader and the scrollbar "breathes" the view.
    uint32_t viewAnchorId = 0; // packet id of the message at the view top (0 = none)
    int viewAnchorOff = 0;     // view-top line offset from that message's first line
    int lastDrawScroll = 0;    // chatScroll at the end of the last draw (user-delta base)
    void histStage(int depth); // stage the archive slice for this depth into g_arch
    void histExit();           // back to the pure live view
    bool selectMessage(int back);
    int resolveSelection();
    int failedDM(uint32_t packetId = 0);
    void drawRetry(lgfx::LGFXBase *g);
    uint32_t retryId = 0;
    bool retryShown = false;
    uint32_t pickId = 0, pickFrom = 0;
    int pickStart = 0;
    int reactSel = -1;        // >= 0: picking a message (0 = newest, counts back)
    bool pickReply = false;   // the pick is for a reply (LEFT) rather than a reaction (RIGHT)
    bool reactStrip = false;  // the quick-reaction strip is open
    int reactPick = 0;        // cursor within the strip
    uint32_t pendingReplyId = 0; // compose sends as a reply to this packet id
    char replyPrev[36] = {0};    // snippet of the quoted message for the compose bar
    int emojiSel = 0;         // emoji picker cursor (MODE_EMOJI)
    Mode emojiReturn = MODE_COMPOSE; // where ESC in the emoji picker returns
    Mode nodeReturn = MODE_NODES; // where the node view returns on ESC (home or picker)

    char msgBuf[200] = {0};   // compose buffer (MODE_COMPOSE)
    uint8_t msgLen = 0;
    char pendingLat = 0;      // last Latin letter that may still start a digraph (sh/ya/...)
    SendFailure sendFailure = SendFailure::NONE; // last rejected send; compose stays intact

    // Shared text-editor buffer (MODE_SETNAME). Sized for the LONGEST field it
    // ever edits, not for node names: the WiFi/MQTT pages reuse this editor and
    // editMax() allows up to 63 chars there (wifi_psk[65], mqtt address[64]).
    // At 25 bytes a long password overran the struct and was silently truncated
    // to 24 chars on save — the saved credential then never matched.
    char nameBuf[65] = {0};
    uint8_t nameLen = 0;
    int editTarget = 0;       // MODE_SETNAME target: 0 long name, 1 short, 2 frequency, 3 channel
    Mode nameReturn = MODE_SETTINGS; // where the name editor returns on save/cancel
    int setSel = 0;           // settings-menu cursor (MODE_SETTINGS)
    int setScroll = 0;        // first visible settings row (scrollable)
    int setSection = -1;      // open settings section (-1 = the top-level menu)
    int netPage = 0;          // MODE_NETPAGE: 0 = WiFi, 1 = MQTT
    int netSel = 0;           // cursor within the net page
    int netScroll = 0;        // first visible net-page row
    bool netDirty = false;    // net config changed -> save + reboot on exit
    int pickTarget = 0;       // MODE_PICKLIST: 0 = region, 1 = preset
    int pickOriginal = -1;
    bool firstRegion = false;
    char initialRadioText[12] = {}; // channel or formatted frequency, including terminator
    bool sameRadioText() const;
    bool sameRadioPick() const;
    int pickSel = 0;          // list-picker cursor
    int pickScroll = 0;       // first visible list-picker row

    int bleSel = 0;               // cursor in the BLE scan list
    char displayedAddr[18] = {};
    uint8_t displayedType = 0;
    char pinBuf[8] = {0};         // pairing-PIN entry (MODE_BLEPIN)
    uint8_t pinLen = 0;
    bool bleAttemptArmed = false; // crash-guard flag file is on disk for this attempt
    uint32_t bleRetryMs = 0;      // last auto-reconnect attempt (backoff timer)
    bool linkJumped = false;      // already auto-jumped to Chats for this link session
    bool companionEntered = false; // jumped to the scan screen after the splash yet
    bool deleteFailed = false;
    bool confirmDel = false;       // Del arms; Enter confirms the captured identity
    Conv pendingDelete = {};
    Mode btPinReturn = MODE_CHATS; // where the phone-pairing PIN screen returns

    bool inited = false;
    bool kbMissing = false; // no TCA8418 found: show the wrong-device notice
    bool screenOn = true;        // display rail up; false = auto-off engaged
    uint32_t lastActivityMs = 0; // last key press, for the auto-off timer
    bool uiDirty = true;         // something changed since the last frame -> redraw
    Mode lastDrawnMode = MODE_CHATS; // catches mode flips from non-key paths
    uint32_t lastDrawMs = 0;     // periodic refresh (battery %, ages) every ~10 s
    bool haveCanvas = false;
    bool splashDone = false;
    bool announced = false; // sent our early boot NodeInfo announce yet
    bool regionPrompted = false; // opened the first-boot region picker yet
    uint32_t bootMs = 0;
};

void advuiSetup();
void advuiFavouriteChanged(uint32_t nodeNum, bool favourite); // NodeDB/phone writes join the portable ADV profile
bool advuiRestoreFavourite(uint32_t nodeNum, bool current); // reconcile discovered nodes after profile load

} // namespace advui
