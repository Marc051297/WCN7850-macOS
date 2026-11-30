//
//  QwzAWDLRadio.cpp
//  AirportWCN7850
//
//  The radio side of the native AWDL port, slice F2-1 (docs/forbiddenitlwm-port-map-2026-11-13.md, R1-R7). The radio is
//  the K5/K6 cell beside the station (qwz/qwz_mon.c, debug.qwz.moncoex=1, debug.qwz.mon=<the station's channel>); this
//  file only connects it to the Apple half (QwzAWDLController.cpp):
//    receive:  every frame the capture path sees (qwz_mon_set_native_rx) is classified here, in the gate: AWDL action
//              frames go to the peer manager through receiveAWDLActionFrame (channel and RSSI attached), AWDL data frames
//              to awdl0 through observeAWDLDataFrame;
//    transmit: a timer on the controller's work loop (the gate) sends our sync frame (buildAWDLSyncProbe: Apple's MI or
//              a PSF) every 45 ms idle / 100 ms while data moves, pumps awdl0's packets (buildAWDLTransmit) through the
//              cell while it has room, and completes them (serviceAWDLTransmit). Every 2 ms while data moves, else 20 ms.
//  Nothing here starts or stops the cell; with no cell the timer idles and frames are not sent. What Intel's listener
//  context does on its own (promiscuous RX, a station per peer, aggregation) is the cell's business (K6 WBM tap, TDLS
//  peers) and later slices.
//
//  Copyright (c) 2026. GPL-2.0-or-later (see LICENSE).
//
#include "AirportItlwmV2.hpp"
#if defined(ITL_AWDL_NATIVE)
#include "QwzAWDLInterface.hpp"
#include <AWDLFrameParser.hpp>
#include <AWDLProbePolicy.hpp>
#include "qwz_mon.h"
#include "qwz_life.h"	/* W9: qwz_nativescanfix */
#include <AWDLVisitPlan.hpp>
#include "qwz_log.h"
#include <sys/mbuf.h>

extern IO80211WorkQueue *_fWorkloop;

/* The channel our sync frames name: the cell's while it runs, else 149 (the frames are not sent then anyway). */
unsigned itlAWDLFixedChannel()
{
	const int cell = qwz_mon_status();
	return cell > 0 ? unsigned(cell) : 149;
}

/* 128 would claim 80 MHz on 149; the cell is HT20, so 0. */
unsigned itlAWDLChannelClass()
{
	return 0;
}

namespace {
constexpr uint64_t kDataActiveUS = 1000000;		/* data moved in the last second: fast pacing */
/*
 * W4, for the Bluetooth side (which must not key anything on awdl0 existing): QwzAWDLDataActive in the I/O Registry is
 * true from the first native AWDL unicast data frame sent or received until three seconds have passed without one,
 * so that the gaps while the other device is on another channel do not make it flap. QwzAWDLDataActiveChanged is the
 * uptime in milliseconds of its last change (the clock of the log ring's timestamps). Both are read-only evidence.
 */
constexpr uint64_t kDataActivePublishHoldUS = 3000000;
constexpr uint64_t kSyncDataIntervalUS = 100000;	/* sync frame every 100 ms while data moves */
constexpr unsigned kPumpBudget = 16;			/* awdl0 packets per tick at most */
constexpr unsigned kScratchBytes = 2400 + 4;		/* QWZ_MONTX_MAXFRAME plus the four bytes the hand-off expects */

uint64_t nowUS()
{
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
	return ns / 1000;
}
}

