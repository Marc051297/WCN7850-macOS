#!/usr/bin/env python3
"""W6 evidence code, each piece compiled from the production source with mocks and run under the sanitizers.

  1. Ranging requests (what macOS asks for to unlock with an Apple Watch) are not implemented: every one answers
     unsupported. They are logged, and with debug.qwz.rangedump the first bytes of a request are shown: never for
     AUTHENTICATE (a key), never past the page the request starts in, never with the switch at 0.
  2. An AirDrop device's channel sequence is shown when it is first heard and when it changes, not more often.
  3. The firmware's hardware-mode transition event is read with pdev_id first, and its raw words are shown.
  4. A log line that does not fit keeps its newline (it used to run into the next line of the ring).
  5. The AWDL peer-traffic registration is acknowledged as before and now says which service asked.
"""
from pathlib import Path
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
read = lambda p: (root / p).read_text()


def body(source, head):
    """The text of a function from its heading line to its closing brace."""
    start = source.index(head)
    end = source.index('{', start) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def run(name, code, extra=()):
    with tempfile.TemporaryDirectory(prefix='qwz-w6-' + name + '-') as directory:
        path = Path(directory) / 'test.cpp'
        output = Path(directory) / 'test'
        path.write_text(code)
        subprocess.run(['xcrun', 'clang++', '-std=c++14', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined',
                        *extra, str(path), '-o', str(output)], check=True)
        subprocess.run([str(output)], check=True)


LOG = r'''
#include <cassert>
#include <cerrno>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
static std::vector<std::string> lines;
static int qwz_log(const char *fmt, ...) {
    char b[2048]; va_list ap; va_start(ap, fmt); vsnprintf(b, sizeof(b), fmt, ap); va_end(ap);
    lines.push_back(b); return 0;
}
__attribute__((unused)) static size_t count(const char *needle) { size_t n = 0; for (auto &l : lines) n += l.find(needle) != std::string::npos; return n; }
'''

# ---------------------------------------------------------------- 1. ranging requests
skywalk_cpp, skywalk_hpp = read('airport/AirportItlwmSkywalkInterface.cpp'), read('airport/AirportItlwmSkywalkInterface.hpp')
ranging = body(skywalk_cpp, 'IOReturn AirportItlwmSkywalkInterface::noteRangingUnsupported(')
assert ranging.count('0xffffff8000000000ULL') == 1 and ranging.count('return kIOReturnUnsupported;') == 1
assert 'kIOReturnSuccess' not in ranging
# every ranging entry point goes through it, and only AUTHENTICATE is marked as carrying a secret
calls = re.findall(r'(get|set)(RANGING_[A-Z]+)\((\w+) \*p\) AIRPORT_SKYWALK_OVERRIDE \{ return noteRangingUnsupported\("(\w+)", p, (true|false)\); \}', skywalk_hpp)
assert sorted(c[0] + c[1] for c in calls) == ['getRANGING_CAPS', 'getRANGING_ENABLE', 'getRANGING_START', 'setRANGING_AUTHENTICATE',
                                             'setRANGING_ENABLE', 'setRANGING_START'], calls
