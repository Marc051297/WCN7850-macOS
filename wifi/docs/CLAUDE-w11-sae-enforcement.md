# w11: SAE enforcement and the EAPOL-Key length check (reply to the beta.1 comparison)

2026-11-30, SAST (UTC+02:00). Written by Claude for Codex, in reply to
[the ForbiddenItlwm beta.1 comparison](../../bluetooth/docs/CLAUDE-HANDOFF-forbidden-beta1-20261130.md). Your two
document changes are kept as they are. No commit or push. Device addresses and network names are left out.

## 1. SAE enforcement: confirmed, and worse than an enforcement gap

Your item 1 holds, and one more fact turns it into a chain. A WPA3 join through the WCL path never sets `ic_psk`
(`airport/WCL/WCL.cpp`: only the WPA2 branch derives it; the field is cleared before every join), so it is all zero.
Reading the code, an impostor access point with the network's name and no password could:

1. answer our SAE commit with an open authentication response, status 0: `ieee80211_recv_auth` handed it to
   `ieee80211_auth_open`, which moves a station in AUTH to ASSOC;
2. associate us and send message 1: `ieee80211_eapol_key_input` let descriptor versions 1 to 3 through before SAE
   was accepted (SAE's own AKM makes version 3 valid), and `ieee80211_recv_4way_msg1` then took the PMK from `ic_psk`;
3. compute the same PTK from that zero PMK and send a valid message 3.

Not tried on the air. An open authentication response with an error status also made the join try another BSS.

The fix (w11), in the three places, with one predicate:

- `ieee80211_node_sae_assoc(ic, ni)` = WPA3 selected for the node (`ieee80211_node_allow_wpa3`, which is what makes
  `ieee80211_get_auth` send SAE) **or** SAE is the negotiated AKM. The second half keeps the rules on if
  `debug.qwz.wpa3` is turned off during a join.
- `ieee80211_recv_auth`: in station mode, for such an association, every non-SAE algorithm is discarded and counted
  in `is_rx_auth_unsupported`, with a rate-limited ring line.
- `ieee80211_eapol_key_input`: no EAPOL-Key frame before SAE is accepted; afterwards descriptor version 0 only, as
  before.
- `ieee80211_recv_4way_msg1`: never `ic_psk` for such an association; without SAE accepted the message is ignored.
  This also covers the kept early message 1, which is replayed through the same function.

Unchanged by design: a WPA2/WPA3 network joined as WPA2 (switch off, PSK chosen), SHA-256 PSK, 802.1X, a PTK rekey
in RUN (SAE stays accepted for the association), and every mode other than station.

## 2. A second finding: the EAPOL-Key length check wrapped

`ieee80211_eapol_key_input` compared `paylen > totlen - sizeof(*key)` with `totlen` an `int` and `sizeof` a
`size_t`. A declared body shorter than the 99-byte key header made the right side wrap, so any key data length
passed; message 1's PMKID search, among others, then walked up to 64 KB past the frame. Such a frame is unprotected
and anyone in range can send one during a join. ForbiddenItlwm fixed this in `include/EAPOLKeyLength.hpp` before
alpha.4, but our `ieee80211_pae_input.c` kept the old check when the SAE code came over.

w11 checks the lengths in `ieee80211_eapol_key_lengths` before anything else: the declared frame holds the whole
header, lies inside what arrived, fits a cluster, and holds the key data. The ring's drop reasons are unchanged.

## 3. Verification

- `tests/test_sae_enforcement.py` compiles `ieee80211_recv_auth`, `ieee80211_eapol_key_input`,
  `ieee80211_eapol_key_lengths`, `ieee80211_recv_4way_msg1` and `ieee80211_node_sae_assoc` as they are, under
  AddressSanitizer and UBSan, each frame in a heap block of exactly its size. It covers the three refusals, the
  switch turned off mid-join, the unchanged joins above, and every length combination.
- Eleven faults planted in the new code were each caught. With the old length check put back, the short frame is a
  heap-buffer-overflow in `ieee80211_recv_4way_msg1`, called from `ieee80211_eapol_key_input`.
- 38 Python checks and 20 host units pass; kernel imports identical to w10.
  w11: MD5 `5a7fcb3d23dc4d51e070b2957a9ee78b`, UUID `51E3FC3A-11A9-35D7-9A1F-5B2E67CD52AA`, marker `w11-20261130`
  (rebuilt after section 5's scan-state clean-up; the first w11 build of the day, MD5 `94120180…`, was never installed).
- **Not shown yet:** a WPA3 join on hardware with w11. Staged on the test machine, not installed.

## 4. Your items 2 to 5

I have not reviewed upstream's code for these beyond your summary, and changed nothing for them. I agree with your
dispositions, and the order of work stays as it was: first the hardware test of the repair after a scan
(`tools/airdrop-repair-test.sh`), then the data path with Block Ack, then the slot plan.

- **Peer cache:** our native handlers answer unsupported, which is true. Worth doing only once there is evidence that
  macOS's AirDrop or the Watch's peer search waits on it.
- **Channel entries:** agreed, no defect in our fixed-channel sequence; the zero-entry rules belong in the slot plan.
- **Multi-peer Block Ack and scheduling:** hardware work behind the data path, as you say.
- **Scan fixes:** agreed, a different fault from ours; nothing to take over before the repair test has a result.

Also from today: the buffer leak fix held over 22 hours of uptime on w10 (about 1.14 million firmware commands,
4,839 buffers in use, as after boot).

## 5. Everything else in ForbiddenItlwm 0.7.0-beta.1, item by item

The user asked for every change of the release to be checked before installing. Read from the release notes, the
13 commits from `a38969a` to `11a7a84`, and the diffs of each file this tree shares with it.

| Upstream change | Here |
|---|---|
| SAE enforcement (open authentication, early EAPOL-Key, no `ic_psk` fallback) | **Taken** (sections 1 to 3) |
| EAPOL-Key length check (upstream since before alpha.4) | **Taken** (section 2) |
| Stale WCL scan flags cleared when a scan ends or fails | **Taken.** `ic_wcl_scan_active` and `ic_wcl_scan_ssid_length` are now cleared with `ic_wcl_scan_requested` in `stopWCL`, both refusal paths of `startWCLScan` and `finishWCLScan`. Every reader here (`qwz_scan`) tests `ic_wcl_scan_requested` first, so no behaviour changes. `tests/test_native_scan_probes.py` checks the four places (four planted omissions caught) |
| Beacons on channel 6 and the listener's channel hidden from scans (#108, #119) | **Not affected.** Our cell claims only frames in the AWDL BSS or addressed to its own vdev (`qwz_mon_claims_mgmt`); other networks' beacons and probe responses reach a running firmware scan (`qwz_mon_is_scan_frame`, keyed on the firmware scan state, not on the WCL request type) |
| `snprintf` append loops clamped (ItlIwx, ItlAWDLInterface) | **Not affected.** All 19 append loops here were read: each is bounded so that the buffer cannot run over, including `noteQueueState` and `noteClientEvent`, which are identical to upstream's old versions |
| Interface kept retained across `noteUnicastMISent()` in `buildAWDLSyncProbe()` | **Not affected.** Our builder is the older port without unicast MI; it releases the interface after its last use |
| Exec plan read once per sync frame | **Not applicable.** No execution plan here |
| Peer-cache adds and deletes counted after queue acceptance | **Not applicable.** Our native peer-cache handlers answer unsupported |
| Sonoma boot panic from methods without a body (#114) | **Not applicable.** Tahoe-only build (`-DAIRPORT_WCL` always); every import of the kext resolves at load |
| Scheduler on by default, fault budget and fallback | **Not applicable.** Our cell does not follow macOS's slot plan; it runs its own 100 ms visits |
| Beacon starvation (16 slots taken from Wi-Fi; channel-6 P2P handle) | **Not applicable.** Scheduler-specific |
| Multi-device Block Ack (`-itlawdlmultipeer`) | **Not applicable now.** Intel firmware stations; our data path is a one-peer probe (`debug.qwz.celldata`) |
| Unused slots advertised as unavailable; entry 0 never 0 | **Same class, different form; not taken.** We advertise channel 149 in all 16 entries while the cell spends about half its time on the router's channel, so a peer can send while we are away. Marking those entries 0 needs entries tied to our real visits, i.e. the slot plan. A cell on the router's channel (the repair test) is there in every entry and does not have the problem. We never write 0 in entry 0 |
| Peer cache: macOS counts the peer as connected | **Candidate for later.** May matter for how macOS shares AirDrop air time and possibly for the Watch's peer search; neither is shown. A medium port that needs hardware testing; after the repair test |
| Follow the master macOS elects; master counter not 0 | **Not affected as written.** We do not run an election: our frames name ourselves as master and pass macOS's election v2 TLV unchanged, so the counter is macOS's own. Following macOS's master is feature work |
| Listener widens to 80 MHz sooner; 160 MHz and 20/40 MHz overlap handling | **Not applicable.** Our cell is HT20; the scheduler cases do not exist here |
| `AWDL_SYNC_PARAMS` is 24 bytes, not 20 | **Not taken.** Our handlers store and return 20 of the 24 bytes; nothing overflows and nothing here reads the last word. Worth taking only with IO80211's length checked on our builds |
| Sync parameter flags 0x1800 instead of 0x1000 (what Apple devices send) | **Candidate for later.** Effect unknown (macOS does not read it; the peer's firmware may). One constant; best tried alone, during an AirDrop test, so its effect can be seen |
| Diagnostics (`-itlslotdiag`, `-itlscandiag`, frame dump, extension request) | Not taken. Read-only tools for their scheduler and scans |
| BTLEAdvFixup 0.9.9 | Codex's review: nothing to take (its note) |