void AirportItlwm::awdlNativeRadioStart()
{
	int value = 0;

	if (awdlNativeTimer != nullptr)
		return;
	awdlNativeRssiFallback = -60;
	if (PE_parse_boot_argn("itlawdlrssi", &value, sizeof(value)) && value <= -20 && value >= -95)
		awdlNativeRssiFallback = value;
	memset(&awdlNativeStats, 0, sizeof(awdlNativeStats));
	awdlNativeLastSyncUS = awdlNativeLastDataUS = awdlNativeLastPublishUS = 0;
	awdlNativeDataActivePublished = -1;
	awdlNativeLastRxBytes = awdlNativeLastAckedBytes = 0;
	awdlNativePeerTiming.reset();
	memset(awdlNativeSeqSeen, 0, sizeof(awdlNativeSeqSeen));
	awdlNativeTimingCell = 0;
	int timingOff = 0;
	awdlNativePeerTimingEnabled = !PE_parse_boot_argn("-qwzawdlpeerpauseoff", &timingOff, sizeof(timingOff));
	if (awdlNativeScratch == nullptr)
		awdlNativeScratch = static_cast<uint8_t *>(IOMalloc(kScratchBytes));
	awdlNativeTimer = IOTimerEventSource::timerEventSource(this, awdlNativeTimerFired);
	if (awdlNativeTimer == nullptr || getWorkLoop()->addEventSource(awdlNativeTimer) != kIOReturnSuccess) {
		OSSafeReleaseNULL(awdlNativeTimer);
		qwz_log("airport: awdl0: native radio: no timer; nothing will be sent\n");
		qwz_log_publish();
		return;
	}
	qwz_mon_set_native_rx(awdlNativeRadioRx, this);
	qwz_mon_set_native_plan(awdlNativeRadioPlan, this);	/* AL (aligned visits) */
	if (auto *channel = OSDynamicCast(OSNumber, getProperty("QwzAWDLPreferredChannel"))) {
		const int configured = int(channel->unsigned32BitValue());
		const int error = qwz_mon_native_set_preferred_channel(configured);
		setProperty("QwzAWDLConfiguredChannelError", uint64_t(error), 32);
	}
	int manual = 0;
	qwz_mon_native_auto_enable(!PE_parse_boot_argn("-qwzawdlmanual", &manual, sizeof(manual)));
	awdlNativeTimer->setTimeoutMS(50);
	setProperty("QwzAWDLRadio", "started");
	setProperty("QwzAWDLRadioBuild", "w11-20261130");
	setProperty("QwzAWDLPeerTimingEnabled", awdlNativePeerTimingEnabled);
	qwz_log("airport: awdl0: native radio started (cell %d, rssi fallback %d)\n", qwz_mon_status(), awdlNativeRssiFallback);
	qwz_log_publish();
}

void AirportItlwm::awdlNativeRadioStop()
{
	awdlNativePeerTiming.clearPeers();
	qwz_mon_set_native_plan(nullptr, nullptr);	/* AL */
	qwz_mon_set_native_rx(nullptr, nullptr);
	if (fHalService != nullptr)
		static_cast<ItlQwz *>(fHalService)->setAwdlAddress(nullptr);
	if (awdlNativeTimer != nullptr) {
		awdlNativeTimer->cancelTimeout();
		getWorkLoop()->removeEventSource(awdlNativeTimer);
		OSSafeReleaseNULL(awdlNativeTimer);
	}
	if (awdlNativeScratch != nullptr) {
		IOFree(awdlNativeScratch, kScratchBytes);
		awdlNativeScratch = nullptr;
	}
	setProperty("QwzAWDLRadio", "stopped");
}

/* The capture path's second consumer (qwz_mon.h): the gate is held by every emitter, which the hand-offs require. */
void AirportItlwm::awdlNativeRadioRx(void *arg, const uint8_t *frame, size_t len, uint16_t flags, uint8_t chan, int8_t rssi)
{
	static_cast<AirportItlwm *>(arg)->awdlNativeRadioInput(frame, len, flags, chan, rssi);
}