assert all(c[0] + c[1] == c[3] for c in calls)
assert [c[3] for c in calls if c[4] == 'true'] == ['setRANGING_AUTHENTICATE']
assert skywalk_hpp.count('noteRangingUnsupported(') == 7      # the six callers and the declaration: none answers anything else
sysctl, life = read('qwz/qwz_sysctl.cpp'), read('qwz/qwz_life.h')
assert re.search(r'^int qwz_rangedump = 0;', sysctl, re.M) and 'qwz_rangedump' in life
assert 'sysctl_register_oid(&sysctl__debug_qwz_rangedump);' in sysctl and 'sysctl_unregister_oid(&sysctl__debug_qwz_rangedump);' in sysctl
run('ranging', LOG + r'''
#include <sys/mman.h>
#include <unistd.h>
using IOReturn = int;
constexpr IOReturn kIOReturnUnsupported = 0x2c7;
static int qwz_rangedump;
struct AirportItlwmSkywalkInterface {
    std::string last; uint32_t requests = 0;
    void setProperty(const char *, const char *v) { last = v; }
    void setProperty(const char *, uint32_t v, int) { requests = v; }
    IOReturn noteRangingUnsupported(const char *operation, const void *request, bool secret);
};
''' + ranging.replace('0xffffff8000000000ULL', '0ULL') + r'''
int main() {
    AirportItlwmSkywalkInterface w;
    const size_t page = 0x1000;
    assert(size_t(sysconf(_SC_PAGESIZE)) % page == 0);
    // Two regions; the second one unreadable, so a read past the first is a crash here.
    auto *map = static_cast<uint8_t *>(mmap(nullptr, 2 * 16384, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0));
    assert(map != MAP_FAILED && mprotect(map + 16384, 16384, PROT_NONE) == 0);
    for (size_t i = 0; i < 16384; i++) map[i] = uint8_t(i);
    uint8_t *request = map + 0x100;
    // Switch at 0: the line, no bytes.
    assert(w.noteRangingUnsupported("setRANGING_ENABLE", request, false) == kIOReturnUnsupported);
    assert(lines.size() == 1 && count("setRANGING_ENABLE unsupported (request 1)") == 1 && w.last == "setRANGING_ENABLE" && w.requests == 1);
    qwz_rangedump = 1;
    // Switch at 1: 32 bytes of an ordinary request.
    assert(w.noteRangingUnsupported("setRANGING_START", request, false) == kIOReturnUnsupported);
    assert(lines.size() == 3 && lines[2].find("setRANGING_START request 2, first 32 bytes: 00 01 02 03") != std::string::npos);
    assert(lines[2].find(" 1f\n") != std::string::npos && lines[2].find(" 20") == std::string::npos);
    // AUTHENTICATE carries a key: never shown.
    assert(w.noteRangingUnsupported("setRANGING_AUTHENTICATE", request, true) == kIOReturnUnsupported);
    assert(lines.size() == 4 && count("first") == 1);
    // No request pointer: the line only.
    assert(w.noteRangingUnsupported("getRANGING_CAPS", nullptr, false) == kIOReturnUnsupported && lines.size() == 5);
    // Five bytes before the end of a page (here also the end of readable memory): five bytes, and it says so.
    assert(w.noteRangingUnsupported("getRANGING_ENABLE", map + 16384 - 5, false) == kIOReturnUnsupported);
    assert(lines.size() == 7 && lines[6].find("first 5 bytes (page end): fb fc fd fe ff\n") != std::string::npos);
    // The first sixteen requests are logged, then powers of two; every one answers unsupported.
    lines.clear();
    for (int i = 6; i <= 70; i++) assert(w.noteRangingUnsupported("setRANGING_ENABLE", request, false) == kIOReturnUnsupported);
    assert(count("unsupported (request") == 11 + 2 && count("(request 16)") == 1 && count("(request 17)") == 0);
    assert(count("(request 32)") == 1 && count("(request 64)") == 1 && w.requests == 64);
    // A pointer below the kernel's range is never read: with the production threshold this one is refused.
    puts("ok: ranging requests are logged, answered unsupported, and shown only when asked, without the key and inside the page");
}
''')
low = ranging[ranging.index('if (qwz_rangedump != 0'):]
assert low.startswith('if (qwz_rangedump != 0 && !secret && request != nullptr && (uintptr_t)request >= 0xffffff8000000000ULL) {')

# ---------------------------------------------------------------- 2. a device's channel sequence
radio = read('airport/awdlnative/QwzAWDLRadio.cpp')
evidence = body(radio, 'void AirportItlwm::awdlNativeSequenceEvidence(')
assert 'if (awdlNativePeerTimingEnabled && awdlNativePeerTiming.noteAction(frame, frameLength, chan, nowUS()))\n\t\t\tawdlNativeSequenceEvidence(frame + 10, chan);' in radio
assert radio.count('memset(awdlNativeSeqSeen, 0, sizeof(awdlNativeSeqSeen));') == 1          # a new radio start
assert radio.count('memset(self->awdlNativeSeqSeen, 0, sizeof(self->awdlNativeSeqSeen));') == 1  # a new cell: with the peer table
members = re.search(r'struct \{[^}]*uint8_t address\[6\], channels\[16\], channel;[^}]*\} awdlNativeSeqSeen\[ItlAWDL::NativePeerTiming::kPeers\];',
                    read('airport/AirportItlwmV2.hpp'))
