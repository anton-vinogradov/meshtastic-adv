import hashlib
import importlib.util
import json
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("hil_runner", ROOT / "scripts/hil.py")
hil = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = hil
SPEC.loader.exec_module(hil)


class HilRunnerTests(unittest.TestCase):
    def test_optional_radio_diagnostic_is_explicit_and_fail_closed(self):
        state = {"v": "1", "present": "0", "uptime": "2200"}
        self.assertEqual(hil.require_radio_presence(state, False), state)
        with self.assertRaises(hil.HilError):
            hil.require_radio_presence(state, True)
        for invalid in ({}, {**state, "present": "yes"}, {**state, "uptime": "?"}, {**state, "v": "2"}):
            with self.subTest(invalid=invalid), self.assertRaises(hil.HilError):
                hil.require_radio_presence(invalid)

    def test_fixture_radio_expectation_requires_a_boolean(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            for value in (False, True, 0, 1, "false", None):
                fixture = {"schema": 2, "devices": {"dut": {
                    "usb_serial": "AA:BB:CC:DD:EE:FF", "expected_radio_present": value,
                }}}
                path.write_text(json.dumps(fixture))
                if isinstance(value, bool):
                    self.assertEqual(hil.load_fixture(path)["devices"]["dut"]["expected_radio_present"], value)
                else:
                    with self.assertRaises(hil.HilError):
                        hil.load_fixture(path)

    def local_full_run(self, *args, **kwargs):
        """Exercise local defaults without inheriting the CI process identity."""
        with mock.patch.dict(hil.os.environ, {"GITHUB_ACTIONS": ""}):
            return hil.full_run(*args, **kwargs)

    def test_every_overlay_patch_is_syntactically_valid(self):
        patches = sorted((ROOT / "overlay/patches").glob("*.patch"))
        self.assertTrue(patches)
        for patch in patches:
            with self.subTest(patch=patch.name):
                subprocess.run(
                    ["git", "apply", "--numstat", str(patch)],
                    cwd=ROOT,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    check=True,
                    text=True,
                )

    @staticmethod
    def production_fixture() -> dict[str, object]:
        return {
            "schema": 2,
            "devices": {
                "dut": {
                    "usb_serial": "AA:BB:CC:DD:EE:FF",
                    "production_wifi": {
                        "host": "192.0.2.20",
                        "port": 4403,
                        "expected_node_id": "!aabbccdd",
                        "min_nodes": 32,
                    },
                }
            },
        }

    @staticmethod
    def phoneapi_interface(
        *, node: int = 0xAABBCCDD, environment: str = hil.RELEASE_ENV,
        has_wifi: bool = True, reported_nodes: int = 40, received_nodes: int = 40,
        reboot_count: int = 7,
    ) -> SimpleNamespace:
        connected = mock.Mock()
        connected.is_set.return_value = True
        return SimpleNamespace(
            isConnected=connected,
            myInfo=SimpleNamespace(
                my_node_num=node,
                pio_env=environment,
                nodedb_count=reported_nodes,
                reboot_count=reboot_count,
            ),
            metadata=SimpleNamespace(hasWifi=has_wifi),
            nodesByNum={index: {} for index in range(received_nodes)},
            close=mock.Mock(),
            sendText=mock.Mock(),
            localNode=SimpleNamespace(writeConfig=mock.Mock(), writeChannel=mock.Mock()),
        )

    @staticmethod
    def flash_layout() -> hil.FlashLayout:
        return hil.FlashLayout(
            app_offset=0x10000,
            app_size=0x330000,
            filesystem_offset=0x670000,
            filesystem_size=0x180000,
            partition_table_sha256="1" * 64,
        )

    @staticmethod
    def recovery_files(root: Path, *, fill: int = 0) -> tuple[Path, Path, Path, Path]:
        backup = root / "config-before.yaml"
        backup.write_bytes(
            b"channel_url: secret\nconfig:\nmodule_config:\nowner: fixture\n"
            b"  privateKey: 1234567890abcdef\n"
        )
        backup.chmod(0o600)
        app = root / "release.bin"
        app_payload = b"\xe9" + bytes([fill]) * (64 * 1024 - 1)
        app.write_bytes(app_payload)
        factory = root / "release.factory.bin"
        payload = bytearray(0x10000 + len(app_payload))
        payload[0] = 0xE9
        entries = (
            (1, 2, 0x9000, 0x5000, b"nvs"),
            (1, 0, 0xE000, 0x2000, b"otadata"),
            (0, 0x10, 0x10000, 0x330000, b"app0"),
            (1, 0x82, 0x670000, 0x180000, b"spiffs"),
        )
        for index, (partition_type, subtype, offset, size, label) in enumerate(entries):
            start = hil.PARTITION_TABLE_OFFSET + index * hil.PARTITION_ENTRY_BYTES
            payload[start:start + hil.PARTITION_ENTRY_BYTES] = struct.pack(
                "<HBBII16sI", hil.PARTITION_MAGIC, partition_type, subtype,
                offset, size, label.ljust(16, b"\0"), 0,
            )
        payload[0x10000:0x10000 + len(app_payload)] = app_payload
        factory.write_bytes(payload)
        filesystem = root / "filesystem-before.bin"
        filesystem.write_bytes(bytes([fill]) * 0x180000)
        filesystem.chmod(0o600)
        return backup, app, factory, filesystem

    def test_init_writes_identity_fixture_owner_only(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fixture.json"
            output.write_text("stale")
            output.chmod(0o644)
            with mock.patch.object(
                sys,
                "argv",
                ["hil.py", "init", "--dut", "02:11:22:33:44:55", "--output", str(output)],
            ):
                self.assertEqual(hil.main(), 0)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)

    def test_kick_device_waits_past_real_boot_and_discards_boot_logs(self):
        device = {"usb_serial": "AA:BB:CC:DD:EE:FF", "port": "/dev/tty-test"}
        handle = mock.Mock()
        serial = SimpleNamespace(Serial=mock.Mock(return_value=handle))
        with (
            mock.patch.object(hil, "require_serial", return_value=(serial, None)),
            mock.patch.object(hil, "wait_for_usb_serial", return_value=device),
            mock.patch.object(hil.time, "monotonic", side_effect=[10.0, 10.5, 15.0, 29.9, 30.0]),
        ):
            self.assertEqual(hil.kick_device(device["usb_serial"]), device)

        self.assertGreaterEqual(hil.USB_BOOT_SETTLE_SECONDS, 20.0)
        handle.open.assert_called_once_with()
        self.assertEqual(handle.read.call_args_list, [mock.call(512), mock.call(512), mock.call(512)])
        handle.close.assert_called_once_with()
        self.assertEqual(handle.port, device["port"])
        self.assertEqual(handle.timeout, 0.25)

    def test_hil_firmware_forces_all_live_packet_egress_off(self):
        variant = (ROOT / "overlay/variants/esp32s3/m5stack_cardputer_adv_advui/platformio.ini").read_text()
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        production, hil_variant = variant.split("[env:m5stack-cardputer-adv-advui-hil]", 1)
        self.assertNotIn("ADVUI_HIL", production)
        self.assertIn("-D ADVUI_HIL", hil_variant)
        self.assertNotIn("USERPREFS_LORA_TX_DISABLED", variant)
        self.assertNotIn("USERPREFS_NETWORK_WIFI_ENABLED", variant)
        self.assertIn("advui-inject-hil-rx-only", sync)
        self.assertIn("advui-inject-hil-no-mqtt-init", sync)
        self.assertIn("advui-inject-hil-no-wifi-init", sync)
        self.assertIn("grep -c 'advui-inject-hil-network-silence'", sync)
        self.assertIn("HAS_UDP_MULTICAST \\&\\& !defined(ADVUI_HIL)", sync)
        healing = source.split("// Nameless-node healing.", 1)[1].split("// First-boot onboarding:", 1)[0]
        self.assertIn("#ifndef ADVUI_HIL", healing)
        self.assertIn("nodeInfoModule->sendOurNodeInfo", healing)

    def test_phoneapi_prefetch_never_allocates_from_fragmented_heap(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        patch = (ROOT / "overlay/patches/phoneapi-fixed-node-prefetch.patch").read_text()

        self.assertIn("phoneapi-fixed-node-prefetch.patch", sync)
        self.assertEqual(sync.count("advui-inject-fixed-node-prefetch"), 3)
        self.assertIn("if (nodeInfoForPhone.num == 0)", patch)
        self.assertIn("nodeInfoForPhone = TypeConversions::ConvertToNodeInfo(nextNode)", patch)
        self.assertIn("+        resetReadIndex();", patch)
        added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        own_node = added.split("readIndex shares the lifecycle lock", 1)[1].split("if (config_nonce", 1)[0]
        self.assertLess(own_node.index("LockGuard guard"), own_node.index("readNextMeshNode(readIndex)"))
        self.assertNotIn("+    std::array", patch)
        self.assertNotIn("+    std::deque", patch)
        self.assertNotIn("+    std::vector", patch)
        self.assertNotIn("+    meshtastic_NodeInfo", patch)
        self.assertNotIn("+        resetReadIndex();\n+        unobserve", patch)
        self.assertNotIn("nodeInfoQueue", "\n".join(line for line in patch.splitlines() if line.startswith("+")))
        self.assertNotIn("+    std::deque<meshtastic_NodeInfo>", patch)
        self.assertNotIn("+            nodeInfoQueue.push_back", patch)
        self.assertNotIn("+                nodeInfoQueue.pop_front", patch)
        self.assertNotIn("onNowHasData(0)", added)

    def test_hil_cannot_persist_its_truncated_nodedb(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        patch = (ROOT / "overlay/patches/nodedb-hil-preserve-cache.patch").read_text()
        isolated = (ROOT / "overlay/patches/nodedb-hil-isolated-cache.patch").read_text()
        self.assertIn("nodedb-hil-preserve-cache.patch", sync)
        self.assertIn("nodedb-hil-isolated-cache.patch", sync)
        self.assertIn("advui-inject-hil-preserve-nodedb", patch)
        body = patch.split("bool NodeDB::saveNodeDatabaseToDisk()", 1)[1]
        guard = body.split("#endif", 1)[0]
        self.assertIn("#ifdef ADVUI_HIL", guard)
        self.assertIn("return true", guard)
        self.assertIn("advui-inject-hil-isolated-nodedb", isolated)
        self.assertIn('"/prefs/nodes_hil.proto"', isolated)
        hil_branch = isolated.split("#ifdef ADVUI_HIL", 1)[1].split("#else", 1)[0]
        self.assertNotIn('"/prefs/nodes.proto"', hil_branch)

    def test_optional_audio_and_ble_paths_fail_soft_without_heap_churn(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        audio = (ROOT / "overlay/patches/audio-rtttl-failsoft.patch").read_text()
        ble = (ROOT / "overlay/src/advui/AdvBle.cpp").read_text()
        ui = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        self.assertIn("audio-rtttl-failsoft.patch", sync)
        self.assertGreaterEqual(audio.count("std::nothrow"), 4)
        self.assertGreaterEqual(audio.count("catch (const std::bad_alloc &)"), 3)
        begin_rttl = audio.split("void beginRttl", 1)[1].split("// Also handles", 1)[0]
        read_aloud = audio.split("void readAloud", 1)[1].split("protected:", 1)[0]
        init_output = audio.split("void initOutput", 1)[1].split("std::unique_ptr<AudioGeneratorRTTTL>", 1)[0]
        self.assertIn("catch (const std::bad_alloc &)", begin_rttl)
        self.assertIn("catch (const std::bad_alloc &)", read_aloud)
        self.assertIn("catch (const std::bad_alloc &)", init_output)
        self.assertIn("!i2sRtttl->begin", audio)
        self.assertLess(init_output.index("next->SetGain"), init_output.index("audioOut = std::move(next)"))
        self.assertIn("catch (const std::bad_alloc &)", ble)
        self.assertIn("g_client->deleteServices()", ble)
        self.assertIn("parseBleAddress(g_connAddr, peerOctets)", ble)
        self.assertNotIn("std::string(g_connAddr)", ble)
        ble_init = ble.split("bool bleCompanionInit()", 1)[1].split("void bleScanStart()", 1)[0]
        self.assertIn("catch (const std::bad_alloc &)", ble_init)
        self.assertIn("g_bleInitFailed = true", ble_init)
        self.assertIn("free(g_buffers)", ble_init)
        self.assertIn("g_rxQueue = nullptr", ble_init)
        self.assertLess(ble_init.index("if (g_bleInitFailed)"), ble_init.index("if (!initQueues())"))
        reset = ble.split("void resetCompanionState()", 1)[1].split("// my_info is the boundary", 1)[0]
        self.assertNotIn("initQueues()", reset)
        self.assertIn("g_buffers != nullptr", reset)
        hil_clear = ble.split("void bleHilClearState()", 1)[1].split("void bleHilReleaseState()", 1)[0]
        self.assertIn("initQueues()", hil_clear)
        self.assertNotIn("std::stable_sort", ui)
        self.assertIn("kSeenHotCap = 150", ui)
        self.assertNotIn("hotId[266]", ui)
        self.assertNotIn("WiFi.localIP().toString()", ui)
        self.assertIn("const IPAddress ip = WiFi.localIP();", ui)
        ext_init = ui.split("void AdvUI::extInit()", 1)[1].split("void AdvUI::extStop()", 1)[0]
        self.assertIn("catch (const std::bad_alloc &)", ext_init)
        self.assertIn("if (!next->init())", ext_init)
        self.assertLess(ext_init.index("new (std::nothrow) AdvExtDisplay"), ext_init.index("g_ext = next"))
        screen_wake = ui.split("void AdvUI::screenWake()", 1)[1].split("void AdvUI::initHardware()", 1)[0]
        self.assertIn("if (!display.init())", screen_wake)
        self.assertIn("screenOn = false", screen_wake)

    def test_optional_sd_font_and_atomic_files_fail_soft_on_oom(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        font = (ROOT / "overlay/src/advui/AdvFont.cpp").read_text()
        safe_file = (ROOT / "overlay/patches/safefile-oom-failsoft.patch").read_text()
        save_result = (ROOT / "overlay/patches/saveproto-commit-result.patch").read_text()

        load = font.split("void sdFontLoadFromSd()", 1)[1].split("const char *sdFontState()", 1)[0]
        self.assertIn("catch (const std::bad_alloc &)", load)
        self.assertIn('releaseSdFont("sd no memory")', load)
        self.assertLess(load.index("g_cache ="), load.index("g_ready = true"))
        self.assertIn("safefile-oom-failsoft.patch", sync)
        self.assertIn("saveproto-commit-result.patch", sync)
        self.assertGreaterEqual(safe_file.count("catch (const std::bad_alloc &)"), 2)
        self.assertIn("concurrency::LockGuard g(spiLock)", safe_file)
        self.assertIn("filenameTmp.length() != strlen(filename)", safe_file)
        self.assertNotIn("spiLock->lock()", "\n".join(
            line[1:] for line in safe_file.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ))
        self.assertIn("return okay && writeSucceeded", save_result)
        self.assertIn("bool writeSucceeded = false", save_result)

    def test_all_advui_file_handles_fail_soft_on_fragmented_heap(self):
        ui = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        node_cap = (ROOT / "overlay/src/advui/AdvNodeCap.cpp").read_text()

        helper = ui.split("File openAdvFile", 1)[1].split("// LovyanGFX wrapper", 1)[0]
        self.assertIn("catch (const std::bad_alloc &)", helper)
        self.assertIn("return FSCom.open(path, mode)", helper)
        self.assertEqual(ui.count("FSCom.open("), 1)
        self.assertGreaterEqual(ui.count("openAdvFile("), 24)
        self.assertIn("catch (const std::bad_alloc &)", node_cap)
        self.assertIn("cached = 32", node_cap.split("catch (const std::bad_alloc &)", 1)[1])

    def test_future_satellite_save_oom_cleanup_cannot_allocate(self):
        patch = (ROOT / "overlay/patches/nodedb-oom-save.patch").read_text()
        catch = patch.split("catch (const std::bad_alloc &)", 1)[1]
        self.assertIn("decltype(nodeDatabase.positions){}.swap", catch)
        self.assertIn("decltype(nodeDatabase.status){}.swap", catch)
        self.assertNotIn("shrink_to_fit", "\n".join(
            line[1:] for line in catch.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ))

    def test_wifi_phoneapi_allocations_fail_soft_under_fragmented_heap(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        patch = (ROOT / "overlay/patches/serverapi-oom-failsoft.patch").read_text()
        self.assertIn("serverapi-oom-failsoft.patch", sync)
        self.assertIn("advui-inject-serverapi-oom-failsoft", patch)
        self.assertIn("advui-inject-wifi-listener-oom-failsoft", patch)
        self.assertGreaterEqual(patch.count("new (std::nothrow)"), 2)
        self.assertGreaterEqual(patch.count("catch (const std::bad_alloc &)"), 2)
        self.assertIn("client.stop();", patch)
        self.assertIn("delete next;", patch)
        self.assertLess(patch.index("next->init();"), patch.index("apiPort = next;"))
        self.assertIn("apiPort = nullptr;", patch)
        self.assertNotIn("openAPI.reset(new T(client))", "\n".join(
            line[1:] for line in patch.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ))

    def test_http_allocations_disable_only_the_web_ui_on_oom(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        patch = (ROOT / "overlay/patches/webserver-oom-failsoft.patch").read_text()
        handler = (ROOT / "overlay/patches/contenthandler-oom-raii.patch").read_text()
        handler_added = "\n".join(
            line[1:] for line in handler.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        self.assertIn("webserver-oom-failsoft.patch", sync)
        self.assertIn("contenthandler-oom-raii.patch", sync)
        self.assertIn("advui-inject-webserver-oom-failsoft", patch)
        self.assertIn("catch (const std::bad_alloc &)", patch)
        self.assertIn("insecureServer->stop();", patch)
        self.assertIn("isWebServerReady = false;", patch)
        self.assertIn("HTTPServer(80, MAX_HTTPS_CONNECTIONS)", patch)
        self.assertNotIn("ESP.restart()", patch)
        self.assertIn("std::unique_ptr<HTTPBodyParser> parser", handler)
        self.assertIn("parser.reset(new HTTPMultipartBodyParser(req))", handler)
        self.assertNotIn("delete parser", handler_added)
        self.assertIn("concurrency::LockGuard guard(spiLock)", handler)
        self.assertNotIn("spiLock->lock()", handler_added)
        self.assertNotIn("spiLock->unlock()", handler_added)

    def test_stream_patch_recovers_known_generated_residue_only(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        self.assertIn("stream_retained_ready()", sync)
        self.assertIn('SC_H="$FW/src/SerialConsole.h"', sync)
        self.assertIn("grep -q 'StreamFrameWriter frameWriter' \"$SC_H\"", sync)
        self.assertNotIn('"$SC".h', sync)
        self.assertIn('rm -f -- "$FRAME_WRITER" "$FRAME_WRITER_H" "$USB_SESSION_STREAM"', sync)
        self.assertIn("--include=src/mesh/StreamFrameWriter.cpp", sync)
        self.assertIn("--include=src/mesh/UsbSessionStream.h", sync)
        self.assertNotIn('rm -rf -- "$FRAME_WRITER"', sync)

    def test_phoneapi_other_config_memory_is_bounded(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        patch = (ROOT / "overlay/patches/phoneapi-bounded-memory.patch").read_text()
        added = "\n".join(
            line[1:] for line in patch.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )

        self.assertIn("phoneapi-bounded-memory.patch", sync)
        self.assertEqual(sync.count("advui-inject-bounded-phone-memory"), 2)
        self.assertIn("releaseFilesManifest(filesManifest);", patch)
        self.assertIn("filesManifestPrepared = false;", patch)
        self.assertIn("if (!filesManifestPrepared", patch)
        self.assertLess(
            patch.index("case STATE_SEND_FILEMANIFEST"),
            patch.rindex('filesManifest = getFiles("/"'),
        )
        manifest_catch = patch.split("catch (const std::bad_alloc &)", 1)[1]
        self.assertIn("releaseFilesManifest(filesManifest);", manifest_catch)
        self.assertIn("File manifest omitted: heap allocation failed", manifest_catch)
        self.assertLess(
            patch.rindex('filesManifest = getFiles("/"'),
            patch.index("catch (const std::bad_alloc &)"),
        )
        self.assertIn("#include <new>", patch)
        self.assertIn("uint32_t lastPortNumToRadio[RATE_LIMIT_SLOT_COUNT]", patch)
        self.assertIn("default:\n+        return nullptr;", patch)
        self.assertIn("if (lastPortTimestamp)\n+        *lastPortTimestamp = millis();", patch)
        self.assertNotIn("unordered_map", added)
        self.assertNotIn("lastPortNumToRadio[p.decoded.portnum]", added)

    def test_streamapi_retains_partial_frames_on_nonblocking_transports(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        patch = (ROOT / "overlay/patches/streamapi-bounded-writes.patch").read_text()
        retained = (ROOT / "overlay/patches/streamapi-retained-nonblocking-writes.patch").read_text()

        self.assertIn("streamapi-bounded-writes.patch", sync)
        self.assertEqual(sync.count("advui-inject-bounded-stream-writes"), 2)
        self.assertIn("streamapi-retained-nonblocking-writes.patch", sync)
        self.assertIn("STREAM_WRITE_BUDGET_MSEC 100", patch)
        self.assertIn("Throttle::isWithinTimespanMs(started, STREAM_WRITE_BUDGET_MSEC)", patch)
        self.assertIn("if (len != 0 && !emitTxBuffer(len))", patch)
        self.assertIn("if (writeStream())", patch)
        self.assertIn("finishPendingFrame()", retained)
        self.assertIn("pendingFrameOffset += written", retained)
        self.assertIn("MSG_DONTWAIT", retained)
        self.assertIn("#ifdef ARCH_ESP32", retained)
        self.assertIn("HWCDC::isConnected()", retained)
        self.assertIn("delegate.availableForWrite()", retained)
        self.assertIn("frameWriter.reset()", retained)
        self.assertIn("resetStreamInput()", retained)
        self.assertIn("if (!canWrite)", retained)
        self.assertIn("draining ? 50 : 1", retained)
        self.assertNotIn("setTxTimeoutMs(0)", retained)
        self.assertIn("Serial.setTxTimeoutMs(1)", sync)
        self.assertNotIn("Serial.setTxTimeoutMs(0)", sync)
        self.assertNotIn(
            "Serial.setTxTimeoutMs(0)",
            (ROOT / "overlay/src/advui/AdvUI.cpp").read_text(),
        )
        self.assertNotIn("advui-inject-txto", sync)

    def test_nodedb_reserves_exact_capacity_before_decode(self):
        sync = (ROOT / "scripts/sync-overlay.sh").read_text()
        patch = (ROOT / "overlay/patches/nodedb-reserve-before-decode.patch").read_text()

        self.assertIn("nodedb-reserve-before-decode.patch", sync)
        self.assertEqual(sync.count("advui-inject-nodedb-reserve"), 2)
        self.assertIn("+    nodeDatabase.nodes.clear();", patch)
        self.assertIn("+    nodeDatabase.nodes.reserve(MAX_NUM_NODES);", patch)
        self.assertLess(patch.index("nodes.reserve(MAX_NUM_NODES)"), patch.index("auto state = loadProto"))
        self.assertIn("vec->size() < MAX_NUM_NODES", patch)
        self.assertIn("if (!pb_decode(istream, meshtastic_NodeInfoLite_fields, &node))", patch)
        self.assertIn("+                return false;", patch)
        self.assertIn("state != LoadFileResult::LOAD_SUCCESS", patch)
        added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        default_db = added.split("Reuse an exact-capacity buffer", 1)[1].split("advui-inject-nodedb-reserve", 1)[0]
        self.assertIn("nodeDatabase.nodes.resize(MAX_NUM_NODES)", default_db)
        self.assertNotIn("std::vector<meshtastic_NodeInfoLite>(MAX_NUM_NODES)", default_db)

    def test_demo_network_frames_do_not_mutate_live_engine_config(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        body = source.split("void AdvUI::runDemoDump()", 1)[1].split("// Unicode showcase:", 1)[0]
        self.assertIn("g_demoNetActive = true", body)
        self.assertIn("g_demoNetActive = false", body)
        for forbidden in (
            "config.", "moduleConfig.", "channels.", "nodeDB", "netSet",
            "saveToDisk", "FSCom", "strcpy", "memcpy",
        ):
            self.assertNotIn(forbidden, body)
        wifi_draw = body.index("drawNetPage();")
        wifi_reset = body.index("g_demoNetActive = false;", wifi_draw)
        wifi_shot = body.index('screenshot("wifi")')
        self.assertLess(wifi_draw, wifi_reset)
        self.assertLess(wifi_reset, wifi_shot)
        dirty_enable = body.index("g_demoNetActive = true;", wifi_shot)
        dirty_draw = body.index("drawNetPage();", dirty_enable)
        dirty_reset = body.index("g_demoNetActive = false;", dirty_draw)
        dirty_shot = body.index('screenshot("wifisave")')
        self.assertLess(dirty_reset, dirty_shot)
        mqtt_enable = body.index("g_demoNetActive = true;", dirty_shot)
        mqtt_draw = body.index("drawNetPage();", mqtt_enable)
        mqtt_reset = body.index("g_demoNetActive = false;", mqtt_draw)
        mqtt_shot = body.index('screenshot("mqtt")')
        self.assertLess(mqtt_enable, mqtt_draw)
        self.assertLess(mqtt_draw, mqtt_reset)
        self.assertLess(mqtt_reset, mqtt_shot)
        net_page = source.split("void AdvUI::drawNetPage()", 1)[1].split(
            "// Companion: scan for Meshtastic nodes", 1
        )[0]
        self.assertIn("if (demoNetActive())", net_page)
        self.assertNotIn("g_demoNetActive", net_page)
        self.assertIn('strcpy(ln, "192.0.2.10  -55dBm")', net_page)

    def test_promotional_story_has_a_fixed_battery_fixture(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        battery = source.split("void batteryText", 1)[1].split("bool batteryCharging()", 1)[0]
        charging = source.split("bool batteryCharging()", 2)[2].split("int drawBattery", 1)[0]
        self.assertIn("if (g_demoActive)", battery)
        self.assertIn('snprintf(out, cap, "87%%")', battery)
        self.assertIn("if (g_demoActive)", charging)
        self.assertIn("return false;", charging)

    def test_hil_release_does_not_delete_static_queue_interior_pointers(self):
        source = (ROOT / "overlay/src/advui/AdvBle.cpp").read_text()
        body = source.split("void bleHilReleaseState()", 1)[1].split("uint32_t bleHilIngressFirstHeap()", 1)[0]
        self.assertNotIn("vQueueDelete(", body)
        self.assertIn("free(g_buffers)", body)

    def test_hil_companion_config_stream_does_not_invent_ui_redraws(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        body = source.split("void AdvUI::hilInjectCompanion", 1)[1].split(
            "void AdvUI::hilClearData", 1
        )[0]
        self.assertIn("bool uiChanged = false", body)
        self.assertIn("if (uiChanged)\n            uiDirty = true", body)
        self.assertNotIn("}\n        uiDirty = true;", body)

    def test_ignored_and_duplicate_ingress_do_not_dirty_the_display(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        ingress = source.split("bool AdvUI::handleFromRadio", 1)[1].split("struct SendResult", 1)[0]
        self.assertIn("const bool changed = addMsg", ingress)
        self.assertIn("if (changed && unread)", ingress)
        self.assertIn("return changed", ingress)
        self.assertIn("uiDirty = handleFromRadio(fr) || uiDirty", source)
        runner = (ROOT / "scripts/hil.py").read_text()
        self.assertIn('require_fields(duplicate, {"changed": "0"})', runner)

    def test_release_hil_selects_and_persists_node_and_channel_favourites(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        runner = (ROOT / "scripts/hil.py").read_text()
        fav_node = source.split("void AdvUI::favNode", 1)[1].split("uint32_t AdvUI::nodeNumAt", 1)[0]
        self.assertIn("nodeDB->getMeshNode(num)", fav_node)
        self.assertIn("setFavNodeLocal(num, on)", fav_node)
        self.assertIn("fav_channels=%02x fav_nodes=%u fav_first=%08x alert_fav=%u", source)
        self.assertIn('report.check("ui/favourite-node-select-unselect"', runner)
        self.assertIn('report.check("ui/favourite-channel-select-unselect"', runner)
        persist = runner.split("def persist_case()", 1)[1].split(
            'report.check("storage/persist-before-reboot"', 1
        )[0]
        for field in ("fav_channels", "fav_nodes", "fav_first"):
            self.assertIn(f'"{field}"', persist)
        self.assertIn('"alert_fav": "1"', runner)

    def test_favourite_seed_is_independent_of_a_previously_opened_dm(self):
        session = hil.HilSession.__new__(hil.HilSession)
        session.exchange = mock.Mock(return_value="@@FSEED v=1 ok=1 target=00fa7702 selected=00fa7702")
        session.wait_state = mock.Mock(side_effect=lambda expected: hil.require_fields(
            {"mode": "nodes", "selected": "000beef1"}, expected
        ))
        self.assertEqual(session.seed_favourite_nodes()["selected"], "00fa7702")
        session.wait_state.assert_called_once_with({"mode": "nodes"})

    def test_favourite_seed_still_rejects_the_wrong_list_cursor(self):
        session = hil.HilSession.__new__(hil.HilSession)
        session.exchange = mock.Mock(return_value="@@FSEED v=1 ok=1 target=00fa7702 selected=00fa7701")
        session.wait_state = mock.Mock()
        with self.assertRaises(hil.HilError):
            session.seed_favourite_nodes()
        session.wait_state.assert_not_called()

    def test_name_editor_enforces_wire_byte_limits_before_owner_broadcast(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        editor = source.split("if (mode == MODE_SETNAME)", 1)[1].split("if (mode == MODE_BTPIN)", 1)[0]
        self.assertIn("translitFeed(nameBuf, nameLen, maxLen + 1", editor)
        apply_name = source.split("bool AdvUI::applyName()", 1)[1].split("void AdvUI::extInit()", 1)[0]
        self.assertIn("utf8CopyValid(owner.long_name", apply_name)
        self.assertIn("utf8CopyValid(owner.short_name", apply_name)
        self.assertIn("utf8CopyValid(ch.settings.name", apply_name)

    def test_release_hil_covers_cyrillic_disambiguation_and_buffer_limits(self):
        runner = (ROOT / "scripts/hil.py").read_text()
        case = runner.split("def cyrillic_input_case():", 1)[1].split("def incoming_case():", 1)[0]
        self.assertIn('ui/cyrillic-sch-shch-editing-and-byte-limit', case)
        self.assertIn('Schyot sch Shchuka shch SCH SHCH', case)
        self.assertIn('Wuka w Ashhabad', case)
        self.assertIn('"text_fnv": fnv1a32(encoded)', case)
        self.assertIn('"a" * 98 + "shch.sh"', case)
        self.assertIn('"radio_tx": "0"', case)
        self.assertIn('session.frame("inputhelp")', case)
        self.assertIn('finally:', case)
        self.assertNotIn('sendText', case)

    def test_cyrillic_help_has_keyboard_and_settings_entry_points(self):
        keyboard = (ROOT / "overlay/src/advui/AdvKeyboard.cpp").read_text()
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        self.assertIn("{'h', 'H', AdvKeyboard::kInputHelp}", keyboard)
        self.assertIn('"2nd screen", "RU keys"', source)
        self.assertIn('else if (mode == MODE_INPUTHELP)\n        drawInputHelp();', source)
        runner = (ROOT / "scripts/hil.py").read_text()
        self.assertIn('ui/input-help/settings-pages-back', runner)

    def test_send_failures_preserve_compose_and_consume_queue_status(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        compose = source.split("if (mode == MODE_COMPOSE)", 1)[1].split("// Home: recent conversations", 1)[0]
        self.assertIn("preserve both the draft and its reply target", compose)
        self.assertIn("sendFailure != SendFailure::NONE", compose)
        ingress = source.split("bool AdvUI::handleFromRadio", 1)[1].split("static SendResult sendTextPacket", 1)[0]
        self.assertIn("meshtastic_FromRadio_queueStatus_tag", ingress)
        self.assertIn("ackMsg(status.mesh_packet_id, MSG_FAILED", ingress)
        companion = (ROOT / "overlay/src/advui/AdvBle.cpp").read_text()
        self.assertIn("case meshtastic_FromRadio_queueStatus_tag:", companion)
        self.assertLess(source.index("if (injected != ERRNO_OK)"), source.index("service->sendToMesh"))
        self.assertIn("emulate successful queue admission", source)
        self.assertIn("g_hilLastSendError = ERRNO_DISABLED", source)

    def test_reply_render_and_resend_are_scoped(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        render = source.split("if (replyId && !isSel) {", 1)[1].split("if (chatAnchorMsgIdx", 1)[0]
        self.assertIn("for (int q = i - 1; q >= 0; q--)", render)
        self.assertIn("srcs[q].m->id == replyId", render)
        self.assertNotIn("g_arch[q].id == replyId", render)
        resend = source.split("// resend the newest failed DM in place", 1)[1].split("} else if (tab)", 1)[0]
        self.assertIn("sendTextPacket(selectedNum, m.text, 0, g_msgReply[idx])", resend)
        self.assertIn("g_hilLastTxReply = p->decoded.reply_id", source)
        self.assertNotIn("g_hilLastTxReply = replyId", source)
        runner = (ROOT / "scripts/hil.py").read_text()
        self.assertIn('"tx_reply": "00001001"', runner)

    def test_settings_cover_engine_regions_roles_and_intentional_power(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        regions = source.split("const EnumOpt kRegionOpts[]", 1)[1].split("const EnumOpt kPresetOpts[]", 1)[0]
        for value in range(27):
            self.assertRegex(regions, rf'\{{"[A-Z0-9_]+",\s*{value}\}}')
        roles = source.split("const EnumOpt kRoleOpts2[]", 1)[1].split("const EnumOpt kHopOpts[]", 1)[0]
        for value in range(13):
            self.assertRegex(roles, rf'\{{"[A-Za-z &]+",\s*{value}\}}')
        power = source.split("const EnumOpt kPowerOpts[]", 1)[1].split("const EnumOpt kRebroadOpts[]", 1)[0]
        self.assertIn('{"26 dBm", 26}', power)
        self.assertIn("return -1; // never let an unknown current value", source)
        open_setting = source.split("void AdvUI::openSetting(int item)", 1)[1].split("void AdvUI::handleKey", 1)[0]
        self.assertIn("if (index < 0)", open_setting)
        self.assertIn("refusing %s picker for unsupported current value", open_setting)

    def test_long_settings_editor_keeps_cursor_visible(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        editor = source.split("void AdvUI::drawSetName()", 1)[1].split("bool AdvUI::applyName()", 1)[0]
        self.assertIn("char field[sizeof(nameBuf) + 2]", editor)
        self.assertIn("visibleFieldTail(g, field, unicodeField, 228)", editor)
        self.assertIn("printLineEmotes(g, 6, 44, shown, 0xFFFF)", editor)

    def test_advisory_epoch_write_cannot_overlap_a_message_burst(self):
        source = (ROOT / "overlay/src/advui/AdvUI.cpp").read_text()
        epoch = source.split("void epochNote()", 1)[1].split("uint32_t savedDateEpoch()", 1)[0]
        self.assertNotIn("SafeFile f(", epoch)
        self.assertIn("openAdvFile(kEpochPath, FILE_O_WRITE)", epoch)
        self.assertNotIn("FSCom.open(", epoch)
        self.assertIn("saved == now", epoch)
        scheduler = source.split("static uint32_t lastEpochNoteMs", 1)[1].split("clockSeen", 1)[0]
        self.assertIn("if (!g_msgsDirty &&", scheduler)

    def test_parse_fields(self):
        parsed = hil.parse_fields("@@STATE v=1 mode=chats heap=123", "@@STATE")
        self.assertEqual(parsed, {"v": "1", "mode": "chats", "heap": "123"})

    def test_hil_marker_survives_interleaved_log_prefix(self):
        session = object.__new__(hil.HilSession)
        session.serial = mock.Mock()
        session.serial.readline.return_value = b"DEBUG partial write @@ACK clear\n"
        self.assertEqual(session.line_until("@@ACK clear", 0.1), "@@ACK clear")

    def test_exchange_backs_off_after_a_lost_usb_reply(self):
        session = object.__new__(hil.HilSession)
        session.serial = mock.Mock()
        session.send = mock.Mock()
        session.line_until = mock.Mock(side_effect=[hil.HilError("lost"), "@@ACK clear"])
        with mock.patch.object(hil.time, "sleep") as sleep:
            self.assertEqual(session.exchange(b"E", "@@ACK clear", attempts=2), "@@ACK clear")
        sleep.assert_called_once_with(0.15)
        self.assertEqual(session.send.call_count, 2)

    def test_demo_row_loss_is_drained_and_classified_for_retry(self):
        session = object.__new__(hil.HilSession)
        session.serial = mock.Mock()
        session.serial.readline.side_effect = [
            b"@@SHOT splash 2 2\n",
            b"0001\n",
            b"@@END\n",
            b"@@DONE\n",
        ]
        session.send = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(hil.DemoCaptureTransportError, "received 1/2 rows"):
                session.demo_frames(Path(directory), 1)
        self.assertEqual(session.serial.readline.call_count, 4)

    def test_visual_matrix_includes_the_exact_promotional_story(self):
        story = json.loads((ROOT / "docs/img/demo-story.json").read_text())
        story_names = [frame["name"] for frame in story["frames"]]
        self.assertEqual(
            hil.EXPECTED_DEMO_FRAMES[-19:],
            [f"a{index:02d}" for index in range(1, 20)],
        )
        self.assertEqual(hil.EXPECTED_DEMO_FRAMES[-19:], story_names)
        self.assertEqual(hil.EXPECTED_DEMO_FRAMES[-21:-19], ["ru1", "ru2"])
        self.assertIn("nordic", hil.EXPECTED_DEMO_FRAMES)
        self.assertEqual(len(hil.EXPECTED_DEMO_FRAMES), 53)

    def test_full_chat_list_cannot_overwrite_header_or_key_hints(self):
        pixels = bytearray(240 * 135)
        pixels[13 * 240:14 * 240] = bytes([0x24]) * 240
        pixels[123 * 240:124 * 240] = bytes([0x29]) * 240
        hil.check_chat_separators(pixels)
        for y in (13, 123):
            damaged = pixels.copy()
            damaged[y * 240 + 31] = 0xFF
            with self.assertRaisesRegex(hil.HilError, f"y={y}"):
                hil.check_chat_separators(damaged)

    def test_long_selection_keeps_the_timestamp_and_all_four_rows(self):
        pixels = bytearray(240 * 135)
        for y in range(22, 86):
            pixels[y * 240 + 1] = 0x1F
        with self.assertRaisesRegex(hil.HilError, "first line"):
            hil.check_long_selection(pixels)
        pixels[30 * 240 + 6] = 0x92
        hil.check_long_selection(pixels)
        pixels[85 * 240 + 1] = 0
        with self.assertRaisesRegex(hil.HilError, "reaction strip"):
            hil.check_long_selection(pixels)

    def test_key_hint_requires_both_direction_glyphs(self):
        pixels = bytearray(240 * 135)
        with self.assertRaises(hil.HilError):
            hil.check_direction_keys("settings", pixels)
        for x in (4, 10):
            for i in range(5):
                pixels[129 * 240 + x + i] = 0x1F
                pixels[(127 + i) * 240 + x + 2] = 0x1F
        hil.check_direction_keys("settings", pixels)
        pixels[129 * 240 + 12] = 0
        with self.assertRaises(hil.HilError):
            hil.check_direction_keys("settings", pixels)

    def test_ble_focus_is_visible_once_after_scrolling_and_absent_when_empty(self):
        pixels = bytearray(240 * 135)
        hil.check_ble_cursor("bleempty", pixels)
        with self.assertRaises(hil.HilError):
            hil.check_ble_cursor("ble6", pixels)
        pixels[93 * 240 + 1] = 0x1F
        hil.check_ble_cursor("ble8", pixels)
        pixels[21 * 240 + 1] = 0x1F
        with self.assertRaises(hil.HilError):
            hil.check_ble_cursor("ble7", pixels)

    def test_visual_retries_one_transport_loss_after_a_proven_reboot(self):
        capture_one = mock.MagicMock()
        capture_one.wait_ready.return_value = {"node": "00000001", "backend": "onboard", "boot": "one"}
        capture_one.demo_frames.side_effect = hil.DemoCaptureTransportError("lost row")
        verify_one = mock.MagicMock()
        verify_one.wait_ready.return_value = {"boot": "two"}
        capture_two = mock.MagicMock()
        capture_two.wait_ready.return_value = {"node": "00000001", "backend": "onboard", "boot": "two"}
        frames = [
            {"name": name, "sha256": f"{index:064x}", "colors": 4}
            for index, name in enumerate(hil.EXPECTED_DEMO_FRAMES, 1)
        ]
        capture_two.demo_frames.return_value = frames
        verify_two = mock.MagicMock()
        verify_two.wait_ready.return_value = {"boot": "three"}
        sessions = [capture_one, verify_one, capture_two, verify_two]
        for session in sessions:
            session.__enter__.return_value = session

        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(
                    hil,
                    "resolve_role",
                    return_value={"port": "/dev/dut", "usb_serial": "02:11:22:33:44:55"},
                ),
                mock.patch.object(hil, "HilSession", side_effect=sessions),
                mock.patch.object(hil, "wait_for_usb_serial", return_value={"port": "/dev/dut"}),
                mock.patch.object(hil.time, "sleep"),
            ):
                report = hil.visual({"schema": 2}, Path(directory), 1)

        self.assertEqual(report.failed, 0)
        capture_one.demo_frames.assert_called_once()
        capture_two.demo_frames.assert_called_once()

    def test_query_keeps_selected_and_companion_channel_fields_distinct(self):
        session = object.__new__(hil.HilSession)
        session.serial = mock.Mock()
        session.expected_boot = None
        session.serial.readline.side_effect = [
            b"@@STATE v=2 boot=12345678 channel=-1\n",
            b"@@STATS v=2 heap=13000\n",
            b"@@LAST v=2 ch=0\n",
            b"@@COMP my=00000001 channel_present=1\n",
            b"@@CHEAP buffers=1 ingress_first=0 ingress_last=0 ingress_count=0 ingress_pre=0 ingress_direct=0 ingress_max=0\n",
        ]
        state = session.query(timeout=0.1)
        self.assertEqual(state["channel"], "-1")
        self.assertEqual(state["channel_present"], "1")

    def test_query_fails_immediately_when_device_reboots_unexpectedly(self):
        session = object.__new__(hil.HilSession)
        session.expected_boot = "11111111"
        session.send = mock.Mock()
        session.line_until = mock.Mock(
            side_effect=[
                "@@STATE v=2 boot=22222222 reset=7 channel=-1",
                "@@STATS v=2 heap=13000",
                "@@LAST v=2 ch=0",
                "@@COMP my=00000001 channel_present=0",
                "@@CHEAP buffers=1 ingress_first=0 ingress_last=0 ingress_count=0 ingress_pre=0 ingress_direct=0 ingress_max=0",
            ]
        )
        with self.assertRaisesRegex(hil.UnexpectedReboot, "reset_reason=7"):
            session.query(timeout=0.1)

    def test_reaction_state_is_an_on_demand_short_exchange(self):
        session = object.__new__(hil.HilSession)
        session.exchange = mock.Mock(
            return_value="@@REACT v=1 react_exact=2 react_ambiguous=0 react_last_target=00000002"
        )
        state = session.reaction_state()
        self.assertEqual(state["react_exact"], "2")
        self.assertEqual(state["react_last_target"], "00000002")
        session.exchange.assert_called_once_with(b"R", "@@REACT")

    def test_companion_release_requires_positive_firmware_ack(self):
        session = object.__new__(hil.HilSession)
        session.exchange = mock.Mock(return_value="@@BRELEASE v=1 ok=0 freed=0")
        with self.assertRaisesRegex(hil.HilError, "field mismatch"):
            session.release_companion_state()

    def test_legacy_store_requires_loaded_message_and_reaction(self):
        session = object.__new__(hil.HilSession)
        session.exchange = mock.Mock(return_value="@@LEGACY v=1 ok=1 messages=1 reactions=1")
        self.assertEqual(session.load_legacy_store()["ok"], "1")
        session.exchange.assert_called_once_with(b"M", "@@LEGACY")

    def test_destructive_legacy_fixture_runs_after_steady_state_gates(self):
        source = (ROOT / "scripts/hil.py").read_text()
        body = source.split("def message_flow(", 1)[1].split("\ndef visual(", 1)[0]
        archive_gate = body.index('report.check("storage/live-ring-to-flash-archive"')
        reboot_gate = body.index('report.check("storage/reboot-recovery"')
        legacy_fixture = body.index(
            'report.check("storage/legacy-avs4-reaction-migrates-conservatively"'
        )
        self.assertLess(archive_gate, legacy_fixture)
        self.assertLess(reboot_gate, legacy_fixture)

    def test_report_records_then_propagates_unexpected_reboot(self):
        report = hil.Report("reboot")
        with mock.patch("builtins.print"), self.assertRaises(hil.UnexpectedReboot):
            report.check("case", lambda: (_ for _ in ()).throw(hil.UnexpectedReboot("reset")))
        self.assertEqual(report.failed, 1)

    def test_normalize_serial(self):
        self.assertEqual(hil.normalize_serial("02-11-22-33-44-55"), "02:11:22:33:44:55")

    def test_public_hil_evidence_redacts_usb_identity_and_port(self):
        text = "MAC: 02:11:22:33:44:55 Serial port /dev/cu.usbmodem1101"
        redacted = hil.redact_lab_details(text)
        self.assertEqual(redacted, "MAC: <usb-identity> Serial port <serial-port>")
        evidence = hil.dut_evidence(
            {
                "kind": "cardputer",
                "usb_serial": "02:11:22:33:44:55",
                "port": "/dev/cu.usbmodem1101",
                "expected_region": "US",
                "expected_tx_power": 26,
            }
        )
        self.assertEqual(
            evidence,
            {
                "role": "dut",
                "kind": "cardputer",
                "identity_verified": True,
                "expected_region": "US",
                "expected_tx_power": 26,
            },
        )

    def test_public_hil_report_redacts_dut_node_but_keeps_synthetic_nodes(self):
        report = hil.Report("privacy")
        report.protect_node_id("1234abcd")
        report.cases.append(
            hil.Case(
                "identity",
                "passed",
                0,
                data={"node": "1234abcd", "to": "1234ABCD", "fixture_source": "000beef1"},
            )
        )
        with tempfile.TemporaryDirectory() as directory:
            report.write(Path(directory), {"note": "dut !1234abcd"})
            payload = (Path(directory) / "report.json").read_text()
        self.assertNotIn("1234abcd", payload.lower())
        self.assertIn("<dut-node>", payload)
        self.assertIn("000beef1", payload)

    def test_config_fingerprint_uses_exact_dut_and_private_temporary_export(self):
        device = {"port": "/dev/cu.usbmodem1101", "usb_serial": "02:11:22:33:44:55"}

        def export(command, **kwargs):
            destination = Path(command[command.index("--out") + 1])
            destination.mkdir(parents=True)
            config = destination / "config-fixture.yaml"
            config.write_text("complete fixture")
            config.chmod(0o600)
            self.assertEqual(kwargs["env"]["MESHTASTIC_BACKUP_ATTEMPTS"], "4")
            self.assertEqual(kwargs["env"]["MESHTASTIC_BACKUP_TIMEOUT"], "90")
            self.assertEqual(kwargs["timeout"], 480)
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(hil, "resolve_role", return_value=device),
                mock.patch.object(
                    hil, "find_meshtastic_cli", return_value="/venv/bin/meshtastic"
                ),
                mock.patch.dict(hil.os.environ, {}, clear=True),
                mock.patch.object(hil.subprocess, "run", side_effect=export) as run,
            ):
                digest = hil.capture_config_fingerprint({}, Path(directory), "before")

        self.assertEqual(len(digest), 32)
        self.assertEqual(run.call_count, 2)
        destinations = [
            call.args[0][call.args[0].index("--out") + 1]
            for call in run.call_args_list
        ]
        self.assertEqual(len(set(destinations)), 2)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--port") + 1], device["port"])
        self.assertEqual(run.call_args.kwargs["env"]["MESHTASTIC_CLI"], "/venv/bin/meshtastic")
        self.assertIs(run.call_args.kwargs["stdout"], hil.subprocess.DEVNULL)
        self.assertIs(run.call_args.kwargs["stderr"], hil.subprocess.DEVNULL)

    def test_config_fingerprint_requires_consecutive_matching_exports(self):
        payloads = iter((b"first", b"second", b"second"))

        def export(command, **_kwargs):
            destination = Path(command[command.index("--out") + 1])
            destination.mkdir(parents=True)
            config = destination / "config-fixture.yaml"
            config.write_bytes(next(payloads))
            config.chmod(0o600)
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(hil, "resolve_role", return_value={"port": "/dev/dut"}),
                mock.patch.object(
                    hil, "find_meshtastic_cli", return_value="/venv/bin/meshtastic"
                ),
                mock.patch.object(hil.subprocess, "run", side_effect=export) as run,
            ):
                digest = hil.capture_config_fingerprint({}, Path(directory), "before")

        self.assertEqual(digest, hashlib.sha256(b"second").digest())
        self.assertEqual(run.call_count, 3)

    def test_config_fingerprint_rejects_three_different_exports(self):
        payloads = iter((b"first", b"second", b"third"))

        def export(command, **_kwargs):
            destination = Path(command[command.index("--out") + 1])
            destination.mkdir(parents=True)
            config = destination / "config-fixture.yaml"
            config.write_bytes(next(payloads))
            config.chmod(0o600)
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(hil, "resolve_role", return_value={"port": "/dev/dut"}),
                mock.patch.object(
                    hil, "find_meshtastic_cli", return_value="/venv/bin/meshtastic"
                ),
                mock.patch.object(hil.subprocess, "run", side_effect=export),
            ):
                with self.assertRaisesRegex(hil.HilError, "was not stable"):
                    hil.capture_config_fingerprint({}, Path(directory), "after")

    def test_config_fingerprint_re_resolves_identity_between_samples(self):
        payload = b"same"
        devices = [
            {"port": "/dev/dut-a"},
            {"port": "/dev/dut-a"},
            {"port": "/dev/dut-b"},
            {"port": "/dev/dut-b"},
        ]

        def export(command, **_kwargs):
            destination = Path(command[command.index("--out") + 1])
            destination.mkdir(parents=True)
            config = destination / "config-fixture.yaml"
            config.write_bytes(payload)
            config.chmod(0o600)
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(hil, "resolve_role", side_effect=devices) as resolve,
                mock.patch.object(
                    hil, "find_meshtastic_cli", return_value="/venv/bin/meshtastic"
                ),
                mock.patch.object(hil.subprocess, "run", side_effect=export) as run,
            ):
                digest = hil.capture_config_fingerprint({}, Path(directory), "before")

        self.assertEqual(digest, hashlib.sha256(payload).digest())
        self.assertEqual(resolve.call_count, 4)
        self.assertEqual(
            [call.args[0][call.args[0].index("--port") + 1] for call in run.call_args_list],
            ["/dev/dut-a", "/dev/dut-b"],
        )

    def test_config_fingerprint_rejects_identity_change_during_export(self):
        def export(command, **_kwargs):
            destination = Path(command[command.index("--out") + 1])
            destination.mkdir(parents=True)
            config = destination / "config-fixture.yaml"
            config.write_bytes(b"complete")
            config.chmod(0o600)
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(
                    hil,
                    "resolve_role",
                    side_effect=({"port": "/dev/dut-a"}, {"port": "/dev/dut-b"}),
                ),
                mock.patch.object(
                    hil, "find_meshtastic_cli", return_value="/venv/bin/meshtastic"
                ),
                mock.patch.object(hil.subprocess, "run", side_effect=export) as run,
            ):
                with self.assertRaisesRegex(hil.HilError, "port changed during"):
                    hil.capture_config_fingerprint({}, Path(directory), "before")
        self.assertEqual(run.call_count, 1)

    def test_config_fingerprint_removes_each_private_sample_export_immediately(self):
        payload = b"same"

        def export(command, **_kwargs):
            destination = Path(command[command.index("--out") + 1])
            destination.mkdir(parents=True)
            config = destination / "config-fixture.yaml"
            config.write_bytes(payload)
            config.chmod(0o600)
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            device = {"port": "/dev/dut"}
            with (
                mock.patch.object(hil, "resolve_role", return_value=device),
                mock.patch.object(
                    hil, "find_meshtastic_cli", return_value="/venv/bin/meshtastic"
                ),
                mock.patch.object(hil.subprocess, "run", side_effect=export),
            ):
                self.assertEqual(
                    hil.capture_config_fingerprint({}, root, "before"),
                    hashlib.sha256(payload).digest(),
                )
            self.assertEqual(list(root.glob("before-*")), [])

    def test_config_fingerprint_ignores_only_live_top_level_location(self):
        first = b"""channel_url: secret\nconfig:\n  lora:\n    region: US\nlocation:\n  lat: 1.0\n  lon: 2.0\n  alt: 3\nmodule_config:\n  mqtt:\n    enabled: false\nowner: fixture\n"""
        moved = first.replace(
            b"location:\n  lat: 1.0\n  lon: 2.0\n  alt: 3\n",
            b"location:\n  lat: 4.0\n  lon: 5.0\n  alt: 6\n",
        )
        changed_config = moved.replace(b"region: US", b"region: EU_868")
        nested_location = moved.replace(
            b"    enabled: false", b"    enabled: false\n    location: configured"
        )

        baseline = hil.stable_config_payload(first)
        self.assertEqual(baseline, hil.stable_config_payload(moved))
        self.assertNotEqual(baseline, hil.stable_config_payload(changed_config))
        self.assertNotEqual(baseline, hil.stable_config_payload(nested_location))
        self.assertNotIn(b"\nlocation:\n", b"\n" + baseline)

    def test_fromradio_text_fixture_matches_wire_schema(self):
        frame = hil.make_text_frame(0x01020304, 0xA0B0C0D0, 0x11223344, b"hi", channel=2, reply_id=9)
        self.assertEqual(
            frame.hex(),
            "121e0d0403020115d0c0b0a01802220b0801120268693d090000003544332211",
        )

    def test_routing_none_keeps_explicit_oneof_tag(self):
        frame = hil.make_routing_frame(1, 2, 0x11223344, 0)
        self.assertIn(bytes.fromhex("12021800"), frame)
        self.assertIn(bytes.fromhex("3544332211"), frame)

    def test_routing_route_discovery_is_not_encoded_as_an_ack(self):
        frame = hil.make_routing_frame(1, 2, 0x11223344, 0, variant=1)
        self.assertIn(bytes.fromhex("12020a00"), frame)
        self.assertNotIn(bytes.fromhex("1800"), frame)
        with self.assertRaises(hil.HilError):
            hil.make_routing_frame(1, 2, 3, 0, variant=4)

    def test_queue_status_fixture_matches_fromradio_schema(self):
        frame = hil.make_queue_status_frame(32, 0x11223344)
        self.assertEqual(frame.hex(), "5a0c08201000181020c4e6888901")

    def test_encrypted_fixture_uses_meshpacket_encrypted_oneof(self):
        frame = hil.make_encrypted_frame(1, 2, 3, b"ciphertext", channel=4)
        self.assertIn(bytes.fromhex("2a0a63697068657274657874"), frame)
        self.assertNotIn(bytes.fromhex("220a63697068657274657874"), frame)

    def test_text_fixture_can_pin_receive_time(self):
        frame = hil.make_text_frame(1, 2, 3, "x", rx_time=0x11223344)
        self.assertIn(bytes.fromhex("3d44332211"), frame)

    def test_companion_config_stream_fixtures_match_wire_schema(self):
        self.assertEqual(hil.make_companion_my_info(0x1234).hex(), "1a0308b424")
        self.assertEqual(hil.make_companion_config_complete(0x1234).hex(), "38b424")
        node = hil.make_companion_node_info(
            7, long_name="Node", short_name="N", hops=2, battery=87, public_key=bytes(32)
        )
        self.assertTrue(node.startswith(bytes.fromhex("22")))
        self.assertIn(b"Node", node)
        self.assertIn(bytes.fromhex("32020857"), node)

    def test_protobuf_builder_rejects_out_of_range_fixed32(self):
        with self.assertRaises(hil.HilError):
            hil.make_text_frame(0x1_0000_0000, 1, 1, "bad")

    def test_companion_owner_fixture_preserves_optional_flags(self):
        self.assertEqual(
            hil.make_companion_node_info(7, licensed=True, unmessagable=True).hex(),
            "22080807120430014801",
        )
        self.assertEqual(
            hil.make_companion_node_info(7, licensed=False, unmessagable=False).hex(),
            "22080807120430004800",
        )

    def test_release_message_flow_covers_delete_reordering_and_owner_snapshot(self):
        source = (ROOT / "scripts/hil.py").read_text()
        self.assertIn("ui/delete-confirmation-bound-across-incoming-message", source)
        case = source.split("def delete_confirmation_identity_case():", 1)[1].split("report.check(", 1)[0]
        self.assertIn("for is_channel in (False, True)", case)
        self.assertLess(case.index('session.key("\\x08"'), case.index('"must survive"'))
        self.assertLess(case.index('"must survive"'), case.index('session.key("~"'))
        self.assertIn('"owner_present": "0"', source)
        self.assertIn('"owner_licensed": "1"', source)

    def test_fnv_matches_firmware_vector(self):
        self.assertEqual(hil.fnv1a32(b"A?B"), "5e7e7f91")

    def test_heap_headroom_gate(self):
        self.assertEqual(
            hil.require_heap_headroom({"heap": "13000", "min_heap": "12000"}),
            {"heap": 13000, "min_heap": 12000},
        )
        with self.assertRaises(hil.HilError):
            hil.require_heap_headroom({"heap": "11999", "min_heap": "12000"})

    def test_feature_heap_gate_uses_named_current_samples(self):
        self.assertEqual(
            hil.require_heap_fields(
                {"heap": "13000", "before": "12500", "min_heap": "1000"},
                ("heap", "before"),
            ),
            {"heap": 13000, "before": 12500},
        )
        with self.assertRaises(hil.HilError):
            hil.require_heap_fields({"heap": "13000", "before": "11999"}, ("heap", "before"))

    def test_companion_heap_gate_uses_sustained_burst_envelope(self):
        physical = {
            "heap": "47412",
            "ingress_first": "47276",
            "ingress_pre": "47412",
            "ingress_last": "47412",
            "ingress_direct": "-2328",
            "ingress_max": "2328",
        }
        self.assertEqual(hil.require_companion_ingress_heap(physical)["ingress_last"], 47412)
        with self.assertRaises(hil.HilError):
            hil.require_companion_ingress_heap({**physical, "ingress_last": "46763"})

    def test_scoped_heap_gate_ignores_only_an_older_lifetime_low(self):
        polluted = {
            "heap": "15000", "save_before": "14000", "save_after": "13000",
            "min_before": "2500", "min_after": "2500",
        }
        values = hil.require_scoped_heap_headroom(
            polluted, ("heap", "save_before", "save_after"), "min_before", "min_after"
        )
        self.assertEqual(values["min_after"], 2500)

        new_trough = {**polluted, "min_before": "13000", "min_after": "11000"}
        with self.assertRaises(hil.HilError):
            hil.require_scoped_heap_headroom(
                new_trough, ("heap", "save_before", "save_after"), "min_before", "min_after"
            )

    def test_persist_rejects_failed_device_commit(self):
        session = object.__new__(hil.HilSession)
        session.exchange = mock.Mock(return_value="@@ACK persist ok=0 messages=12")
        with self.assertRaisesRegex(hil.HilError, "field mismatch"):
            session.persist()

    def test_fixture_validation(self):
        fixture = {
            "schema": 1,
            "devices": {
                "dut": {"usb_serial": "AA-BB-CC-DD-EE-FF"},
                "peer": {"usb_serial": "11:22:33:44:55:66"},
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(json.dumps(fixture))
            loaded = hil.load_fixture(path)
        self.assertEqual(loaded["devices"]["dut"]["usb_serial"], "AA:BB:CC:DD:EE:FF")

    def test_same_device_is_rejected(self):
        fixture = {
            "schema": 1,
            "devices": {
                "dut": {"usb_serial": "AA:BB"},
                "peer": {"usb_serial": "AA:BB"},
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(json.dumps(fixture))
            with self.assertRaises(hil.HilError):
                hil.load_fixture(path)

    def test_schema_two_defaults_wifi_to_read_only(self):
        fixture = {
            "schema": 2,
            "devices": {"dut": {"usb_serial": "AA:BB"}},
            "protected_devices": [{"usb_serial": "CC:DD"}],
            "wifi_peers": [{"name": "node-a", "host": "192.0.2.1"}],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(json.dumps(fixture))
            loaded = hil.load_fixture(path)
        self.assertEqual(loaded["wifi_peers"][0]["access"], "read-only")

    def test_fixture_normalizes_expected_us_profile(self):
        fixture = {
            "schema": 2,
            "devices": {
                "dut": {
                    "usb_serial": "AA:BB",
                    "expected_region": "us",
                    "expected_tx_power": 26,
                }
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(json.dumps(fixture))
            loaded = hil.load_fixture(path)
        self.assertEqual(loaded["devices"]["dut"]["expected_region"], "US")

    def test_schema_two_rejects_unknown_access_policy(self):
        fixture = {
            "schema": 2,
            "devices": {"dut": {"usb_serial": "AA:BB"}},
            "wifi_peers": [{"host": "192.0.2.1", "access": "write"}],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(json.dumps(fixture))
            with self.assertRaises(hil.HilError):
                hil.load_fixture(path)

    def test_fixture_validates_and_normalizes_production_wifi(self):
        fixture = self.production_fixture()
        fixture["devices"]["dut"]["production_wifi"]["expected_node_id"] = "!AABBCCDD"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(json.dumps(fixture))
            loaded = hil.load_fixture(path)
        self.assertEqual(
            loaded["devices"]["dut"]["production_wifi"]["expected_node_id"],
            "!aabbccdd",
        )

    def test_usb_hil_identity_must_match_the_production_wifi_endpoint(self):
        dut = self.production_fixture()["devices"]["dut"]
        hil.require_usb_wifi_node_identity(dut, {"node": "aabbccdd"})
        with self.assertRaisesRegex(hil.HilError, "identities do not match"):
            hil.require_usb_wifi_node_identity(dut, {"node": "01020304"})
        with self.assertRaisesRegex(hil.HilError, "invalid node identity"):
            hil.require_usb_wifi_node_identity(dut, {"node": "not-hex"})

    def test_production_wifi_fixture_rejects_ambiguous_or_weak_values(self):
        base = self.production_fixture()["devices"]["dut"]["production_wifi"]
        cases = (
            {**base, "host": "http://192.0.2.20"},
            {**base, "port": True},
            {**base, "expected_node_id": "aabbccdd"},
            {**base, "min_nodes": 31},
            {**base, "secret": "must-not-be-accepted"},
        )
        for config in cases:
            with self.subTest(config=set(config)):
                with self.assertRaises(hil.HilError):
                    hil.validate_production_wifi_config(config)

    def test_production_wifi_dump_validates_full_read_only_config_stream(self):
        fixture = self.production_fixture()
        config = fixture["devices"]["dut"]["production_wifi"]
        interface = self.phoneapi_interface()

        def open_interface(host, port, timeout):
            self.assertEqual((host, port), ("192.0.2.20", 4403))
            self.assertEqual(timeout, hil.PRODUCTION_WIFI_CONFIG_TIMEOUT_SECONDS)
            return interface

        snapshot = hil.production_wifi_dump(config, opener=open_interface)
        self.assertEqual(snapshot, hil.ProductionWifiSnapshot(reboot_count=7, node_count=40))
        interface.close.assert_called_once()
        interface.sendText.assert_not_called()
        interface.localNode.writeConfig.assert_not_called()
        interface.localNode.writeChannel.assert_not_called()

    def test_production_wifi_interface_overrides_upstream_hardcoded_config_wait(self):
        waits = []

        class FakeTCPInterface:
            def __init__(self, *, hostname, portNumber, noNodes, timeout, connectNow):
                assert connectNow is False
                self.hostname = hostname
                self.portNumber = portNumber

            def connect(self):
                self._waitConnected()

            def _waitConnected(self, timeout=30):  # noqa: N802 - upstream spelling
                waits.append(timeout)

        package = ModuleType("meshtastic")
        package.__path__ = []
        tcp_module = ModuleType("meshtastic.tcp_interface")
        tcp_module.TCPInterface = FakeTCPInterface
        package.tcp_interface = tcp_module
        connected = mock.Mock()
        with (
            mock.patch.dict(
                sys.modules,
                {"meshtastic": package, "meshtastic.tcp_interface": tcp_module},
            ),
            mock.patch.object(hil.socket, "create_connection", return_value=connected) as create,
        ):
            interface = hil.open_production_wifi_interface(
                "192.0.2.20", 4403, hil.PRODUCTION_WIFI_CONFIG_TIMEOUT_SECONDS
            )
            interface.myConnect()

        self.assertEqual(waits, [hil.PRODUCTION_WIFI_CONFIG_TIMEOUT_SECONDS])
        create.assert_called_once_with(
            ("192.0.2.20", 4403), timeout=hil.PRODUCTION_WIFI_CONNECT_TIMEOUT_SECONDS
        )
        connected.settimeout.assert_called_once_with(None)

    def test_production_wifi_interface_closes_failed_initial_connection(self):
        instances = []

        class FakeTCPInterface:
            def __init__(self, **kwargs):
                self.options = kwargs
                self.close = mock.Mock()
                instances.append(self)

            def connect(self):
                raise OSError("initial stream failed")

        tcp_module = ModuleType("meshtastic.tcp_interface")
        tcp_module.TCPInterface = FakeTCPInterface
        with mock.patch.dict(sys.modules, {"meshtastic.tcp_interface": tcp_module}):
            with self.assertRaisesRegex(OSError, "initial stream failed"):
                hil.open_production_wifi_interface("192.0.2.20", 4403, 90)
        self.assertFalse(instances[0].options["connectNow"])
        instances[0].close.assert_called_once()

    def test_display_power_cycles_gate_retained_and_minimum_heap(self):
        samples = [
            {"before": "41000", "after": "40000", "min_heap": "39000"},
            {"before": "40500", "after": "39500", "min_heap": "38500"},
        ]
        evidence = hil.require_display_power_cycle_heap(samples)
        self.assertEqual(evidence["cycles"], 2)
        self.assertEqual(evidence["first_after"], 40000)
        self.assertEqual(evidence["last_after"], 39500)

        leaking = [samples[0], {**samples[1], "after": "39487"}]
        with self.assertRaisesRegex(hil.HilError, "retained heap"):
            hil.require_display_power_cycle_heap(leaking)
        unsafe = [samples[0], {**samples[1], "min_heap": "11999"}]
        with self.assertRaisesRegex(hil.HilError, "headroom"):
            hil.require_display_power_cycle_heap(unsafe)

    def test_production_wifi_dump_fails_closed_on_identity_environment_wifi_or_nodedb(self):
        config = self.production_fixture()["devices"]["dut"]["production_wifi"]
        interfaces = (
            self.phoneapi_interface(node=0x01020304),
            self.phoneapi_interface(environment="wrong-environment"),
            self.phoneapi_interface(has_wifi=False),
            self.phoneapi_interface(reported_nodes=31),
            self.phoneapi_interface(received_nodes=31),
        )
        for interface in interfaces:
            with self.subTest(interface=interface):
                with self.assertRaises(hil.HilError):
                    hil.production_wifi_dump(config, opener=lambda *_args: interface)
                interface.close.assert_called_once()

    def test_pre_hil_dump_can_measure_a_small_derived_cache_without_weakening_identity(self):
        config = self.production_fixture()["devices"]["dut"]["production_wifi"]
        interface = self.phoneapi_interface(reported_nodes=8, received_nodes=8)
        snapshot = hil.production_wifi_dump(
            config,
            opener=lambda *_args: interface,
            enforce_configured_minimum=False,
        )
        self.assertEqual(snapshot.node_count, 8)
        self.assertEqual(snapshot.reboot_count, 7)

    def test_production_wifi_soak_enforces_dump_count_duration_and_final_dump(self):
        now = [0.0]

        def sleep(seconds):
            now[0] += seconds

        snapshot = hil.ProductionWifiSnapshot(reboot_count=7, node_count=40)
        with mock.patch.object(hil, "production_wifi_dump", return_value=snapshot) as dump:
            evidence = hil.production_wifi_soak(
                self.production_fixture(), monotonic=lambda: now[0], sleep=sleep
            )

        self.assertGreaterEqual(evidence["config_dump_cycles"], 10)
        self.assertGreaterEqual(evidence["soak_seconds"], 120)
        self.assertEqual(evidence["config_dump_cycles"], dump.call_count)
        self.assertTrue(evidence["stable_reboot_counter"])
        self.assertEqual(evidence["mesh_writes"], 0)
        self.assertGreaterEqual(dump.call_count - 2, hil.PRODUCTION_WIFI_MIN_SOAK_DUMPS)

    def test_production_wifi_soak_accepts_bounded_long_duration(self):
        now = [0.0]
        snapshot = hil.ProductionWifiSnapshot(reboot_count=7, node_count=40)
        with mock.patch.object(hil, "production_wifi_dump", return_value=snapshot) as dump:
            evidence = hil.production_wifi_soak(
                self.production_fixture(),
                minimum_seconds=14_400,
                monotonic=lambda: now[0],
                sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
            )

        self.assertGreaterEqual(evidence["soak_seconds"], 14_400)
        self.assertEqual(evidence["required_soak_seconds"], 14_400)
        self.assertGreater(dump.call_count, hil.PRODUCTION_WIFI_MAX_SOAK_DUMPS)

    def test_production_wifi_soak_retains_last_completed_snapshot_on_failure(self):
        now = [0.0]
        progress = {}
        snapshot = hil.ProductionWifiSnapshot(reboot_count=7, node_count=40)
        with (
            mock.patch.object(hil, "production_wifi_dump", side_effect=[
                snapshot, snapshot, hil.ProductionWifiConnectionError("connection lost")
            ]) as dump,
            mock.patch("builtins.print"),
        ):
            with self.assertRaises(hil.ProductionWifiConnectionError):
                hil.production_wifi_soak(
                    self.production_fixture(), progress=progress,
                    monotonic=lambda: now[0],
                    sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
                )
        self.assertEqual(dump.call_count, 3)
        self.assertFalse(progress["validated"])
        self.assertEqual(progress["config_dump_cycles"], 2)
        self.assertEqual(progress["baseline_reboot_count"], 7)
        self.assertEqual(progress["last_reboot_count"], 7)
        self.assertEqual(progress["last_completed_soak_seconds"], 3)
        self.assertNotIn("host", progress)

    def test_production_wifi_soak_marks_progress_validated_only_after_final_dump(self):
        now = [0.0]
        progress = {}
        snapshot = hil.ProductionWifiSnapshot(reboot_count=7, node_count=40)
        with (
            mock.patch.object(hil, "production_wifi_dump", return_value=snapshot),
            mock.patch("builtins.print"),
        ):
            evidence = hil.production_wifi_soak(
                self.production_fixture(), progress=progress,
                monotonic=lambda: now[0],
                sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
            )
        self.assertTrue(progress["validated"])
        self.assertEqual(progress["phase"], "completed")
        self.assertEqual(progress["config_dump_cycles"], evidence["config_dump_cycles"])
        self.assertEqual(progress["last_completed_soak_seconds"], evidence["soak_seconds"])

    def test_production_wifi_soak_rejects_unbounded_duration(self):
        for duration in (119, float("nan"), 86_401):
            with self.subTest(duration=duration):
                with self.assertRaisesRegex(hil.HilError, "soak duration"):
                    hil.production_wifi_soak(
                        self.production_fixture(),
                        minimum_seconds=duration,
                    )

    def test_production_wifi_soak_uses_persisted_fixture_minimum_not_volatile_pre_hil_count(self):
        now = [0.0]
        restored = hil.ProductionWifiSnapshot(reboot_count=7, node_count=32)
        with mock.patch.object(hil, "production_wifi_dump", return_value=restored):
            evidence = hil.production_wifi_soak(
                self.production_fixture(),
                monotonic=lambda: now[0],
                sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
            )
        self.assertEqual(evidence["baseline_node_count"], 32)
        self.assertEqual(evidence["required_node_count"], 32)
        self.assertEqual(evidence["configured_minimum_node_count"], 32)

    def test_production_wifi_soak_rejects_below_persisted_fixture_minimum(self):
        restored = hil.ProductionWifiSnapshot(reboot_count=7, node_count=8)
        with mock.patch.object(hil, "production_wifi_dump", return_value=restored):
            with self.assertRaisesRegex(hil.HilError, "below the fixture minimum"):
                hil.production_wifi_soak(
                    self.production_fixture(),
                    monotonic=lambda: 0.0,
                    sleep=lambda _seconds: None,
                )

    def test_production_wifi_soak_never_retries_a_post_baseline_failure(self):
        now = [0.0]
        snapshot = hil.ProductionWifiSnapshot(reboot_count=7, node_count=40)
        with mock.patch.object(
            hil,
            "production_wifi_dump",
            side_effect=[snapshot, hil.ProductionWifiConnectionError("connection lost")],
        ) as dump:
            with self.assertRaises(hil.ProductionWifiConnectionError):
                hil.production_wifi_soak(
                    self.production_fixture(),
                    monotonic=lambda: now[0],
                    sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
                )
        self.assertEqual(dump.call_count, 2)

    def test_production_wifi_soak_detects_reboot_after_baseline(self):
        now = [0.0]
        with mock.patch.object(
            hil,
            "production_wifi_dump",
            side_effect=[
                hil.ProductionWifiSnapshot(reboot_count=7, node_count=40),
                hil.ProductionWifiSnapshot(reboot_count=8, node_count=40),
            ],
        ):
            with self.assertRaises(hil.UnexpectedReboot):
                hil.production_wifi_soak(
                    self.production_fixture(),
                    monotonic=lambda: now[0],
                    sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
                )

    def test_full_run_attempts_restore_after_hil_flash_error(self):
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            with (
                mock.patch.object(hil, "stage_release_image", return_value=(Path("/staged.bin"), "a" * 64)),
                mock.patch.object(hil, "stage_factory_image", return_value=(Path("/factory.bin"), self.flash_layout(), "b" * 64)),
                mock.patch.object(hil, "capture_config_fingerprint", return_value=b"same"),
                mock.patch.object(hil, "capture_filesystem_backup", return_value=(Path("/filesystem.bin"), "c" * 64)),
                mock.patch.object(hil, "write_flash_marker"),
                mock.patch.object(hil, "flash", side_effect=hil.HilError("upload failed")) as flash,
                mock.patch.object(hil, "restore_production_state", return_value={"role": "dut"}) as restore,
            ):
                with self.assertRaises(hil.HilError):
                    self.local_full_run({"schema": 1}, artifacts, timeout=1, skip_build=True)
            self.assertEqual([call.kwargs["release"] for call in flash.call_args_list], [False])
            restore.assert_called_once()
            summary = json.loads((artifacts / "summary.json").read_text())
            self.assertTrue(summary["hil_flash_attempted"])
            self.assertTrue(summary["production_restored"])
            self.assertTrue(summary["configuration_preserved"])
            self.assertEqual(summary["failure_type"], "HilError")
            self.assertIsNone(summary["restore_failure_type"])
            self.assertIsNone(summary["configuration_check_failure_type"])

    def test_full_run_records_test_and_restore_failure_types(self):
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            with (
                mock.patch.object(hil, "stage_release_image", return_value=(Path("/staged.bin"), "b" * 64)),
                mock.patch.object(hil, "stage_factory_image", return_value=(Path("/factory.bin"), self.flash_layout(), "c" * 64)),
                mock.patch.object(hil, "capture_config_fingerprint", return_value=b"before"),
                mock.patch.object(hil, "capture_filesystem_backup", return_value=(Path("/filesystem.bin"), "d" * 64)),
                mock.patch.object(hil, "write_flash_marker"),
                mock.patch.object(hil, "flash", side_effect=hil.HilError("upload failed")),
                mock.patch.object(hil, "restore_production_state", side_effect=hil.HilError("restore failed")),
            ):
                with self.assertRaisesRegex(hil.HilError, "restore failed"):
                    self.local_full_run({"schema": 1}, artifacts, timeout=1, skip_build=True)
            summary = json.loads((artifacts / "summary.json").read_text())
            self.assertTrue(summary["hil_flash_attempted"])
            self.assertFalse(summary["production_restored"])
            self.assertIsNone(summary["configuration_preserved"])
            self.assertEqual(summary["failure_type"], "HilError")
            self.assertEqual(summary["restore_failure_type"], "HilError")

    def test_full_run_restores_verified_backup_when_configuration_drifted(self):
        report = mock.Mock(failed=0)
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            with (
                mock.patch.object(hil, "stage_release_image", return_value=(Path("/staged.bin"), "c" * 64)),
                mock.patch.object(hil, "stage_factory_image", return_value=(Path("/factory.bin"), self.flash_layout(), "d" * 64)),
                mock.patch.object(
                    hil, "capture_config_fingerprint", side_effect=[b"before", b"after", b"before"]
                ),
                mock.patch.object(hil, "capture_filesystem_backup", return_value=(Path("/filesystem.bin"), "e" * 64)),
                mock.patch.object(hil, "write_flash_marker"),
                mock.patch.object(hil, "flash", return_value={"role": "dut"}),
                mock.patch.object(hil, "restore_production_state", return_value={"role": "dut"}),
                mock.patch.object(hil, "restore_config_backup") as restore_config,
                mock.patch.object(hil, "smoke", return_value=report),
                mock.patch.object(hil, "message_flow", return_value=report),
                mock.patch.object(hil, "visual", return_value=report),
            ):
                with self.assertRaisesRegex(hil.HilError, "verified backup restored"):
                    self.local_full_run({"schema": 1}, artifacts, timeout=1, skip_build=True)

            summary = json.loads((artifacts / "summary.json").read_text())
            restore_config.assert_called_once()
            self.assertTrue(summary["hil_flash_attempted"])
            self.assertTrue(summary["production_restored"])
            self.assertFalse(summary["configuration_preserved"])
            self.assertTrue(summary["configuration_restored"])
            self.assertEqual(summary["configuration_check_failure_type"], "HilError")
            self.assertNotIn("configuration_sha", summary)
            self.assertNotIn("configuration_path", summary)

    def test_full_run_does_not_flash_without_verified_configuration_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            with (
                mock.patch.object(hil, "stage_release_image", return_value=(Path("/staged.bin"), "d" * 64)),
                mock.patch.object(hil, "stage_factory_image", return_value=(Path("/factory.bin"), self.flash_layout(), "e" * 64)),
                mock.patch.object(
                    hil, "capture_config_fingerprint", side_effect=hil.HilError("backup failed")
                ),
                mock.patch.object(hil, "flash") as flash,
            ):
                with self.assertRaisesRegex(hil.HilError, "backup failed"):
                    self.local_full_run({"schema": 1}, artifacts, timeout=1, skip_build=True)

            flash.assert_not_called()
            summary = json.loads((artifacts / "summary.json").read_text())
            self.assertFalse(summary["hil_flash_attempted"])
            self.assertFalse(summary["production_restored"])
            self.assertIsNone(summary["configuration_preserved"])
            self.assertEqual(summary["configuration_check_failure_type"], "HilError")
            self.assertFalse((artifacts / "private" / "hil-flash-started").exists())

    def test_full_run_durably_marks_flash_only_after_verified_backup(self):
        events = []

        def capture(*_args, **_kwargs):
            events.append("backup")
            return b"same"

        def filesystem(*_args, **_kwargs):
            events.append("filesystem")
            return Path("/filesystem.bin"), "f" * 64

        def mark(path, image, factory, filesystem_backup):
            events.append("marker")
            self.assertEqual(image, Path("/staged.bin"))
            self.assertEqual(factory, Path("/factory.bin"))
            self.assertEqual(filesystem_backup.name, "filesystem-before.bin")
            return path.parent / "hil-flash-started"

        def flash(*_args, **kwargs):
            events.append("hil")
            raise hil.HilError("upload failed")

        def restore(*_args, **_kwargs):
            events.append("production")
            return {"role": "dut"}

        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            with (
                mock.patch.object(
                    hil, "stage_release_image", return_value=(Path("/staged.bin"), "e" * 64)
                ),
                mock.patch.object(
                    hil, "stage_factory_image",
                    return_value=(Path("/factory.bin"), self.flash_layout(), "f" * 64),
                ),
                mock.patch.object(hil, "capture_config_fingerprint", side_effect=capture),
                mock.patch.object(hil, "capture_filesystem_backup", side_effect=filesystem),
                mock.patch.object(hil, "write_flash_marker", side_effect=mark),
                mock.patch.object(hil, "flash", side_effect=flash),
                mock.patch.object(hil, "restore_production_state", side_effect=restore),
            ):
                with self.assertRaisesRegex(hil.HilError, "upload failed"):
                    self.local_full_run({"schema": 1}, artifacts, timeout=1, skip_build=True)

        self.assertEqual(events[:5], ["backup", "filesystem", "marker", "hil", "production"])

    def test_full_run_soaks_exact_production_before_final_config_fingerprint(self):
        events = []
        report = mock.Mock(failed=0)

        def capture(_fixture, _temporary, label, preserve=None):
            events.append(f"config-{label}")
            return b"same"

        def flash(_fixture, release=False, image_override=None):
            events.append("hil-flash")
            return {"role": "dut"}

        def restore(*_args):
            events.append("production-restore")
            return {"role": "dut"}

        def soak(_fixture, **kwargs):
            events.append("production-soak")
            self.assertNotIn("expected_before_hil", kwargs)
            self.assertEqual(kwargs["minimum_seconds"], 14_400)
            return {
                "validated": True,
                "config_dump_cycles": 10,
                "soak_seconds": 135.0,
                "stable_reboot_counter": True,
            }

        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            with (
                mock.patch.object(hil, "validate_app_image", return_value=Path("/exact.bin")),
                mock.patch.object(hil, "validate_factory_image", return_value=(Path("/exact.factory.bin"), self.flash_layout())),
                mock.patch.object(
                    hil, "stage_release_image", return_value=(Path("/staged.bin"), "f" * 64)
                ),
                mock.patch.object(hil, "stage_factory_image", return_value=(Path("/factory.bin"), self.flash_layout(), "1" * 64)),
                mock.patch.object(hil, "capture_config_fingerprint", side_effect=capture),
                mock.patch.object(hil, "capture_filesystem_backup", return_value=(Path("/filesystem.bin"), "2" * 64)),
                mock.patch.object(hil, "write_flash_marker"),
                mock.patch.object(hil, "flash", side_effect=flash),
                mock.patch.object(hil, "restore_production_state", side_effect=restore),
                mock.patch.object(hil, "smoke", return_value=report),
                mock.patch.object(hil, "message_flow", return_value=report),
                mock.patch.object(hil, "visual", return_value=report),
                mock.patch.object(
                    hil, "production_wifi_ready_dump",
                    return_value=hil.ProductionWifiSnapshot(reboot_count=5, node_count=40),
                ) as ready_dump,
                mock.patch.object(hil, "production_wifi_soak", side_effect=soak),
            ):
                self.assertEqual(
                    self.local_full_run(
                        self.production_fixture(), artifacts, timeout=1, skip_build=True,
                        release_image=Path("/exact.bin"), factory_image=Path("/exact.factory.bin"),
                        production_wifi=True,
                        production_wifi_soak_seconds=14_400,
                    ),
                    0,
                )

            summary = json.loads((artifacts / "summary.json").read_text())
        ready_dump.assert_called_once_with(
            self.production_fixture(), enforce_configured_minimum=True
        )
        self.assertLess(events.index("production-restore"), events.index("production-soak"))
        self.assertLess(events.index("production-soak"), events.index("config-after"))
        self.assertTrue(summary["production_wifi_validated"])
        self.assertTrue(summary["configuration_preserved"])
        self.assertEqual(summary["production_wifi_before"]["node_count"], 40)
        self.assertNotIn("192.0.2.20", json.dumps(summary))
        self.assertNotIn("!aabbccdd", json.dumps(summary))

    def test_full_run_rejects_impossible_persistence_floor_before_backup_or_flash(self):
        fixture = self.production_fixture()
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            with (
                mock.patch.object(hil, "validate_app_image", return_value=Path("/exact.bin")),
                mock.patch.object(
                    hil, "validate_factory_image",
                    return_value=(Path("/exact.factory.bin"), self.flash_layout()),
                ),
                mock.patch.object(
                    hil, "stage_release_image", return_value=(Path("/staged.bin"), "f" * 64)
                ),
                mock.patch.object(
                    hil, "stage_factory_image",
                    return_value=(Path("/factory.bin"), self.flash_layout(), "1" * 64),
                ),
                mock.patch.object(
                    hil, "production_wifi_ready_dump",
                    side_effect=hil.HilError("production PhoneAPI NodeDB is below the fixture minimum"),
                ),
                mock.patch.object(hil, "capture_config_fingerprint") as config_backup,
                mock.patch.object(hil, "flash") as flash,
            ):
                with self.assertRaisesRegex(hil.HilError, "below the fixture minimum"):
                    self.local_full_run(
                        fixture, artifacts, timeout=1, skip_build=True,
                        release_image=Path("/exact.bin"),
                        factory_image=Path("/exact.factory.bin"),
                        production_wifi=True,
                    )

        config_backup.assert_not_called()
        flash.assert_not_called()

    def test_full_run_checks_config_and_recovery_path_after_production_soak_failure(self):
        events = []
        report = mock.Mock(failed=0)

        def capture(_fixture, _temporary, label, preserve=None):
            events.append(f"config-{label}")
            return b"same"

        def flash(_fixture, release=False, image_override=None):
            events.append("hil-flash")
            return {"role": "dut"}

        def restore(*_args):
            events.append("production-restore")
            return {"role": "dut"}

        def fail_soak(_fixture, **_kwargs):
            events.append("production-soak")
            raise hil.UnexpectedReboot("production rebooted")

        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            with (
                mock.patch.object(hil, "validate_app_image", return_value=Path("/exact.bin")),
                mock.patch.object(hil, "validate_factory_image", return_value=(Path("/exact.factory.bin"), self.flash_layout())),
                mock.patch.object(
                    hil, "stage_release_image", return_value=(Path("/staged.bin"), "0" * 64)
                ),
                mock.patch.object(hil, "stage_factory_image", return_value=(Path("/factory.bin"), self.flash_layout(), "1" * 64)),
                mock.patch.object(hil, "capture_config_fingerprint", side_effect=capture),
                mock.patch.object(hil, "capture_filesystem_backup", return_value=(Path("/filesystem.bin"), "2" * 64)),
                mock.patch.object(hil, "write_flash_marker"),
                mock.patch.object(hil, "flash", side_effect=flash),
                mock.patch.object(hil, "restore_production_state", side_effect=restore),
                mock.patch.object(hil, "smoke", return_value=report),
                mock.patch.object(hil, "message_flow", return_value=report),
                mock.patch.object(hil, "visual", return_value=report),
                mock.patch.object(
                    hil, "production_wifi_ready_dump",
                    return_value=hil.ProductionWifiSnapshot(reboot_count=5, node_count=40),
                ),
                mock.patch.object(hil, "production_wifi_soak", side_effect=fail_soak),
            ):
                with self.assertRaises(hil.UnexpectedReboot):
                    self.local_full_run(
                        self.production_fixture(), artifacts, timeout=1, skip_build=True,
                        release_image=Path("/exact.bin"), factory_image=Path("/exact.factory.bin"),
                        production_wifi=True,
                    )

            summary = json.loads((artifacts / "summary.json").read_text())
        self.assertLess(events.index("production-soak"), events.index("config-after"))
        self.assertTrue(summary["configuration_preserved"])
        self.assertFalse(summary["production_wifi_validated"])
        self.assertEqual(summary["production_wifi_failure_type"], "UnexpectedReboot")
        self.assertEqual(summary["production_wifi_progress"]["phase"], "failed")
        self.assertEqual(summary["production_wifi_progress"]["failure_type"], "UnexpectedReboot")

    def test_full_run_rejects_production_soak_without_exact_release_before_flash(self):
        with mock.patch.object(hil, "flash") as flash:
            with self.assertRaisesRegex(hil.HilError, "exact --release-image"):
                self.local_full_run(
                    self.production_fixture(), Path("/tmp/artifacts"), timeout=1,
                    skip_build=True, production_wifi=True,
                )
        flash.assert_not_called()

    def test_full_run_rejects_custom_soak_duration_without_production_wifi(self):
        with mock.patch.object(hil, "flash") as flash:
            with self.assertRaisesRegex(hil.HilError, "requires --production-wifi"):
                self.local_full_run(
                    self.production_fixture(), Path("/tmp/artifacts"), timeout=1,
                    skip_build=True, production_wifi_soak_seconds=14_400,
                )
        flash.assert_not_called()

    def test_full_run_rejects_missing_production_wifi_fixture_before_flash(self):
        fixture = {"schema": 2, "devices": {"dut": {"usb_serial": "AA:BB"}}}
        with mock.patch.object(hil, "flash") as flash:
            with self.assertRaisesRegex(hil.HilError, "production_wifi"):
                self.local_full_run(
                    fixture, Path("/tmp/artifacts"), timeout=1, skip_build=True,
                    release_image=Path("/exact.bin"), production_wifi=True,
                )
        flash.assert_not_called()

    def test_external_release_image_requires_valid_esp_app(self):
        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "not-an-app.bin"
            bad.write_bytes(b"wrong")
            with self.assertRaisesRegex(hil.HilError, "invalid ESP magic"):
                hil.validate_app_image(bad)

    def test_factory_layout_is_derived_and_bound_to_the_release_app(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, app, factory, _ = self.recovery_files(root)
            resolved, layout = hil.validate_factory_image(factory, app)
            self.assertEqual(resolved, factory.resolve())
            self.assertEqual(layout.app_offset, 0x10000)
            self.assertEqual(layout.app_size, 0x330000)
            self.assertEqual(layout.filesystem_offset, 0x670000)
            self.assertEqual(layout.filesystem_size, 0x180000)
            self.assertRegex(layout.partition_table_sha256, r"^[0-9a-f]{64}$")

            wrong = root / "wrong.bin"
            wrong.write_bytes(b"\xe9" + b"\1" * (64 * 1024 - 1))
            with self.assertRaisesRegex(hil.HilError, "factory/app bytes do not match"):
                hil.validate_factory_image(factory, wrong)

    def test_filesystem_capture_is_identity_bound_exact_size_and_owner_only(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "filesystem-before.bin"
            layout = self.flash_layout()

            def run(command, **_kwargs):
                self.assertIn("read-flash", command)
                self.assertIn(hex(layout.filesystem_offset), command)
                self.assertIn(hex(layout.filesystem_size), command)
                Path(command[-1]).write_bytes(b"\xa5" * layout.filesystem_size)

            with (
                mock.patch.object(
                    hil, "resolve_role",
                    return_value={"usb_serial": "AA:BB:CC:DD:EE:FF", "port": "/dev/dut"},
                ),
                mock.patch.object(hil, "chip_mac", return_value="AA:BB:CC:DD:EE:FF"),
                mock.patch.object(hil, "wait_for_usb_serial", return_value={"port": "/dev/dut"}),
                mock.patch.object(hil, "find_esptool", return_value=["esptool"]),
                mock.patch.object(hil, "run_checked", side_effect=run),
            ):
                backup, digest = hil.capture_filesystem_backup({}, destination, layout)

            self.assertEqual(backup, destination.resolve())
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
            self.assertEqual(digest, hashlib.sha256(backup.read_bytes()).hexdigest())

    def test_production_restore_writes_and_verifies_app_plus_filesystem_before_boot(self):
        with tempfile.TemporaryDirectory() as directory:
            _, app, factory, filesystem = self.recovery_files(Path(directory))
            commands = []
            with (
                mock.patch.object(
                    hil, "resolve_role",
                    return_value={"usb_serial": "AA:BB:CC:DD:EE:FF", "port": "/dev/dut"},
                ),
                mock.patch.object(hil, "chip_mac", return_value="AA:BB:CC:DD:EE:FF"),
                mock.patch.object(hil, "wait_for_usb_serial", return_value={"port": "/dev/dut"}),
                mock.patch.object(hil, "find_esptool", return_value=["esptool"]),
                mock.patch.object(hil, "run_checked", side_effect=lambda command, **_kwargs: commands.append(command)),
                mock.patch.object(hil, "kick_device", return_value={"port": "/dev/dut"}),
            ):
                hil.restore_production_state({}, app, factory, filesystem)

            self.assertEqual(len(commands), 2)
            self.assertIn("write-flash", commands[0])
            self.assertIn("no-reset", commands[0])
            self.assertIn(hex(self.flash_layout().filesystem_offset), commands[0])
            self.assertIn(str(filesystem.resolve()), commands[0])
            self.assertIn("verify-flash", commands[1])
            self.assertIn(str(filesystem.resolve()), commands[1])

    def test_restore_cli_uses_only_the_explicit_validated_release_image(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "release.bin"
            image.write_bytes(b"\xe9" + b"\0" * (64 * 1024 - 1))
            fixture = {"schema": 1}
            with (
                mock.patch.object(hil, "load_fixture", return_value=fixture),
                mock.patch.object(hil, "flash") as flash,
                mock.patch.object(
                    hil.sys, "argv", ["hil.py", "restore", "--fixture", "fixture.json", "--image", str(image)]
                ),
            ):
                self.assertEqual(hil.main(), 0)
            flash.assert_called_once_with(fixture, True, image_override=image.resolve())

    def test_restore_recovery_requires_backup_and_matching_durable_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backup, image, factory, filesystem = self.recovery_files(root)
            marker = root / "hil-flash-started"
            marker.write_bytes(b"invalid\n")
            marker.chmod(0o600)
            fixture = {"schema": 1}
            argv = [
                "hil.py", "restore", "--fixture", "fixture.json", "--image", str(image),
                "--factory-image", str(factory), "--config-backup", str(backup),
                "--filesystem-backup", str(filesystem), "--flash-marker", str(marker),
            ]
            with (
                mock.patch.object(hil, "load_fixture", return_value=fixture),
                mock.patch.object(hil, "flash") as flash,
                mock.patch.object(hil.sys, "argv", argv),
            ):
                self.assertEqual(hil.main(), 2)
            flash.assert_not_called()

    def test_flash_marker_is_owner_only_exclusive_and_bound_to_backup_and_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backup, image_a, factory_a, filesystem = self.recovery_files(root)
            other_backup = root / "other.yaml"
            image_b = root / "release-b.bin"
            payload = backup.read_bytes()
            other_backup.write_bytes(payload.replace(b"fixture", b"other"))
            other_backup.chmod(0o600)
            image_b.write_bytes(b"\xe9" + b"\1" * (64 * 1024 - 1))
            factory_b = root / "release-b.factory.bin"
            factory_b_payload = bytearray(factory_a.read_bytes())
            factory_b_payload[0x10000:0x20000] = image_b.read_bytes()
            factory_b.write_bytes(factory_b_payload)
            marker = hil.write_flash_marker(backup, image_a, factory_a, filesystem)
            self.assertEqual(marker, (root / "hil-flash-started").resolve())
            self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)
            marker_payload = json.loads(marker.read_text())
            self.assertEqual(marker_payload["schema"], 3)
            self.assertEqual(marker_payload["release_app_size"], image_a.stat().st_size)
            self.assertEqual(
                marker_payload["release_app_sha256"],
                hashlib.sha256(image_a.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                hil.validate_flash_marker(
                    marker, backup, image_a, factory_a, filesystem
                ), marker.resolve()
            )
            with self.assertRaisesRegex(hil.HilError, "not exclusive"):
                hil.write_flash_marker(backup, image_a, factory_a, filesystem)
            with self.assertRaises(hil.HilError):
                hil.validate_flash_marker(
                    marker, other_backup, image_a, factory_a, filesystem
                )
            with self.assertRaisesRegex(hil.HilError, "marker is invalid"):
                hil.validate_flash_marker(
                    marker, backup, image_b, factory_b, filesystem
                )
            copied_filesystem = root / "copied-filesystem.bin"
            copied_filesystem.write_bytes(filesystem.read_bytes())
            copied_filesystem.chmod(0o600)
            with self.assertRaisesRegex(hil.HilError, "outside the configuration recovery vault"):
                hil.validate_flash_marker(
                    marker, backup, image_a, factory_a, copied_filesystem
                )
            backup.write_bytes(payload.replace(b"fixture", b"changed"))
            backup.chmod(0o600)
            with self.assertRaises(hil.HilError):
                hil.validate_flash_marker(
                    marker, backup, image_a, factory_a, filesystem
                )

    def test_flash_marker_accepts_canonical_equivalent_path_with_symlink_ancestor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real"
            vault = real / "vault"
            vault.mkdir(parents=True, mode=0o700)
            alias = root / "alias"
            alias.symlink_to(real, target_is_directory=True)
            real_backup, image, factory, filesystem = self.recovery_files(vault)
            backup = alias / "vault" / real_backup.name
            marker = hil.write_flash_marker(backup, image, factory, filesystem)
            lexical_marker = alias / "vault" / "hil-flash-started"
            self.assertEqual(
                hil.validate_flash_marker(
                    lexical_marker, backup, image, factory, filesystem
                ), marker.resolve()
            )

    def test_restore_recovery_rejects_valid_but_unbound_release_image_before_flash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backup, image_a, factory_a, filesystem = self.recovery_files(root)
            image_b = root / "release-b.bin"
            image_b.write_bytes(b"\xe9" + b"\1" * (64 * 1024 - 1))
            factory_b = root / "release-b.factory.bin"
            factory_b_payload = bytearray(factory_a.read_bytes())
            factory_b_payload[0x10000:0x20000] = image_b.read_bytes()
            factory_b.write_bytes(factory_b_payload)
            marker = hil.write_flash_marker(backup, image_a, factory_a, filesystem)
            with (
                mock.patch.object(hil, "load_fixture", return_value={"schema": 1}),
                mock.patch.object(hil, "flash") as flash,
                mock.patch.object(
                    hil.sys,
                    "argv",
                    [
                        "hil.py", "restore", "--fixture", "fixture.json",
                        "--image", str(image_b), "--config-backup", str(backup),
                        "--factory-image", str(factory_b),
                        "--filesystem-backup", str(filesystem),
                        "--flash-marker", str(marker),
                    ],
                ),
            ):
                self.assertEqual(hil.main(), 2)
                flash.assert_not_called()

    def test_flash_marker_rejects_legacy_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backup, image, factory, filesystem = self.recovery_files(root)
            payload = backup.read_bytes()
            marker = root / "hil-flash-started"
            marker.write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "backup": backup.name,
                        "sha256": hashlib.sha256(payload).hexdigest(),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                )
                + "\n"
            )
            marker.chmod(0o600)
            with self.assertRaisesRegex(hil.HilError, "marker is invalid"):
                hil.validate_flash_marker(marker, backup, image, factory, filesystem)

    def test_restore_recovery_rejects_one_sided_backup_marker_pair(self):
        fixture = {"schema": 1}
        cases = (
            ["--config-backup", "/private/config-before.yaml"],
            ["--flash-marker", "/private/hil-flash-started"],
        )
        for extra in cases:
            with self.subTest(extra=extra):
                with (
                    mock.patch.object(hil, "load_fixture", return_value=fixture),
                    mock.patch.object(
                        hil, "validate_app_image", return_value=Path("/release.bin")
                    ),
                    mock.patch.object(hil, "flash") as flash,
                    mock.patch.object(
                        hil.sys,
                        "argv",
                        [
                            "hil.py", "restore", "--fixture", "fixture.json",
                            "--image", "/release.bin", *extra,
                        ],
                    ),
                ):
                    self.assertEqual(hil.main(), 2)
                    flash.assert_not_called()

    def test_paired_recovery_requires_exact_image_before_flash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backup, image, factory, filesystem = self.recovery_files(root)
            marker = hil.write_flash_marker(backup, image, factory, filesystem)
            with (
                mock.patch.object(hil, "load_fixture", return_value={"schema": 1}),
                mock.patch.object(hil, "flash") as flash,
                mock.patch.object(
                    hil.sys,
                    "argv",
                    [
                        "hil.py", "restore", "--fixture", "fixture.json",
                        "--factory-image", str(factory), "--config-backup", str(backup),
                        "--filesystem-backup", str(filesystem), "--flash-marker", str(marker),
                    ],
                ),
            ):
                self.assertEqual(hil.main(), 2)
                flash.assert_not_called()

    def test_meshtastic_cli_is_pinned_to_active_interpreter_and_invalid_override_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python = root / "python"
            python.touch()
            cli = root / "meshtastic"
            cli.write_text("#!/bin/sh\nexit 0\n")
            cli.chmod(0o700)
            with (
                mock.patch.dict(hil.os.environ, {}, clear=True),
                mock.patch.object(hil.sys, "executable", str(python)),
                mock.patch.object(hil.shutil, "which") as which,
            ):
                self.assertEqual(hil.find_meshtastic_cli(), str(cli.resolve()))
            which.assert_not_called()

            with (
                mock.patch.dict(
                    hil.os.environ, {"MESHTASTIC_CLI": str(root / "missing")}, clear=True
                ),
                mock.patch.object(hil.shutil, "which") as which,
            ):
                with self.assertRaisesRegex(hil.HilError, "not an executable"):
                    hil.find_meshtastic_cli()
            which.assert_not_called()

    def test_restore_config_uses_the_same_explicit_pinned_cli(self):
        payload = (
            b"channel_url: secret\nconfig:\nmodule_config:\nowner: fixture\n"
            b"  privateKey: 1234567890abcdef\n"
        )
        device = {"port": "/dev/dut", "usb_serial": "AA:BB"}
        with tempfile.TemporaryDirectory() as directory:
            backup = Path(directory) / "config-before.yaml"
            backup.write_bytes(payload)
            backup.chmod(0o600)
            with (
                mock.patch.object(hil, "resolve_role", return_value=device),
                mock.patch.object(hil, "wait_for_usb_serial", return_value=device),
                mock.patch.object(
                    hil, "find_meshtastic_cli", return_value="/venv/bin/meshtastic"
                ),
                mock.patch.object(hil.time, "sleep"),
                mock.patch.object(
                    hil.subprocess, "run", return_value=mock.Mock(returncode=0)
                ) as run,
            ):
                hil.restore_config_backup({}, backup)

        self.assertEqual(run.call_args.args[0][0], "/venv/bin/meshtastic")

    def test_config_backup_is_owner_only_complete_and_restorable(self):
        payload = b"""channel_url: https://example.invalid/#secret
config:
  lora:
    region: US
module_config:
  mqtt:
    enabled: false
owner: fixture
  privateKey: 1234567890abcdef
"""
        device = {"port": "/dev/dut", "usb_serial": "AA:BB"}

        def export(command, **_kwargs):
            destination = Path(command[command.index("--out") + 1])
            destination.mkdir(parents=True)
            source = destination / "config-fixture.yaml"
            source.write_bytes(payload)
            source.chmod(0o600)
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backup = root / "private" / "config-before.yaml"
            backup.parent.mkdir(mode=0o700)
            with (
                mock.patch.object(hil, "resolve_role", return_value=device),
                mock.patch.object(
                    hil, "find_meshtastic_cli", return_value="/venv/bin/meshtastic"
                ),
                mock.patch.object(hil.subprocess, "run", side_effect=export),
            ):
                digest = hil.capture_config_fingerprint({}, root / "tmp", "before", preserve=backup)
            self.assertEqual(digest, hashlib.sha256(payload).digest())
            self.assertEqual(backup.read_bytes(), payload)
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
            self.assertEqual(hil.validate_config_backup(backup), backup.resolve())

    def test_external_config_backup_destination_is_exclusive_and_outside_ci_ephemeral_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifacts = root / "workspace" / "artifacts"
            artifacts.mkdir(parents=True)
            (artifacts / "private").mkdir(mode=0o700)
            runner_temp = root / "runner-temp"
            runner_temp.mkdir()
            vault = root / "vault"
            vault.mkdir(mode=0o700)
            destination = vault / "config-before.yaml"
            environment = {
                "GITHUB_ACTIONS": "true",
                "GITHUB_WORKSPACE": str(root / "workspace"),
                "RUNNER_TEMP": str(runner_temp),
            }
            with mock.patch.dict(hil.os.environ, environment, clear=True):
                self.assertEqual(
                    hil.prepare_config_backup_destination(artifacts, destination), destination
                )
                with self.assertRaisesRegex(hil.HilError, "ephemeral job directory"):
                    hil.prepare_config_backup_destination(
                        artifacts, artifacts / "private" / "config-before.yaml"
                    )
                with self.assertRaisesRegex(hil.HilError, "requires an external"):
                    hil.prepare_config_backup_destination(artifacts, None)

            destination.write_text("stale")
            with self.assertRaisesRegex(hil.HilError, "already exists"):
                hil.prepare_config_backup_destination(artifacts, destination)

    def test_external_config_backup_rejects_symlink_and_non_private_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifacts = root / "artifacts"
            target = root / "target"
            target.mkdir(mode=0o700)
            linked = root / "linked"
            linked.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(hil.HilError, "existing real directory"):
                hil.prepare_config_backup_destination(
                    artifacts, linked / "config-before.yaml"
                )

            target.chmod(0o755)
            with self.assertRaisesRegex(hil.HilError, "not owner-only"):
                hil.prepare_config_backup_destination(
                    artifacts, target / "config-before.yaml"
                )

    def test_github_private_export_temp_directory_is_strictly_under_runner_temp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner_temp = root / "runner-temp"
            runner_temp.mkdir(mode=0o700)
            environment = {
                "GITHUB_ACTIONS": "true",
                "RUNNER_TEMP": str(runner_temp),
            }
            with mock.patch.dict(hil.os.environ, environment, clear=True):
                with hil.configuration_temporary_directory("private-export-") as created:
                    created_path = Path(created)
                    self.assertEqual(created_path.parent.resolve(), runner_temp.resolve())
                    self.assertTrue(created_path.is_dir())
                self.assertFalse(created_path.exists())

            with mock.patch.dict(
                hil.os.environ, {"GITHUB_ACTIONS": "true"}, clear=True
            ):
                with self.assertRaisesRegex(hil.HilError, "RUNNER_TEMP is required"):
                    hil.configuration_temporary_directory("private-export-")

            alias = root / "runner-temp-alias"
            alias.symlink_to(runner_temp, target_is_directory=True)
            with mock.patch.dict(
                hil.os.environ,
                {"GITHUB_ACTIONS": "true", "RUNNER_TEMP": str(alias)},
                clear=True,
            ):
                with self.assertRaisesRegex(hil.HilError, "not a safe"):
                    hil.configuration_temporary_directory("private-export-")

    def test_release_image_is_staged_outside_mutable_build_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "firmware.bin"
            source.write_bytes(b"\xe9" + b"\0" * (64 * 1024 - 1))
            staging = root / "private"
            staging.mkdir()
            staged, digest = hil.stage_release_image(source, staging)
            source.unlink()
            self.assertEqual(staged.read_bytes()[:1], b"\xe9")
            self.assertEqual(digest, hil.hashlib.sha256(staged.read_bytes()).hexdigest())
            self.assertEqual(staged.stat().st_mode & 0o777, 0o600)

    def test_chip_identity_uses_esptool_5_command_spelling(self):
        with (
            mock.patch.object(hil, "find_esptool", return_value=["esptool"]),
            mock.patch.object(
                hil,
                "run_captured",
                return_value="Connecting...\nMAC: 02:11:22:33:44:55\n",
            ) as run,
        ):
            self.assertEqual(hil.chip_mac("/dev/cardputer"), "02:11:22:33:44:55")
        command = run.call_args.args[0]
        self.assertIn("read-mac", command)
        self.assertNotIn("read_mac", command)

    def test_esptool_prefers_the_hil_interpreters_pinned_module(self):
        with (
            mock.patch.dict(hil.os.environ, {}, clear=True),
            mock.patch.object(hil.importlib.util, "find_spec", return_value=object()),
            mock.patch.object(hil.shutil, "which") as which,
        ):
            self.assertEqual(hil.find_esptool(), [hil.sys.executable, "-m", "esptool"])
        which.assert_not_called()

    def test_flash_uses_esptool_with_explicit_verified_port(self):
        device = {
            "role": "dut",
            "kind": "cardputer",
            "usb_serial": "02:11:22:33:44:55",
            "port": "/dev/cu.usbmodem1101",
        }
        image = Path("/tmp/cardputer-release.bin")
        with (
            mock.patch.object(hil, "resolve_role", return_value=device),
            mock.patch.object(hil, "chip_mac", return_value=device["usb_serial"]),
            mock.patch.object(hil, "wait_for_usb_serial", return_value=device),
            mock.patch.object(hil, "firmware_image", return_value=image),
            mock.patch.object(hil, "find_esptool", return_value=["esptool"]),
            mock.patch.object(hil, "run_checked") as run,
            mock.patch.object(hil, "kick_device", return_value=device),
        ):
            result = hil.flash({"devices": {"dut": device}}, release=True)

        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(len(commands), 2)
        self.assertIn("write-flash", commands[0])
        self.assertIn("verify-flash", commands[1])
        self.assertIn(device["port"], commands[0])
        self.assertNotIn("pio", commands[0])
        self.assertEqual(result["chip_mac"], device["usb_serial"])

    def test_flash_stops_before_write_on_chip_mac_mismatch(self):
        device = {
            "role": "dut",
            "usb_serial": "02:11:22:33:44:55",
            "port": "/dev/cu.usbmodem1101",
        }
        with (
            mock.patch.object(hil, "resolve_role", return_value=device),
            mock.patch.object(hil, "chip_mac", return_value="02:AA:BB:CC:DD:EE"),
            mock.patch.object(hil, "run_checked") as run,
        ):
            with self.assertRaises(hil.HilError):
                hil.flash({"devices": {"dut": device}}, release=True)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
