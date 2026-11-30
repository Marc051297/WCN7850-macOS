# ForbiddenItlwm beta.1 comparison for Bluetooth and Wi-Fi

2026-11-30, SAST (UTC+02:00). Read-only source review against this
repository's `6bacb34` (1.0.0 beta 3). No driver source, binary, boot
argument or machine setting changed. No installation, commit or push.

The release is [0.7.0-beta.1](https://github.com/retropineaple/ForbiddenItlwm/releases/tag/v0.7.0-beta.1),
published on November 29. Its annotated tag resolves to
`11a7a84880cb08f5905e82d5b2987307fc649ca0`. The comparison against our
previously inspected `a38969a` contains 13 commits and 69 changed files;
this is newer than the source used for the November 29 audit.

## Bluetooth: findings and disposition

No new Bluetooth functional correction requiring a port was identified in
this delta. In particular, upstream `BTLEAdvHci.hpp` and
`BTLEAdvPatches.hpp` are byte-for-byte unchanged from the prior inspected
revision. Existing Qualcomm-specific addressing, retry, sleep guards and
owned asynchronous USB requests should be retained.

| Upstream change | Our source and disposition |
|---|---|
| Resolve APFS verification function before boot symbols disappear | Different hook architecture. Our `qcaSetupPageGuard` resolves `_VNOP_VERIFY` and `_vnop_verify_desc` in Lilu's startup callback; later `qcaInstallVerifier` reads the checked vnode operation vector. It never resolves `_apfs_vnop_verify` on an APFS load notification. No transplant of their KC symbol walker is warranted. |
| Patched-page ledger grows from 12 to 32 | Ours already uses `ValidatedPages<32>`, with helper-page reservation, vnode isolation, original-page checks and bounded restoration. |
| Descriptor, null and hook-result checks | Our HCI path already bounds requests by the HCI command size, verifies descriptor capacity and read length, and owns rewritten buffers. Their corrected interrupt-pipe initializer return type does not apply: our additions do not install that pipe hook. Our verifier installation checks descriptor/layout, vnode fields and write-enable success. |
| Read-only advertising parameters/history | New diagnostic facility upstream. Our counters and continuity recorder do not provide the same complete per-set interval/channel/PHY/TX-power history. This is an optional diagnostic improvement, not a demonstrated missing functional fix. If added, keep it bounded and payload/address-free, with an independent opt-in switch. |

The upstream panic fix is in
[`kern_start.cpp`](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/BTLEAdvFixup/kern_start.cpp#L166)
and [`BTLEAdvKcSymbol.hpp`](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/BTLEAdvFixup/BTLEAdvKcSymbol.hpp).
It avoids a late symbol-table lookup that can access freed memory without
`keepsyms=1`. That specific lookup is absent from our path. This is a
source-level distinction, **not a hardware demonstration that our build
boots without `keepsyms=1`**. Do not remove that argument merely because of
this release.

Our relevant files are [QcaPageGuard.inc](../compat/QcaPageGuard.inc),
[QcaValidatedPages.hpp](../compat/QcaValidatedPages.hpp),
[QcaVerifyLayout.hpp](../compat/QcaVerifyLayout.hpp),
[QcaBluetoothHooks.inc](../compat/QcaBluetoothHooks.inc) and the
[BlueToolFixup integration patch](../patches/bluetoolfixup-continuity.patch).

Do not install upstream BTLEAdvFixup alongside our IntelBTPatcher or copy
its `-btleadv*` flags into the Qualcomm setup. Its USB hook overlaps the
IntelBTPatcher hook, and its Intel-specific behavior is not a replacement
for our tested path. Our `-qcaadv` and optional `-qcanodupfilter` controls
remain unchanged. No build-gate expansion to another macOS build was made.

## Wi-Fi findings for Claude

These are source-review leads, not instructions to enable Intel defaults
on Qualcomm. No Wi-Fi implementation was changed in this review.

1. **Review SAE enforcement first.** Upstream now refuses non-SAE
   authentication on a selected SAE BSS and EAPOL-Key input before SAE
   acceptance, and removes the SAE-to-PSK fallback. Our
   `ieee80211_recv_auth` still routes an Open Auth frame to
   `ieee80211_auth_open` without that SAE-BSS rejection. Our
   `ieee80211_recv_4way_msg1` still has the `ic_psk` fallback when SAE was
   not accepted, and the input descriptor check is conditional on SAE
   already being accepted. Audit the selected AKM/state checks and early
   EAPOL storage/replay together; add adversarial receive-path tests while
   preserving WPA2 and transition-network behavior. This is an observed
   enforcement gap, not a demonstrated exploitable authentication bypass.
   References: [authentication guard](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/itl80211/openbsd/net80211/ieee80211_input.c#L2436),
   [EAPOL guard and PMK selection](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/itl80211/openbsd/net80211/ieee80211_pae_input.c#L145).

2. **Native peer-cache participation is a new reference.** Our native
   `getPEER_CACHE_MAXIMUM_SIZE` and `setPEER_CACHE_CONTROL` still return
   unsupported. Upstream's
   [peer-cache model](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/include/AWDLPeerCache.hpp)
   and [native integration](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/ForbiddenItlwm/AirportItlwmV2.cpp#L374)
   are useful ABI/lifecycle references. Port only after tying acceptance,
   capacity and completion to actual Qualcomm peer/backend state. Do not
   report firmware cache success merely because a host indication was
   queued; retain the user's prohibition on synthetic success events.

3. **Keep advertised channel presence truthful.** Upstream's
   [`advertisedEntry` / `advertisedEntryZero`](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/include/AWDLChannelMix.hpp#L179)
   distinguish unavailable slots and prohibit an unavailable first entry.
   Our fixed-channel builder currently fills all 16 entries with a
   nonzero listener channel, so it does not have that exact zero-entry
   defect. It also does not execute the new native slot plan. Use these
   rules when implementing that plan; do not insert unavailable entries
   without matching the actual Qualcomm radio schedule.

4. **Multi-peer BA and the scheduler remain hardware work.** Upstream's
   [per-peer BA rules](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/include/AWDLBaTxRules.hpp),
   [master following](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/include/AWDLSessionFollow.hpp)
   and [fault-budget model](https://github.com/retropineaple/ForbiddenItlwm/blob/11a7a84880cb08f5905e82d5b2987307fc649ca0/include/AWDLSchedRestart.hpp)
   are reviewable portable logic. The Intel stations, queues, firmware
   timing requests and width changes are not Qualcomm command definitions.
   Keep the persistent reception, real peer/data queue and measured slot
   execution gates from the prior audit. A default-on flag does not
   implement those pieces here.

5. **Scan fixes are not automatically the same fault.** Their changed
   beacon routing and WCL scan-state cleanup warrant comparison, but our
   hardware record is loss of AWDL broadcasts after a station scan while
   infrastructure remains alive. Claude's w9 repair levels and w10 buffer
   leak fix must be preserved and evaluated on their own evidence. Do not
   replace them with the Intel filter logic.

## Updated Qualcomm and Watch baseline

Claude's [w9 review](../../wifi/docs/CLAUDE-review-and-w9-scan-repair.md)
decodes saved firmware boot bitmaps and establishes **service 145 absent**
on the recorded firmware. The new capability observer is still useful,
but our PDEV persistent-RX controller cannot enable on that firmware. The
older November 29 note's "unknown" describes what was known when it was
written; it is no longer the best evidence available. Do not spend another
hardware round trying to enable that command without a genuine capability
change.

The [beta 3 handoff](../../wifi/docs/CLAUDE-beta3-release.md) records w10
and experimental.10 in the combined release, and the w10 buffer leak fix
as hardware-confirmed. It also records Watch BLE completion within a
second followed by AWDL peer timeout. No fresh machine observation was
made in this review. Beta.1 supplies no verified secure Watch-ranging
implementation to port, and it is not evidence that our Bluetooth path
needs replacing to fix lock-screen unlock.

## Validation and handover

`bash bluetooth/scripts/test-continuity.sh` passes on the current tree,
including the sanitizer-backed HCI, asynchronous ownership, advertising,
validated-page, verifier-layout and actual page-callback tests, installer
rollback tests, and recorder/Watch diagnostics checks. No driver source
changed, so no replacement kext was built or offered.

Hardware sleep/wake, fresh pairing, Instant Hotspot on experimental.10,
duplicate-filter comparison and booting without `keepsyms=1` were not
tested here. The outstanding hardware checklist remains in the existing
experimental.10 and sleep handoffs. Private source snapshots and test
output are outside the repository.