void AirportItlwm::awdlNativeRadioInput(const uint8_t *frame, size_t len, uint16_t flags, uint8_t chan, int8_t rssi)
{
	auto &st = awdlNativeStats;

	if (frame == nullptr || len < 24 || !awdlInterfaceTest || fAWDLInterface == nullptr || !awdlManagementInputEnabled)
		return;
	if (_fWorkloop == nullptr || !_fWorkloop->inGate()) {
		++st.rxNotInGate;
		return;
	}
	const bool fcs = (flags & QWZ_MONCAP_F_FCS) != 0;
	const size_t body = fcs && len >= 28 ? len - 4 : len;
	const uint8_t type = (frame[0] >> 2) & 3;
	if (type == 0) {
		if (frame[0] != 0xd0)	/* only action frames go to the peer manager */
			return;
		++st.rxAction;
		size_t frameLength = fcs ? body : ItlAWDL::trimZeroPadding(frame, body);
		if (frameLength != body)
			++st.rxActionTrimmed;
		if (awdlNativePeerTimingEnabled && awdlNativePeerTiming.noteAction(frame, frameLength, chan, nowUS()))
			awdlNativeSequenceEvidence(frame + 10, chan);
		if (rssi == 0) {
			rssi = int8_t(awdlNativeRssiFallback);
			++st.rssiFallbacks;
		}
		if (frameLength + 4 > 2048) {
			++st.rxActionTooLong;
			return;
		}
		mbuf_t m = nullptr;
		if (mbuf_getpacket(MBUF_DONTWAIT, &m) || m == nullptr) {
			++st.rxNoMbuf;
			return;
		}
		if (mbuf_maxlen(m) < frameLength + 4) {
			mbuf_freem(m);
			++st.rxActionTooLong;
			return;
		}
		memcpy(mbuf_data(m), frame, frameLength);
		memset(static_cast<uint8_t *>(mbuf_data(m)) + frameLength, 0, 4);
		mbuf_setlen(m, frameLength + 4);
		mbuf_pkthdr_setlen(m, frameLength + 4);
		const IOReturn r = receiveAWDLActionFrame(m, frameLength, chan, rssi);
		mbuf_freem(m);
		if (r == kIOReturnSuccess)
			++st.rxActionHanded;
		else {
			++st.rxActionRefused;
			st.rxActionLastError = uint32_t(r);
		}
		return;
	}
	if (type == 2) {
		if (awdlNativePeerTimingEnabled)
			awdlNativePeerTiming.noteData(frame, len, fcs, chan, nowUS());
		++st.rxData;
		const uint8_t *buf = frame;
		size_t n = len;
		if (!fcs) {	/* the hand-off parses with the FCS included: give it four bytes */
			if (awdlNativeScratch == nullptr || len + 4 > kScratchBytes) {
				++st.rxDataTooLong;
				return;
			}
			memcpy(awdlNativeScratch, frame, len);
			memset(awdlNativeScratch + len, 0, 4);
			buf = awdlNativeScratch;
			n = len + 4;
		}
		observeAWDLDataFrame(buf, n);
		++st.rxDataHanded;
		st.rxDataBytes += body;
		awdlNativeLastDataUS = nowUS();
	}
}

/*
 * W6, evidence only (in the gate, as its caller): the channel sequence a device announces in its own sync frames, sixteen
 * entries of one extended availability window each, shown when the device is first heard on this cell and whenever the
 * sequence changes, at most once in two seconds per device. It says on which channels that device listens and for how
 * much of the time it is on ours, which is what decides how fast a transfer to or from it can be; an idle iPhone was on
 * 149 in 2 to 5 of the 16 entries on 2026-11-15. Nothing reads this back.
 */
void AirportItlwm::awdlNativeSequenceEvidence(const uint8_t *address, uint8_t chan)
{
	const auto *peer = awdlNativePeerTiming.find(address);
	if (peer == nullptr)
		return;
	auto &seen = awdlNativeSeqSeen[peer - awdlNativePeerTiming.peers];
	const auto &s = peer->schedule;
	const uint64_t now = nowUS();
	const bool same = seen.valid && !memcmp(seen.address, address, 6);
	if (same && seen.channel == chan && !memcmp(seen.channels, s.channels, sizeof(seen.channels)))
		return;
	if (same && now - seen.loggedUS < 2000000)
		return;
	const bool first = !same;
	memcpy(seen.address, address, 6);
	memcpy(seen.channels, s.channels, sizeof(seen.channels));
	seen.channel = chan;
	seen.valid = true;
	seen.loggedUS = now;
	const uint8_t *c = s.channels;
	qwz_log("airport: awdl0: device %02x:%02x:%02x:%02x:%02x:%02x %s on channel %u: its sequence %u %u %u %u %u %u %u %u %u %u %u %u %u %u %u %u "
	    "(on our channel in %u of 16 entries of %u ms)\n", address[0], address[1], address[2], address[3], address[4], address[5],
	    first ? "first heard" : "changed its sequence", chan, c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7], c[8], c[9], c[10], c[11], c[12],
	    c[13], c[14], c[15], s.presentEntries(), unsigned(s.eawUS / 1000));
}

/*
 * AL (aligned visits): the capture cell's timer asks, in the gate, when the receiver of the frames waiting on awdl0 is next
 * on the cell's channel (qwz_mon.h). The answer comes from the same peer schedules the per-destination holds use, for the
 * first few queued frames. Only when the holds are on and a schedule is known; otherwise 0, and the visit is the fixed one.
 */
int AirportItlwm::awdlNativeRadioPlan(void *arg, uint32_t *delayUS, uint32_t *runUS)
{
	return arg != nullptr ? static_cast<AirportItlwm *>(arg)->awdlNativePlanVisit(delayUS, runUS) : 0;
}