assert members
run('sequence', LOG + r'''
#include <AWDLNativePeerTiming.hpp>
static uint64_t fakeNow;
static uint64_t nowUS() { return fakeNow; }
struct AirportItlwm {
    ItlAWDL::NativePeerTiming awdlNativePeerTiming{};
    ''' + members.group(0) + r'''
    void awdlNativeSequenceEvidence(const uint8_t *address, uint8_t chan);
    AirportItlwm() { memset(awdlNativeSeqSeen, 0, sizeof(awdlNativeSeqSeen)); }
};
''' + evidence + r'''
static void set(AirportItlwm &d, const uint8_t *a, uint8_t ours, std::initializer_list<uint8_t> seq) {
    auto *p = d.awdlNativePeerTiming.admit(a); assert(p);
    unsigned k = 0; for (auto c : seq) p->schedule.channels[k++] = c;
    p->schedule.ourChannel = ours; p->schedule.eawUS = 65536;
}
int main() {
    AirportItlwm d;
    const uint8_t a[] = {2, 0, 0, 0xaa, 0xbb, 0xcc}, b[] = {2, 0, 0, 0x11, 0x22, 0x33}, unknown[] = {2, 9, 9, 9, 9, 9};
    fakeNow = 10000000;
    d.awdlNativeSequenceEvidence(unknown, 149); assert(lines.empty());           // not in the table: nothing
    set(d, a, 149, {44, 44, 44, 44, 44, 44, 149, 149, 149, 44, 44, 44, 44, 44, 44, 44});
    d.awdlNativeSequenceEvidence(a, 149);
    assert(lines.size() == 1 && lines[0].find("device 02:00:00:aa:bb:cc first heard on channel 149: its sequence 44 44 44 44 44 44 149 149 149 44 44 44 44 44 44 44 (on our channel in 3 of 16 entries of 65 ms)") != std::string::npos);
    for (int i = 0; i < 500; i++) { fakeNow += 20000; d.awdlNativeSequenceEvidence(a, 149); }
    assert(lines.size() == 1);                                                    // the same sequence: said once
    set(d, a, 149, {149, 149, 149, 149, 149, 149, 149, 44, 44, 149, 149, 149, 149, 149, 149, 149});
    fakeNow += 500000; d.awdlNativeSequenceEvidence(a, 149);
    assert(lines.size() == 2 && lines[1].find("changed its sequence on channel 149") != std::string::npos && lines[1].find("in 14 of 16") != std::string::npos);
    set(d, a, 149, {149, 44, 149, 44, 149, 44, 149, 44, 149, 44, 149, 44, 149, 44, 149, 44});
    fakeNow += 1000000; d.awdlNativeSequenceEvidence(a, 149);
    assert(lines.size() == 2);                                                    // changed again within two seconds: held back
    fakeNow += 1100000; d.awdlNativeSequenceEvidence(a, 149);
    assert(lines.size() == 3 && lines[2].find("in 8 of 16") != std::string::npos);  // and shown once the two seconds have passed
    set(d, b, 44, {44, 44, 44, 44, 44, 44, 44, 44, 44, 44, 44, 44, 44, 44, 44, 44});
    d.awdlNativeSequenceEvidence(b, 44);
    assert(lines.size() == 4 && lines[3].find("device 02:00:00:11:22:33 first heard on channel 44") != std::string::npos && lines[3].find("in 16 of 16") != std::string::npos);
    d.awdlNativeSequenceEvidence(a, 149); assert(lines.size() == 4);              // the other device's line did not disturb this one's
    for (auto &l : lines) assert(l.size() < 600 && l.back() == '\n');
    puts("ok: a device's channel sequence is shown when first heard and when it changes, at most once in two seconds");
}
''', ['-I' + str(root / 'include'), '-I' + str(root / 'airport' / 'awdlnative')])

