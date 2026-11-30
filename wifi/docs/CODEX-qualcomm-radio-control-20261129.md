# Qualcomm radio control: implementation and remaining proof

2026-11-29, SAST (UTC+02:00). Local implementation following the
[repository audit](CODEX-AWDL-repository-audit-20261129.md).
No new hardware test, driver installation, boot-argument change, commit or
push. The last confirmed installed Wi-Fi build remains w7. Bluetooth was
not changed.

**Update, 2026-11-30:** Claude's [w9 review](CLAUDE-review-and-w9-scan-repair.md)
decodes the saved firmware boot bitmaps and establishes that service 145
is absent on the recorded firmware. The controller therefore cannot enable
on that firmware. Later mentions of unknown support below preserve the
state of the original investigation. See the
[beta.1 comparison](../../bluetooth/docs/CLAUDE-HANDOFF-forbidden-beta1-20261130.md)
for the current source-review handoff.

## What is possible

Qualcomm has a real channel-control interface we can use; Intel's firmware
commands are not required. Persistent reception has a candidate interface,
but its effectiveness on the loaded firmware remains unproven.

| Operation | Evidence | Status here |
|---|---|---|
| Remain on a channel, receive management frames, cancel the visit | Qualcomm's [ath12k ROC implementation](https://lists.infradead.org/pipermail/ath12k/2024-January/001208.html) explicitly lists WCN7850 among its tested devices | Existing scan-based visit engine retained; new RX control waits for actual terminal events |
| Persistent PDEV promiscuous reception | Qualcomm [firmware API](https://github.com/OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8650/blob/38d50357db2728300a61b6f757f2d3a09651c155/vendor/qcom/opensource/wlan/fw-api/fw/wmi_unified.h#L25865) defines the command and requires advertised service 145 | Default-off controller implemented; firmware support and RF behavior not established |
| Independent monitor reception | The port contains RXDMA filter/ring plumbing, but monitor-status allocation, configuration and processing are disabled | Requires DMA/status-buffer work; not enabled by this change |
| Firmware peer data queues and Block Ack | Existing single-peer probe plus upstream ath12k peer/data machinery | Separate implementation work; this change does not replace the management TX lane |
| Accurate availability-window scheduling | Actual ROC events provide observations, not a proven scheduling deadline | Requires measured timing and integration with the native clock/channel plan |
| Watch secure distance measurement | No verified compatible implementation found in the inspected paths | Still unsupported; no fabricated capability or result |

The ROC upstream result used a different firmware revision and operating
system. It proves that this chip family has the mechanism, not that our
macOS scheduling, receive filtering or coexistence is already correct.

## Implemented: opt-in persistent home-channel RX

The new controller is deliberately limited to a native AWDL listener on
the station's **same primary channel**. It does not change channel, width,
TX rate, transmit power, regulatory policy, Bluetooth or coexistence
parameters. It does not silently fall back to another filter command.

Source:

- [qwz_radio_rx.h](../qwz/qwz_radio_rx.h): host state machine, independent
  of kernel and transport code.
- [qwz_mon.c](../qwz/qwz_mon.c): real listener/scan/power/credit admission,
  nonblocking WMI submission, scan and shutdown integration.
- [qwz.c](../qwz/qwz.c): fresh firmware-service observation and scan/ROC
  lifetime notifications.
- [QwzAWDLRadio.cpp](../airport/awdlnative/QwzAWDLRadio.cpp): read-only
  I/O Registry diagnostics.

The existing PDEV command is a 12-byte fixed record: TLV header, PDEV ID,
enable value; its TLV payload is eight bytes. The command ID is `0x4033`.
These were checked against Qualcomm's published API, rather than inferred
from Intel or Realtek constants. A transport return of zero means only
that the host submitted the command. There is no verified firmware/RF
acknowledgement for this operation in the implemented path.

Admission requires all of the following:

1. A ready, non-crashed current firmware lifetime, with no pending power
   transition.
2. Freshly advertised `WMI_TLV_SERVICE_RX_PROMISC_ENABLE_SUPPORT` (145).
3. A running, native-owned listener with its real AWDL address and RX
   callback, alongside a joined station on the same primary channel.
4. No station scan, requested station scan, channel-visit submission or
   outstanding real channel visit.
5. No legacy promiscuous-filter owner, and enough transport credits to
   submit without waiting while retaining an infrastructure credit.

No initial command is sent with the switch off, on unsupported firmware,
or for an off-channel listener. The already installed w7 cannot expose
the new fresh service snapshot. Service 145 on the test machine is
therefore still **unknown**, not assumed present.

### Lifecycle and failure behavior

An enable submission creates a cleanup obligation, called `lease` in the
diagnostics. It is not proof of RF reception. Even a failed enable keeps
that obligation conservatively until a disable is submitted or a real
firmware epoch change makes the old state irrelevant.

A real scan completion marks the policy dirty; the next admitted tick
reapplies it once. Successful submissions are not repeated on every tick.
The scan hook itself does not send firmware commands. A channel change,
listener stop or explicit switch-off requests disable; if transport is
temporarily unavailable, cleanup remains pending and the existing watchdog
can retry after the native timer has stopped. A host-only listener reset
does not pretend that firmware filtering was restored.

Cancellation submission is not scan completion. The new observer keeps a
visit busy until its matching `COMPLETED`, `DEQUEUED` or `START_FAILED`
event, or firmware reattachment. `PREEMPTED`, `BSS_CHANNEL` and
`FOREIGN_CHAN_EXIT` do not release ownership. Missing terminal events keep
this experiment blocked rather than inventing completion or resetting the
radio. The older visit scheduler is otherwise unchanged: its blocking
scan-start sender and all deadline/arbitration behavior still need separate
review before claiming a complete Qualcomm scheduler.

The dedicated persistent-RX sender uses the existing **nonblocking** WMI
transport while holding the driver gate. It respects this port's buffer
ownership on credit, CE and DMA-map failures. Errors retry at one-second
spacing, with four attempts per revision; writing the switch again or a
new scan invalidation rearms that budget. Pending power/scans/credits defer
a command rather than being reported as successful restoration.

The fresh service observer is separate from the driver's accumulated
`svc_map`. It resets on firmware attachment and reads both the base
nibble-format bitmap and extended full-word bitmap. An old service bit
cannot authorize an enable on newly attached firmware. The existing
capability map and its consumers are left intact.

### Switches and observations

These controls exist in source and the offline artifact only, not in the
installed w7 build. They are documented for a future controlled test;
this note is not an installation request.

| Control | Default and meaning |
|---|---|
| `qwzawdlrxctl=1` | Boot opt-in; absent or `0` leaves it off |
| `debug.qwz.nativerxctl=1` | Runtime opt-in, subject to admission |
| `debug.qwz.nativerxctl=0` | Requests disable of this controller's lease; completion may be deferred |
| Write either runtime value again | Rearms bounded transport retries; only `0` and `1` are accepted |
| `QwzAWDLRadioControl` | Read-only dictionary, published with the existing radio statistics |

The dictionary exposes `epoch`, `servicesReady`, `services`, `requested`,
`lease`, `dirty`, enable/disable submission counts, transport errors,
consecutive failures, last error, invalidation count and `status`.
`enable-submitted-unverified` and `disable-submitted-unverified` deliberately
describe submissions, not measured RF state.

`services` is a **compact diagnostic mask**, not the raw WMI bitmap:

| Bit | WMI service |
|---|---|
| 0 | Scan offload (1) |
| 1 | Block Ack (9) |
| 2 | Adaptive OCS (39) |
| 3 | Dual-band simultaneous support (70) |
| 4 | VDEV RX filter (105) |
| 5 | P2P listen offload (106) |
| 6 | Off-channel WMI TX (123) |
| 7 | Off-channel data TID (144) |
| 8 | PDEV RX promiscuous support (145) |

## Why the other filter interfaces were not substituted

Qualcomm's `WMI_VDEV_PARAM_RX_FILTER` describes DS/address-class **drop
masks**. Its add-MAC-to-RX-filter command is documented for MAC
randomization, with address and frequency; it is not a documented AWDL
BSSID exception. P2P listen offload includes P2P device-type and probe
response templates, so its existence does not prove arbitrary persistent
AWDL broadcast reception. These are different mechanisms, not interchangeable
ways to implement Intel's listener filter.

The current macOS port also cannot safely obtain a full monitor backend by
flipping an existing flag. `qwz_dp_mon_rings_alloc` leaves status-ring
allocation disabled, `qwz_dp_rx_reap_mon_status_ring` is compiled out, and
`qwz_mac_config_mon_status_default` explicitly disables the setup because
it triggers mbuf corruption. The new work does not re-enable those blocks
or replace infrastructure RXDMA filters. This is evidence of unfinished
monitor plumbing, **not proof of the exact cause** of the w7 broadcast loss.

If service 145 is absent or ineffective, the next receive backend requires
completing the real monitor/DMA ownership path, then proving coexistence
with the station. That is larger work than another scan-flag experiment.

## Local verification and hardware acceptance

Final build-machine verification on 2026-11-29:

- All **34 Python checks** and **20 AWDL/WCL host units** pass. The host
  units and the production-backend harness run under ASan/UBSan.
- New state-machine tests cover all default-off prerequisite combinations,
  scan invalidation, uncertain enable cleanup, stop/channel/epoch changes,
  retry exhaustion and rearming, and 25,000 mixed transitions.
- The backend harness compiles production capability parsing, admission
  and WMI-building functions against a mocked transport. It checks the
  actual command layout, fresh versus stale service bits, credits, power
  and scan blocking, and buffer ownership on transport errors.
- Real visit-event tests cover completion after host stop, nonterminal
  events and duplicate terminal events.
- The Airport kext builds; its **1,141 kernel imports are unchanged** from
  the preceding audit build. The artifact remains outside the repository
  for offline validation and is not a versioned hardware test package.

These results establish host behavior and compilation. They do not prove
that firmware accepts the command, preserves station reception, restores
AWDL discovery after scans, improves throughput, or fixes Watch unlock.

Before packaging an enabled test, establish fresh advertised services.
Then compare real broadcast PSF/MIF delivery and native peer refresh before
and after a deliberate scan, with the station's traffic and 160 MHz width
intact. Repeat with switch-off, channel changes, disconnect/rejoin and
firmware recovery; verify a pending disable is eventually submitted. Keep
packet captures and private identifiers outside the public repository.
Only after that receive gate passes should the peer data/BA backend and
slot-plan execution be treated as the next speed work.