int AirportItlwm::awdlNativePlanVisit(uint32_t *delayUS, uint32_t *runUS)
{
	if (delayUS == nullptr || runUS == nullptr || awdlNativeTimer == nullptr || !awdlInterfaceTest || fAWDLInterface == nullptr ||
	    !awdlManagementInputEnabled || !awdlNativePeerTimingEnabled || !qwz_nativepeerpause || _fWorkloop == nullptr || !_fWorkloop->inGate())
		return 0;
	const int cell = qwz_mon_status();
	if (cell <= 0)
		return 0;
	auto *interface = static_cast<QwzAWDLInterface *>(fAWDLInterface);
	uint8_t destinations[ItlAWDL::kVisitPlanLook][6];
	unsigned count = 0;
	interface->retain();	/* as buildAWDLTransmit holds it across its queue access */
	/* RS (f2u): receivers whose unacknowledged frames wait for another try come first; their newer frames are still in the queue behind them */
	for (int index = qwz_mon_native_resend_first(0, destinations[count]); index >= 0 && count + 1 < ItlAWDL::kVisitPlanLook;
	    index = qwz_mon_native_resend_first(unsigned(index) + 1, destinations[count]))
		++count;
	const unsigned waiting = count;
	while (count < ItlAWDL::kVisitPlanLook && interface->copyQueuedDestination(count - waiting, destinations[count]))
		++count;
	interface->release();
	uint64_t delay = 0, run = 0;
	if (count == 0 || !ItlAWDL::planVisit(awdlNativePeerTiming, destinations, count, uint8_t(cell), nowUS(), &delay, &run))
		return 0;
	*delayUS = delay > 0xffffffffULL ? 0xffffffffU : uint32_t(delay);
	*runUS = run > 0xffffffffULL ? 0xffffffffU : uint32_t(run);
	return 1;
}