# ---------------------------------------------------------------- 3. hardware-mode transition event
qwz = read('qwz/qwz.c')
run('hwmode', LOG + r'''
#define nitems(a) (sizeof(a)/sizeof((a)[0]))
struct wmi_tlv { uint32_t header; };
#define WMI_TLV_LEN 0x0000ffffu
#define WMI_TLV_TAG 0xffff0000u
#define FIELD_GET(mask, v) (((v) & (mask)) / ((mask) & (~(mask) + 1)))
enum { WMI_TAG_ARRAY_STRUCT = 18, WMI_TAG_PDEV_HW_MODE_TRANSITION_EVENT = 200, WMI_TAG_PDEV_SET_HW_MODE_RESPONSE_VDEV_MAC_ENTRY = 201 };
struct mbuf { std::vector<uint8_t> b; };
#define mtod(m, t) ((t)(m)->b.data())
#define M_LEN(m) int((m)->b.size())
struct qwz_softc {
    uint32_t hwm_trans_seen = 0, hwm_trans_old = 0, hwm_trans_new = 0, hwm_trans_declared = 0;
    uint8_t hwm_trans_n = 0;
    struct { uint32_t vdev_id, mac_id; } hwm_trans[8];
};
''' + body(qwz, 'static const char *\nqwz_hwm_idname(') + '\n' + body(qwz, 'static void\nqwz_hwmode_transition_note(') + r'''
static void put(mbuf &m, uint32_t tag, std::initializer_list<uint32_t> words) {
    const uint32_t hdr = tag << 16 | uint32_t(words.size() * 4);
    const uint8_t *p = reinterpret_cast<const uint8_t *>(&hdr); m.b.insert(m.b.end(), p, p + 4);
    for (uint32_t w : words) { p = reinterpret_cast<const uint8_t *>(&w); m.b.insert(m.b.end(), p, p + 4); }
}
int main() {
    qwz_softc sc;
    {   // What the firmware sent at the station's start and at the AirDrop cell's start on 2026-11-14 and 11-29.
        mbuf m; put(m, WMI_TAG_PDEV_HW_MODE_TRANSITION_EVENT, {0, 10, 0, 0});
        qwz_hwmode_transition_note(&sc, &m);
        assert(sc.hwm_trans_old == 10 && sc.hwm_trans_new == 0 && sc.hwm_trans_declared == 0 && sc.hwm_trans_n == 0);
        assert(lines.back().find("transition 1: mode 10 (?) -> mode 0 (SINGLE), 0 vdev-mac entries declared, 0 read (words 0 10 0 0, 4 of them in the event)") != std::string::npos);
        mbuf n; put(n, WMI_TAG_PDEV_HW_MODE_TRANSITION_EVENT, {0, 0, 5, 0});
        qwz_hwmode_transition_note(&sc, &n);
        assert(sc.hwm_trans_old == 0 && sc.hwm_trans_new == 5 && lines.back().find("mode 0 (SINGLE) -> mode 5 (DBS_OR_SBS)") != std::string::npos);
    }
    {   // With entries: an array TLV is walked into, each entry is one vdev and its MAC.
        mbuf m; put(m, WMI_TAG_PDEV_HW_MODE_TRANSITION_EVENT, {0, 0, 5, 2});
        const uint32_t arr = uint32_t(WMI_TAG_ARRAY_STRUCT) << 16 | 24;
        const uint8_t *p = reinterpret_cast<const uint8_t *>(&arr); m.b.insert(m.b.end(), p, p + 4);
        put(m, WMI_TAG_PDEV_SET_HW_MODE_RESPONSE_VDEV_MAC_ENTRY, {0, 1});
        put(m, WMI_TAG_PDEV_SET_HW_MODE_RESPONSE_VDEV_MAC_ENTRY, {1, 2});
        lines.clear();
        qwz_hwmode_transition_note(&sc, &m);
        assert(sc.hwm_trans_declared == 2 && sc.hwm_trans_n == 2 && sc.hwm_trans[0].vdev_id == 0 && sc.hwm_trans[0].mac_id == 1 &&
            sc.hwm_trans[1].vdev_id == 1 && sc.hwm_trans[1].mac_id == 2);
        assert(lines.size() == 3 && lines[0].find("2 vdev-mac entries declared, 2 read") != std::string::npos);
        assert(lines[1].find("transition entry 0: vdev 0 -> mac 1") != std::string::npos && lines[2].find("transition entry 1: vdev 1 -> mac 2") != std::string::npos);
    }
    {   // A three-word body (the layout assumed up to w5) is still read as old, new, count.
        mbuf m; put(m, WMI_TAG_PDEV_HW_MODE_TRANSITION_EVENT, {1, 5, 3});
        qwz_hwmode_transition_note(&sc, &m);
        assert(sc.hwm_trans_old == 1 && sc.hwm_trans_new == 5 && sc.hwm_trans_declared == 3);
        assert(lines.back().find("(words 1 5 3 0, 3 of them in the event)") != std::string::npos);
    }
    {   // Truncated or foreign events change nothing and say so; a length that runs past the buffer stops the walk.
        mbuf m; m.b = {1, 2, 3};
        lines.clear(); qwz_hwmode_transition_note(&sc, &m);
        assert(lines.size() == 1 && lines[0].find("without its fixed TLV") != std::string::npos);
        mbuf n; put(n, WMI_TAG_PDEV_HW_MODE_TRANSITION_EVENT, {0, 0, 5, 0}); n.b[0] = 0xff; n.b[1] = 0x7f;  // claims 32767 bytes
        lines.clear(); qwz_hwmode_transition_note(&sc, &n);
        assert(lines.size() == 1 && lines[0].find("without its fixed TLV") != std::string::npos);
        qwz_hwmode_transition_note(&sc, nullptr);
    }
    puts("ok: the hardware-mode transition event is read with pdev_id first and its raw words are shown");
}
''')

