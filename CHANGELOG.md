# Changelog

Releases are on the [Releases page](https://github.com/Marc051297/WCN7850-macOS/releases). Each one lists the exact kext builds it contains.

## 1.0.0 beta 4 (2026-11-30)

A security release for Wi-Fi: WPA3 joins enforce SAE, and a malformed handshake frame can no longer make the driver read past its buffer. Only `AirportWCN7850.kext` changes. Every change of ForbiddenItlwm 0.7.0-beta.1 was checked against this driver; what applies is below, the rest is listed in [`wifi/docs/CLAUDE-w11-sae-enforcement.md`](wifi/docs/CLAUDE-w11-sae-enforcement.md).

| Kext | Version | Build |
|---|---|---|
| `AirportWCN7850.kext` | 0.0.2 | `w11-20261130` (new) |
| `BlueToolFixup.kext` | 2.7.3 | `experimental.9-sleep-guards` (unchanged) |
| `IntelBTPatcher.kext` | 2.5.0 | `1.1.0-experimental.10` (unchanged) |
| `BluetoothWCN7850.kext` | 1.1.0 | (unchanged) |

Hardware results (2026-11-30, macOS 26.7.3 build 25G342, the same WPA2/WPA3 router on channel 44 at 160 MHz):

- WPA3 joins work on build w11: at boot, and on a fresh join after Wi-Fi was turned off and on. The SAE exchange was accepted, the four-way handshake completed with the key from SAE, protected management frames passed in both directions, and the new rules refused nothing.
- Not seen on hardware with w11: a join as plain WPA2 (the test router is joined as WPA3). The test above runs that path through the production code.
- The kernel's 2 KB network buffers in use stood at about 4,870 on w11, as on w10.

- **WPA3 joins enforce SAE.** During a WPA3 join the driver now refuses three things it accepted before: an open authentication reply (it moved the join on without the SAE password exchange), handshake key frames that arrive before SAE has completed, and a handshake whose key would have come from the WPA2 password field (which a WPA3 join leaves all zero). Together these would have let an access point that does not know the password complete a WPA3 join, going by the code; it was not tried on the air. The same rules hold if `debug.qwz.wpa3` is turned off during a join. WPA2 joins, WPA2/WPA3 networks joined as WPA2, SHA-256 PSK and 802.1X are unchanged. Found by comparing with ForbiddenItlwm 0.7.0-beta.1, which made the same three changes.
- **Malformed handshake key frames are dropped before they are parsed.** A key frame that declared a body shorter than its own header passed the length check, and the driver then read up to 64 KB past the frame: anyone in radio range could send one during a join, with a kernel panic the likely result. Shown with AddressSanitizer on the build machine. The rule is the one in ForbiddenItlwm's `EAPOLKeyLength.hpp`, which this tree had not taken over with the WPA3 code.
- The name and type of macOS's last scan request are cleared when the scan ends or is refused, as in ForbiddenItlwm 0.7.0-beta.1. Nothing reads them after the scan today; no behaviour changes.
- Tests: `wifi/tests/test_sae_enforcement.py` compiles the receive functions as they are and checks the refusals, the unchanged joins, and every length combination; eleven faults planted in the new code were each caught.
- The buffer leak fix of beta 3 held over a full day: after 22 hours of uptime on build w10 (beta 3) and about 1.14 million commands to the firmware, the kernel's 2 KB network buffers in use stood at 4,839, as after boot.

## 1.0.0 beta 3 (2026-11-29)

Wi-Fi no longer dies after about three hours of uptime. WPA3-Personal, Wi-Fi 6 and 160 MHz channels work on the test machine, each behind its boot argument. Bluetooth experimental.10. Two kexts change.

| Kext | Version | Build |
|---|---|---|
| `AirportWCN7850.kext` | 0.0.2 | `w10-20261129` (new) |
| `BlueToolFixup.kext` | 2.7.3 | `experimental.9-sleep-guards` (unchanged) |
| `IntelBTPatcher.kext` | 2.5.0 | `1.1.0-experimental.10` (new) |
| `BluetoothWCN7850.kext` | 1.1.0 | (unchanged) |

Hardware results (2026-11-29, macOS 26.7.3 build 25G342, one WPA2/WPA3 Wi-Fi 6 router on channel 44 with a 160 MHz channel, which offers WPA3 without hash-to-element):

- The buffer leak is gone: in the first 9 minutes after the boot of build w10 the driver sent 34,482 commands to the firmware and the kernel's count of 2 KB network buffers in use stayed at about 4,860; it read 4,861 after 26 minutes. On the build before, the count rose by one for every command. Not yet watched past the old three-hour limit.
- WPA3-Personal works: macOS asks for the WPA3 join by itself, the SAE exchange is accepted (hunting-and-pecking), the four-way handshake completes, and protected management frames pass in both directions. Build w10 joined that way at boot.
- 802.11ax works with 2 streams (`itlwm_he=1`), on 80 MHz and, with `-qwzhe160`, on the router's 160 MHz channel: link rate 2161 Mbit/s on build w10. With build w3, three transfers of 30 to 100 seconds to another Wi-Fi client ran at about 270 to 295 Mbit/s without a stall, a figure bounded by that client's own 80 MHz link.
- AirDrop with default settings on build w10: a file sent to an iPhone arrived, at about 58 kB/s (about 20 MB in six minutes). The same file to a Mac on the same network went over the normal Wi-Fi network and arrived at once. Receiving from an iPhone was not measured on this build. See the AirDrop notes below for why sending to an iPhone is slow on this network.
- Bluetooth experimental.10 ran on the test machine all day. Reported working by the maintainer on its first boot: the iPhone finds the Mac for AirDrop, Handoff, an LE mouse, a keyboard, a game controller and Bluetooth audio. Not tested with it: Instant Hotspot, sleep and reconnecting after a wake, a fresh pairing, and the optional `-qcanodupfilter` comparison, which was never switched on.
- Approving with an Apple Watch works. Unlocking the screen with it does not (see below).
- Not run on hardware: WPA3 with hash-to-element, sleep and wake with this Wi-Fi build, the AirDrop repair after a scan. Not measured: Wi-Fi throughput against a wired host.

### Wi-Fi

- **Wi-Fi no longer dies after some hours of uptime.** Every command sent to the firmware kept its 2 KB network buffer for ever: the send completion frees the buffer recorded for its slot, and nothing recorded it. With the AirDrop radio running the driver sends about 14 commands a second, so the kernel's buffer pool was empty after about 3 hours 15 minutes; the firmware then crashed for want of receive buffers, and no restart could succeed until a reboot, because the restart needs buffers too. The fault is in every earlier build, 1.0.0 beta 1 and beta 2 included. Seen on hardware on 2026-11-29: 168,559 of the kernel's 172,038 buffers of that size in use, 7,169 requests denied, on a machine that had not slept. The buffer is now recorded once the send is on its way and freed by its completion; a test sends 24,522 messages through the production routines and checks that each is freed exactly once and that every failure leaves the buffer with the caller. Write-up: [`wifi/docs/CLAUDE-w10-buffer-leak.md`](wifi/docs/CLAUDE-w10-buffer-leak.md).
- WPA3-Personal (SAE) behind the `-itlwmwpa3` boot argument, with `debug.qwz.wpa3` as the switch while running. The exchange, its hash-to-element derivation and the P-256 arithmetic come from ForbiddenItlwm 0.7.0-alpha.4 (OpenBSD's SAE code on BearSSL); the Qualcomm side is this project's.
- An access point that offers WPA3 without hash-to-element is joined with the hunting-and-pecking derivation (this project's own code in `wifi/sae/`; `debug.qwz.saehnp 0` turns it off).
- Management frame protection (802.11w), which WPA3 requires: the group key is handled in software, protected management frames are prepared for the firmware to encrypt, and received ones are checked for replay. It is offered to WPA2 access points that support it as well, but only with the switch on.
- The session key of the four-way handshake is derived correctly for the SHA-256 key types (WPA3-Personal, PSK-SHA256): 384 bits, and the label without its terminating NUL. Before, the access point ignored message 2 and ended the join after eight seconds; a network offering PSK-SHA256 could not be joined for the same reason. The fix is ForbiddenItlwm's.
- A WPA2 passphrase of 33 to 63 characters handed over by macOS is accepted.
- 160 MHz channels for 802.11ax behind the `-qwzhe160` boot argument, with `debug.qwz.he160` as the switch while running. The firmware's own 160 MHz capability and stream count are used, as the current Linux driver does; the width of the access point's channel is read from its VHT, HT and HE operation elements. The association request offers 160 MHz only when the join runs on such a channel. Before, the driver never offered 160 MHz and stayed on the 80 MHz half of the access point's channel.
- Log ring: a line longer than the line buffer keeps its newline (it used to run into the next line), the buffer is 640 bytes, each AirDrop device's channel sequence is shown when it is first heard and when it changes, and the firmware's hardware-mode change events are decoded with their first word as the radio id.
- Tests: both derivations and the key derivation against the test vectors of IEEE Std 802.11-2020 Annex J.10 and an independent model, the refusals, and the rules for what macOS is shown.

### AirDrop

Nothing here changes AirDrop unless a switch is set. The work of the day was to find out why AirDrop to an iPhone became slow, or failed, once the router moved to channel 44, and to prepare the fix.

- What was found: the AirDrop radio of this driver sits on channel 149. With the router on channel 44, the other devices of the network spend 2 to 12 of the 16 entries of their AirDrop schedule on 44 and 1 to 3 on 149, so the radio meets them only briefly, and about a third of its data frames go unacknowledged.
- AirDrop radio on the Wi-Fi channel (off by default): with `qwzawdlsamechan=1` the AirDrop radio starts on the channel Wi-Fi is on when that is 44 or 149. It then needs no visits to another channel, which today take the radio away from Wi-Fi for about half of the time, whether or not AirDrop is in use. Hardware (2026-11-29, set by hand, router on channel 44 at 160 MHz): the interface starts cleanly beside the 160 MHz link, which is unaffected, and hears several times the traffic it gets on 149; but after any real Wi-Fi scan the firmware delivers only frames addressed to the interface itself and no broadcast AirDrop frame, until the interface is started again. Asking for promiscuous reception in the scan does not prevent it, and the firmware advertises neither the promiscuous-receive service nor the receive-filter service.
- Repair after a scan (off by default, not yet tested on hardware): `qwzawdlscanfix=N` puts the AirDrop interface back after each Wi-Fi scan when it is on the Wi-Fi channel, at one of four strengths; the strongest stops and starts it, which is the step that restored reception both times it was done by hand. `qwzawdlscanhold=1` instead answers ordinary scans from the known-network list. `wifi/tools/airdrop-repair-test.sh` finds the lightest strength that works. Notes: [`wifi/docs/CLAUDE-review-and-w9-scan-repair.md`](wifi/docs/CLAUDE-review-and-w9-scan-repair.md).
- AirDrop speed, first step (experimental, off by default): `debug.qwz.celldata` makes the device an AirDrop transfer goes to a proper firmware station of the AirDrop interface and sends its data through the firmware's data path. Today every AirDrop frame goes out singly through the management path at one fixed rate, which is why transfers run at well under 1 MB/s. First hardware runs (2026-11-29): the firmware accepts the station and acknowledges its frames within milliseconds, but more than half went unacknowledged while the radio shared its time between two channels, and no transfer has completed over it yet. A frame the data path reports unacknowledged is sent again like any other; the station is removed when it is no longer used (a station left behind was dropped by the firmware after twelve minutes, which then refused every frame of the AirDrop interface until a restart); and the data path now follows the device that is actually being sent data.
- Received AirDrop data frames are decoded with ForbiddenItlwm's correction of 2026-11-24 for the per-frame extension and presence fields; `-qwzawdldatastrict` restores the old decoding.
- Three further experiments, all off by default and none a fix on this firmware: a scan beside a same-channel AirDrop radio asks for promiscuous management reception (tested: it does not keep the radio hearing), passive listens on the Wi-Fi channel through the scan engine (never run on hardware), and a request to the firmware for promiscuous reception (the firmware does not offer that service). Notes: the `CODEX-*.md` files in [`wifi/docs/`](wifi/docs/).
- The driver publishes `QwzAWDLDataActive` and `QwzAWDLDataActiveChanged` in the I/O Registry: whether AirDrop data moved in the last three seconds, for the Bluetooth side's recorder.

### Apple Watch

- Approving with the Watch works with the Bluetooth kexts as they are: it needs Bluetooth only.
- Unlocking the screen does not work. The Bluetooth part completes (the Watch connects and the keys are exchanged within a second). macOS then looks for the Watch on the AirDrop radio for ten seconds and does not find it ("Ranging Timeout: Couldn't Find Peer"), and behind that step it asks the Wi-Fi card for a keyed distance measurement (ranging), which this driver does not implement and answers as unsupported. This build logs those requests, and the service that asks for an AirDrop peer, so that what macOS needs can be read. No measurement is faked.

### Bluetooth (experimental.10, only `IntelBTPatcher.kext` changes)

- The random address of an advertising set is sent to the controller again immediately before the set is first enabled. `-qcaadvretryoff` turns this off.
- An optional comparison for discovery, off unless `-qcanodupfilter` is given: the duplicate filter is switched off in extended scan requests. `-qcadupfilteroff` forces it off. Its effect on the Qualcomm controller, and on power use, is not measured.
- New diagnostic counters in the I/O Registry (`QcaContinuityEnable…`, `QcaContinuity…Scan…`). They count USB completions, not what the controller accepted or sent.
- The release binary no longer carries debug metadata.
- New read-only diagnostic tools: recorders for Continuity and Apple Watch sessions (`bluetooth/tools/`), with the test protocol for sleep and AirDrop timing in `bluetooth/docs/`.
- Neither change is claimed to make AirDrop find devices sooner or transfer faster; the hardware results above are a check that nothing regressed. Description and test procedure: [`bluetooth/docs/experimental-10-advertising.md`](bluetooth/docs/experimental-10-advertising.md).

## 1.0.0 beta 2 (2026-11-15)

Bluetooth experimental.9: the Mac can be put to sleep again. Only `BlueToolFixup.kext` changes.

| Kext | Version | Build |
|---|---|---|
| `AirportWCN7850.kext` | 0.0.2 | `f2v-20261115` (unchanged) |
| `BlueToolFixup.kext` | 2.7.3 | `experimental.9-sleep-guards` |
| `IntelBTPatcher.kext` | 2.5.0 | `1.1.0-experimental.6` (unchanged) |
| `BluetoothWCN7850.kext` | 1.1.0 | (unchanged) |

- A Bluetooth LE mouse or keyboard no longer cancels sleep: its activity is not reported as user activity while the Mac is going to sleep.
- Bluetooth no longer keeps the Mac awake when idle: nearby devices' advertisements of one kind no longer renew the stay-awake request. Their content is still processed.
- New off switches: `-qcabsleepoff` (both), `-qcabhidoff`, `-qcabidleoff`.

Tested on the test machine on 2026-11-15: a manual sleep with a Bluetooth LE mouse connected reached sleep and woke by the power button, and Bluetooth held no stay-awake request in ten samples over a minute of idle time (before: 24 of 24). Not confirmed yet: automatic sleep when idle, a long sleep, and the full device check after a wake. Details in the [Bluetooth sleep notes](bluetooth/docs/experimental-9-sleep.md).

## 1.0.0 beta 1 (2026-11-15)

The first release from this repository. Tested on macOS Tahoe 26.7.3 (25G342).

| Kext | Version | Build |
|---|---|---|
| `AirportWCN7850.kext` | 0.0.2 | `f2v-20261115` |
| `BlueToolFixup.kext` | 2.7.3 | `experimental.8-extended-legacy-peer` |
| `IntelBTPatcher.kext` | 2.5.0 | `1.1.0-experimental.6` |
| `BluetoothWCN7850.kext` | 1.1.0 | |

What works on the test machine with this set:

- Wi-Fi with WPA2 and WPA3 transition networks, 802.11ac; the driver recovers after sleep and wake.
- AirDrop in both directions through a native `awdl0` interface: about 670 kB/s receiving, about 255 kB/s sending.
- Personal Hotspot and Instant Hotspot on 2.4 and 5 GHz.
- Bluetooth pairing, audio, and LE mice, keyboards and game controllers.

Changes in the last Wi-Fi builds before this release:

- **f2v:** background scans no longer interrupt a running AirDrop transfer; the firmware protects management frames only when the join agreed to it, which stopped an iPhone's 5 GHz hotspot from dropping the connection right after the key handshake; no full scan after leaving a network; AirDrop send rate 24 Mbit/s.
- **f2u:** unacknowledged AirDrop data frames are sent again; the country code reaches the firmware, which opens the 5 GHz channels for active scanning.
- **f2t:** the beacon counters macOS's link watchdog reads are kept valid, which ended a disconnect 60 seconds after every join.
- **f2s:** a join scans the channel macOS names first (joins in about 0.25 s); a failed join leaves the network cleanly instead of blocking all scans; measured noise.

Known problem in this release: with a Bluetooth LE mouse connected, macOS cancels sleep about a second after it begins, and Bluetooth keeps the Mac from sleeping on its own when idle. Fixed in beta 2.

The other known limits are in the [README](README.md#known-limits).