void AirportItlwm::awdlNativeTimerFired(OSObject *owner, IOTimerEventSource *)
{
	auto *self = OSDynamicCast(AirportItlwm, owner);
	if (self == nullptr || self->awdlNativeTimer == nullptr)
		return;
	auto &st = self->awdlNativeStats;
	++st.timerTicks;
	const bool ready = self->awdlInterfaceTest && self->fAWDLInterface != nullptr && self->awdlManagementInputEnabled;
	if (ready)
		qwz_mon_native_auto_tick();
	const int cell = ready ? qwz_mon_status() : 0;
	if (cell != self->awdlNativeTimingCell) {
		self->awdlNativePeerTiming.clearPeers();
		memset(self->awdlNativeSeqSeen, 0, sizeof(self->awdlNativeSeqSeen));	/* W6: a new cell shows every device again */
		self->awdlNativeTimingCell = cell;
	}
	const uint64_t now = nowUS();
	bool pending = false;
	if (cell > 0)
		st.cellTimerTicks++;
	if (cell > 0 && qwz_mon_native_tx_ready()) {
		const bool dataActive = self->awdlNativeLastDataUS != 0 && now - self->awdlNativeLastDataUS < kDataActiveUS;
		const uint64_t sinceSync = now - self->awdlNativeLastSyncUS;
		if (qwz_mon_tx_room() > 0 && (self->awdlNativeLastSyncUS == 0 || sinceSync >= (dataActive ? kSyncDataIntervalUS : ItlAWDL::kSyncIdleIntervalUS))) {
			mbuf_t m = nullptr;
			const IOReturn built = self->buildAWDLSyncProbe(&m, now);
			st.syncLastBuild = uint32_t(built);
			if (built == kIOReturnSuccess && m != nullptr) {
				const int err = qwz_mon_tx_raw(static_cast<const uint8_t *>(mbuf_data(m)), mbuf_len(m));
				st.syncLastTxError = uint32_t(err);
				if (err == 0) {
					++st.syncSent;
					self->awdlNativeLastSyncUS = now;
				} else {
					++st.syncTxErrors;
				}
			} else {
				++st.syncBuildFailures;
			}
			if (m != nullptr)
				mbuf_freem(m);
		}
		unsigned budget = kPumpBudget;
		// RS (f2u): frames the receiver didn't acknowledge go again first. For each receiver only its oldest waiting frame
		// may go, and only while that receiver is expected on the channel: the same hold that gates its new frames.
		{
			uint8_t destination[6];
			const bool timed = self->awdlNativePeerTimingEnabled && qwz_nativepeerpause;
			int index = qwz_mon_native_resend_first(0, destination);
			while (index >= 0 && budget > 0 && qwz_mon_native_tx_ready() && qwz_mon_tx_room() > 0) {
				if (timed && self->awdlNativePeerTiming.hold(destination, uint8_t(cell), nowUS())) {
					index = qwz_mon_native_resend_first(unsigned(index) + 1, destination);
					continue;
				}
				const int err = qwz_mon_native_resend_send(unsigned(index));
				if (err == 0) {
					--budget;
					++st.dataResent;
					self->awdlNativeLastDataUS = now;
					index = qwz_mon_native_resend_first(unsigned(index), destination);	// the list closed up
				} else if (err == ETIMEDOUT) {
					index = qwz_mon_native_resend_first(unsigned(index), destination);	// dropped, the list closed up
				} else if (err == EAGAIN) {
					index = qwz_mon_native_resend_first(unsigned(index) + 1, destination);	// not due yet; its receiver stays blocked
				} else {
					break;	// no slot or credit now, or the cell is going away
				}
			}
		}
		// A send spends a WMI credit. Recheck before dequeuing each packet;
		// the slot count alone can outlive the available transport credit.
		while (budget > 0 && qwz_mon_native_tx_ready() && qwz_mon_tx_room() > 0) {
			mbuf_t m = nullptr;
			if (self->buildAWDLTransmit(&m, nullptr, false, nowUS()) != kIOReturnSuccess || m == nullptr)
				break;
			const int err = qwz_mon_tx_raw(static_cast<const uint8_t *>(mbuf_data(m)), mbuf_len(m));
			st.dataLastTxError = uint32_t(err);
			if (err == 0)
				st.txSubmittedBytes += mbuf_len(m);
			mbuf_freem(m);
			--budget;
			if (err == 0) {
				++st.dataSent;
				self->awdlNativeLastDataUS = now;
			} else {
				++st.dataTxErrors;
				if (err == ENOSPC || err == EAGAIN)
					break;
			}
		}
	}
	// Return completed Skywalk packets even while waiting for a radio window.
	if (ready) {
		pending = self->serviceAWDLTransmit();
		st.queued = self->queuedAWDLTransmit();
	}
	if (now - self->awdlNativeLastPublishUS >= 1000000) {
		const uint64_t intervalUS = self->awdlNativeLastPublishUS ? now - self->awdlNativeLastPublishUS : 0;
		qwz_mon_native_tx_stats tx = {};
		qwz_mon_native_get_tx_stats(&tx);
		const uint64_t txRate = intervalUS && tx.acked_bytes >= self->awdlNativeLastAckedBytes ?
		    (tx.acked_bytes - self->awdlNativeLastAckedBytes) * 1000000 / intervalUS : 0;
		const uint64_t rxRate = intervalUS ?
		    (st.rxDataBytes - self->awdlNativeLastRxBytes) * 1000000 / intervalUS : 0;
		self->awdlNativeLastAckedBytes = tx.acked_bytes;
		self->awdlNativeLastRxBytes = st.rxDataBytes;
		self->awdlNativeLastPublishUS = now;
		OSDictionary *d = OSDictionary::withCapacity(24);
		if (d != nullptr) {
			auto put = [d](const char *k, uint64_t v) {
				if (OSNumber *n = OSNumber::withNumber(v, 64)) { d->setObject(k, n); n->release(); }
			};
			put("cell", uint64_t(cell)); put("ticks", st.timerTicks); put("cellTicks", st.cellTimerTicks);
			put("preferredCell", qwz_mon_native_preferred_channel());
			put("txReady", qwz_mon_native_tx_ready());
			put("rxAction", st.rxAction); put("rxActionHanded", st.rxActionHanded); put("rxActionRefused", st.rxActionRefused);
			put("rxActionLastError", st.rxActionLastError); put("rxActionTrimmed", st.rxActionTrimmed); put("rxActionTooLong", st.rxActionTooLong);
			put("rxData", st.rxData); put("rxDataHanded", st.rxDataHanded); put("rxDataTooLong", st.rxDataTooLong);
			put("rxNotInGate", st.rxNotInGate); put("rxNoMbuf", st.rxNoMbuf); put("rssiFallbacks", st.rssiFallbacks);
			put("syncSent", st.syncSent); put("syncBuildFailures", st.syncBuildFailures); put("syncLastBuild", st.syncLastBuild);
			put("syncTxErrors", st.syncTxErrors); put("syncLastTxError", st.syncLastTxError);
			put("dataSent", st.dataSent); put("dataTxErrors", st.dataTxErrors); put("dataLastTxError", st.dataLastTxError);
			put("queued", st.queued);
			put("txSubmittedBytes", st.txSubmittedBytes); put("rxDataBytes", st.rxDataBytes);
			put("txDataAckedBytes", tx.acked_bytes); put("txDataAcked", tx.acked); put("txDataFailed", tx.failed);
			put("txDataNoAck", tx.noack); put("txInflight", tx.inflight);
			put("txDataResent", tx.resent); put("txDataGaveUp", tx.gaveup); put("txResendWaiting", tx.waiting);	/* RS (f2u) */
			put("txAckedBytesPerSecond", txRate); put("rxBytesPerSecond", rxRate);
			put("timedPeers", self->awdlNativePeerTiming.known(now));
			put("peerHoldChecks", self->awdlNativePeerTiming.holdChecks);
			put("peerForcedReleases", self->awdlNativePeerTiming.forcedReleases);
			put("peerTimingResets", self->awdlNativePeerTiming.resets);
			put("peerBypasses", self->awdlNativePeerTiming.bypasses);
			put("peerTimingEnabled", self->awdlNativePeerTimingEnabled && qwz_nativepeerpause);
			put("nativeFormat", qwz_nativefmt);
			{	/* W9: the repair of a same-channel cell after a station scan (qwz/qwz_scanfix.h) */
				qwz_scanfix_state fix;
				qwz_mon_scanfix_get(&fix);
				put("scanRepairSwitch", uint64_t(qwz_nativescanfix < 0 ? 0 : qwz_nativescanfix));
				put("scanRepairsAsked", fix.asked); put("scanRepairsRun1", fix.run[1]); put("scanRepairsRun2", fix.run[2]);
				put("scanRepairsRun3", fix.run[3]); put("scanRepairsRun4", fix.run[4]); put("scanRepairsFailed", fix.failed);
				put("scanRepairsEscalated", fix.escalated); put("scanRepairsDeferred", fix.deferred);
				put("scanRepairLastLevel", uint64_t(fix.last_level)); put("scanRepairLastError", uint32_t(fix.last_error));
			}
			self->setProperty("QwzAWDLRadioStats", d);
			self->setProperty("QwzAWDLPeerTimingEnabled", self->awdlNativePeerTimingEnabled && qwz_nativepeerpause);
			self->setProperty("QwzAWDLRadioAuto", qwz_mon_native_auto_state());
			d->release();
		}
		qwz_mon_radio_info radio = {};
		qwz_mon_radio_get_info(&radio);
		if (OSDictionary *control = OSDictionary::withCapacity(16)) {
			auto put = [control](const char *k, uint64_t v) {
				if (OSNumber *n = OSNumber::withNumber(v, 64)) { control->setObject(k, n); n->release(); }
			};
			put("epoch", radio.epoch); put("servicesReady", radio.services_ready);
			put("services", radio.services); put("requested", radio.requested);
			put("lease", radio.rx.lease); put("dirty", radio.rx.dirty);
			put("enableSubmissions", radio.rx.enable_submissions);
			put("disableSubmissions", radio.rx.disable_submissions);
			put("transportErrors", radio.rx.errors); put("consecutiveFailures", radio.rx.failures);
			put("lastError", uint32_t(radio.rx.last_error));
			put("invalidations", radio.rx.invalidations);
			if (OSString *s = OSString::withCString(qwz_radio_rx_status_name(radio.rx.status))) {
				control->setObject("status", s); s->release();
			}
			self->setProperty("QwzAWDLRadioControl", control);
			control->release();
		}
	}
	const bool dataActive = self->awdlNativeLastDataUS != 0 && now - self->awdlNativeLastDataUS < kDataActiveUS;
	const int dataHeld = self->awdlNativeLastDataUS != 0 && now - self->awdlNativeLastDataUS < kDataActivePublishHoldUS;
	if (dataHeld != self->awdlNativeDataActivePublished) {	/* W4: published on change only */
		self->awdlNativeDataActivePublished = dataHeld;
		self->setProperty("QwzAWDLDataActive", dataHeld != 0);
		self->setProperty("QwzAWDLDataActiveChanged", now / 1000, 64);
	}
	self->awdlNativeTimer->setTimeoutMS(cell <= 0 ? (pending ? 20 : 200) : (dataActive || pending) ? 1 : 20);
}
#else
unsigned itlAWDLFixedChannel() { return 149; }
unsigned itlAWDLChannelClass() { return 0; }
#endif /* ITL_AWDL_NATIVE */