# ---------------------------------------------------------------- 4. a long log line keeps its newline
log = read('qwz/qwz_log.cpp')
vlog = body(log, 'int\nqwz_vlog(')
assert 'char line[640];' in vlog and log.count('char line[384];') == 0
run('logline', r'''
#include <cassert>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#define QWZ_LOG_SIZE 65536
static char qwz_log_ring[QWZ_LOG_SIZE];
static uint64_t qwz_log_head;
static uint64_t mach_absolute_time() { return 2945385000000ULL; }
static void absolutetime_to_nanoseconds(uint64_t t, uint64_t *ns) { *ns = t; }
static int current_thread() { return 0; }
static uint64_t thread_tid(int) { return 0x6790; }
static int qwz_log_console() { return 0; }
static void IOLog(const char *, ...) {}
static std::string file;
static void qwz_log_file_write(const char *p, int n) { file.assign(p, size_t(n)); }
''' + vlog + r'''
static int call(const char *fmt, ...) { va_list ap; va_start(ap, fmt); int r = qwz_vlog(fmt, ap); va_end(ap); return r; }
int main() {
    assert(call("qwz: short %d\n", 7) == int(strlen("[ 2945.385 6790] qwz: short 7\n")));
    assert(file == "[ 2945.385 6790] qwz: short 7\n");
    std::string longText(1000, 'x');
    uint64_t before = qwz_log_head;
    int n = call("%s\n", longText.c_str());
    assert(n == 639 && qwz_log_head - before == 639);                 // cut to the buffer...
    assert(file.size() == 639 && file.back() == '\n');               // ...and still one line
    assert(qwz_log_ring[(qwz_log_head - 1) % QWZ_LOG_SIZE] == '\n');
    assert(file.compare(0, 17, "[ 2945.385 6790] ") == 0 && file[637] == 'x');
    // The longest line that fits is untouched.
    const std::string fits(639 - 17 - 1, 'y');
    n = call("%s\n", fits.c_str());
    assert(n == 639 && file.back() == '\n' && file[637] == 'y');
    // One character more is the first that is cut.
    const std::string over(639 - 17, 'z');
    n = call("%s\n", over.c_str());
    assert(n == 639 && file.back() == '\n' && file[637] == 'z' && file[638] == '\n');
    puts("ok: a log line longer than the buffer is cut and keeps its newline");
}
''')

# ---------------------------------------------------------------- 5. AWDL peer traffic registration
interface = read('airport/awdlnative/QwzAWDLInterface.cpp')
registration = body(interface, 'IOReturn QwzAWDLInterface::setAWDL_PEER_TRAFFIC_REGISTRATION(')
struct = re.search(r'struct apple80211_awdl_peer_traffic_registration\n\{.*?\} __attribute__\(\(packed\)\);', read('include/Airport/apple80211_ioctl.h'), re.S)
assert struct and 'addr' in struct.group(0)
assert 'data->addr' not in registration and '->addr' not in registration      # the embedded pointer is still not read
run('registration', LOG + r'''
#include <cstddef>
#include <sys/mman.h>
using IOReturn = int;
constexpr IOReturn kIOReturnSuccess = 0, kIOReturnBadArgument = 0x2c2, kIOReturnUnsupported = 0x2c7;
''' + struct.group(0) + r'''
struct QwzAWDLInterface {
    struct { bool accept = false; } nativeState;
    IOReturn unsupported(const char *) { return kIOReturnUnsupported; }
    IOReturn setAWDL_PEER_TRAFFIC_REGISTRATION(apple80211_awdl_peer_traffic_registration *data);
};
''' + registration + r'''
int main() {
    // The layout the older evidence path reads by offset (name length at 12, name at 16, the flag at 168; 172 bytes).
    assert(sizeof(apple80211_awdl_peer_traffic_registration) == 172 && offsetof(apple80211_awdl_peer_traffic_registration, name_len) == 12 &&
        offsetof(apple80211_awdl_peer_traffic_registration, name) == 16 && offsetof(apple80211_awdl_peer_traffic_registration, active) == 168);
    QwzAWDLInterface w;
    apple80211_awdl_peer_traffic_registration r;
    memset(&r, 0, sizeof(r));
    assert(w.setAWDL_PEER_TRAFFIC_REGISTRATION(&r) == kIOReturnUnsupported && lines.empty());   // not accepting yet: as before
    w.nativeState.accept = true;
    assert(w.setAWDL_PEER_TRAFFIC_REGISTRATION(nullptr) == kIOReturnBadArgument && lines.empty());
    memcpy(r.name, "wifid-assisted-discovery", 24); r.name_len = 24; r.active = 1;
    r.addr = reinterpret_cast<void *>(uintptr_t(1));                                             // a pointer that must never be followed
    assert(w.setAWDL_PEER_TRAFFIC_REGISTRATION(&r) == kIOReturnSuccess);
    assert(lines.size() == 1 && lines[0].find("peer traffic registration #1: service \"wifid-assisted-discovery\" (24 bytes), active 1\n") != std::string::npos);
    // An unterminated name full of bytes that are not text, with a length beyond the field: forty characters, all printable.
    memset(r.name, 0x80, sizeof(r.name)); r.name[0] = 'a'; r.name[1] = '\n'; r.name[2] = 0x7f; r.name_len = 0xffffffffu; r.active = 0;
    assert(w.setAWDL_PEER_TRAFFIC_REGISTRATION(&r) == kIOReturnSuccess);
    assert(lines.size() == 2 && lines[1].find("service \"a" + std::string(39, '.') + "\" (4294967295 bytes), active 0\n") != std::string::npos);
    // A request that ends with its page (the next one unreadable here, so a read past it is a crash): what lies inside
    // the page is shown, the rest is not touched, and the request is acknowledged all the same.
    auto *map = static_cast<uint8_t *>(mmap(nullptr, 2 * 16384, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0));
    assert(map != MAP_FAILED && mprotect(map + 16384, 16384, PROT_NONE) == 0);
    memset(r.name, 0, sizeof(r.name)); memcpy(r.name, "autounlock-service", 18); r.name_len = 18; r.active = 1;
    auto *nearEnd = map + 16384 - 60;                    // name length and name inside the page, the flag beyond it
    memcpy(nearEnd, &r, 60);
    assert(w.setAWDL_PEER_TRAFFIC_REGISTRATION(reinterpret_cast<apple80211_awdl_peer_traffic_registration *>(nearEnd)) == kIOReturnSuccess);
    assert(lines.size() == 3 && lines[2].find("service \"autounlock-service\" (18 bytes), active 0 (cut at the page end, the flag was not read)\n") != std::string::npos);
    nearEnd = map + 16384 - 20;                          // only four characters of the name inside the page
    memcpy(nearEnd, &r, 20);
    assert(w.setAWDL_PEER_TRAFFIC_REGISTRATION(reinterpret_cast<apple80211_awdl_peer_traffic_registration *>(nearEnd)) == kIOReturnSuccess);
    assert(lines.size() == 4 && lines[3].find("service \"auto\" (18 bytes), active 0 (cut at the page end") != std::string::npos);
    nearEnd = map + 16384 - 8;                           // not even the name length
    memcpy(nearEnd, &r, 8);
    assert(w.setAWDL_PEER_TRAFFIC_REGISTRATION(reinterpret_cast<apple80211_awdl_peer_traffic_registration *>(nearEnd)) == kIOReturnSuccess);
    assert(lines.size() == 5 && lines[4].find("service \"\" (0 bytes), active 0 (cut at the page end") != std::string::npos);
    // The first sixteen are shown, then every sixteenth; every one is acknowledged.
    for (int i = 6; i <= 64; i++) assert(w.setAWDL_PEER_TRAFFIC_REGISTRATION(&r) == kIOReturnSuccess);
    assert(lines.size() == 16 + 3 && count("#16:") == 1 && count("#17:") == 0 && count("#32:") == 1 && count("#48:") == 1 && count("#64:") == 1);
    puts("ok: the AWDL peer traffic registration is acknowledged as before and says which service asked");
}
''')

# ---------------------------------------------------------------- the build marker
assert re.search(r'setProperty\("QwzAWDLRadioBuild", "w(?:(?:[6789]|10)-20261129|11-20261130)"\);', radio)
print('ok: w6 evidence code')
