#!/usr/bin/env python3
"""SAE enforcement (w11) and the EAPOL-Key length check. The production receive functions, compiled with mocks.

ForbiddenItlwm 0.7.0-beta.1 tightened its WPA3 receive path; read against ours (2026-11-30) it showed that a station
joining with SAE accepted, in this tree:

- an open authentication response, which moved the join to ASSOC without the SAE exchange;
- EAPOL-Key frames before SAE was accepted;
- a 4-way message 1 that took the pairwise master key from ic_psk, which a WPA3 join leaves all zero.

Together those let an access point that does not know the password complete a WPA3 join (by reading the code; not
reproduced on the air). Separately, the EAPOL-Key length check wrapped for a body shorter than the key header and
let any key data length through, so a spoofed handshake frame made the key data parsers read far past the frame.

This test compiles ieee80211_recv_auth, ieee80211_eapol_key_input, ieee80211_eapol_key_lengths,
ieee80211_recv_4way_msg1 and ieee80211_node_sae_assoc as they are, under AddressSanitizer and UBSan, with every frame in
a heap buffer of exactly its own size, and checks that WPA2, transition networks joined as WPA2, SHA-256 PSK and a
completed SAE join behave as before.
"""
from pathlib import Path
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
net = root / 'itl80211/openbsd/net80211'
inp = (net / 'ieee80211_input.c').read_text()
pae = (net / 'ieee80211_pae_input.c').read_text()
node = (net / 'ieee80211_node.c').read_text()
output = (net / 'ieee80211_output.c').read_text()
hdr = (net / 'ieee80211.h').read_text()
node_h = (net / 'ieee80211_node.h').read_text()
crypto_h = (net / 'ieee80211_crypto.h').read_text()


def function(source, kind, name):
    m = re.search(r'^' + re.escape(kind) + r'\n' + re.escape(name) + r'\(', source, re.M)
    assert m, name
    end = source.index('{', m.end()) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[m.start():end]


def between(source, start, end):
    a = source.index(start)
    return source[a:source.index(end, a) + len(end)]


recv_auth = function(inp, 'void', 'ieee80211_recv_auth')
lengths = function(pae, 'static const char *', 'ieee80211_eapol_key_lengths')
key_input = function(pae, 'void', 'ieee80211_eapol_key_input')
msg1 = function(pae, 'void', 'ieee80211_recv_4way_msg1')
sae_assoc = function(node, 'int', 'ieee80211_node_sae_assoc')
eapol_struct = between(hdr, 'struct ieee80211_eapol_key {', '} __packed;')
sae_states = between(node_h, '#define SAE_STATE_NOTHING', 'SAE_EVENT_PEER_COMMIT_RECEIVED | SAE_EVENT_PEER_CONFIRM_RECEIVED)')
akm_enum = between(crypto_h, 'enum ieee80211_akm {', '};')
akm_helpers = between(crypto_h, 'static __inline int\nieee80211_is_8021x_akm', 'akm == IEEE80211_AKM_SHA256_PSK || akm == IEEE80211_AKM_SAE;\n}')

# ---- as text: what the rules hang on
assert 'return ieee80211_node_allow_wpa3(ic, ni) ||\n        ni->ni_rsnakms == IEEE80211_AKM_SAE;' in sae_assoc
assert 'int ieee80211_node_sae_assoc(struct ieee80211com *,' in node_h
# the frame builder still decides SAE by the selection alone (the guard must cover everything it can send)
assert 'if (ieee80211_node_allow_wpa3(ic, ni) && status == IEEE80211_STATUS_SUCCESS) {' in function(output, 'mbuf_t', 'ieee80211_get_auth')
# the guard comes after the SAE branch and before the open authentication handling
assert recv_auth.index('ieee80211_auth_sae(ic, wh, frm') < recv_auth.index('ieee80211_node_sae_assoc(ic, ic->ic_bss)') < recv_auth.index('ieee80211_auth_open(ic, wh, ni, rxi, seq, status);')
# the length check runs before the descriptor checks and before the pull-up of the key data
assert key_input.index('drop = ieee80211_eapol_key_lengths(') < key_input.index('desc = info & EAPOL_KEY_VERSION_MASK;') < key_input.index('mbuf_pullup(&m, totlen)')
assert 'paylen > totlen - sizeof(*key)' not in pae

code = r'''
#include <cassert>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
typedef uint8_t u_int8_t; typedef uint16_t u_int16_t; typedef uint32_t u_int32_t; typedef uint64_t u_int64_t;
#define __packed __attribute__((packed))
#define __inline inline
#define MCLBYTES 2048
#define DPRINTF(x) do {} while (0)
static void XYLog(const char *, ...) {}
static std::string last_log; static int log_lines;
static void qwz_log(const char *fmt, ...) { char b[512]; va_list a; va_start(a, fmt); vsnprintf(b, sizeof b, fmt, a); va_end(a); last_log = b; ++log_lines; }
static int qwz_log_ratelimit(unsigned int *, unsigned int, unsigned int) { return 1; }
#define EAPOL_KEY_NONCE_LEN 32
#define EAPOL_KEY_IV_LEN 16
#define EAPOL_KEY_MIC_LEN 16
''' + eapol_struct + '\n' + akm_enum + '\n' + akm_helpers + '\n' + sae_states + r'''
#define IEEE80211_PMK_LEN 32
#define IEEE80211_ADDR_LEN 6
#define IEEE80211_PROTO_RSN 1
#define IEEE80211_PROTO_WPA 2
#define IEEE80211_CIPHER_CCMP 0x08
#define IEEE80211_CIPHER_TKIP 0x04
#define IEEE80211_ELEMID_VENDOR 221
#define IEEE80211_OUI ((const u_int8_t[]){ 0x00, 0x0f, 0xac })
#define IEEE80211_KDE_PMKID 4
#define IEEE80211_NODE_PMK 0x0100
#define IEEE80211_NODE_RSN_NEW_PTK 0x2000
#define IFF_DEBUG 0x4
#define IEEE80211_AUTH_ALG_OPEN 0x0000
#define IEEE80211_AUTH_ALG_SHARED 0x0001
#define IEEE80211_AUTH_ALG_SAE 0x0003
#define IEEE80211_REASON_UNSPECIFIED 1
#define IEEE80211_FC0_SUBTYPE_AUTH 0xb0
#define IEEE80211_STATUS_ALG 13
#define IEEE80211_IS_MULTICAST(a) (*(const u_int8_t *)(a) & 0x01)
#define BE_READ_2(p) ((u_int16_t)(((const u_int8_t *)(p))[0] << 8 | ((const u_int8_t *)(p))[1]))
#define LE_READ_2(p) ((u_int16_t)(((const u_int8_t *)(p))[0] | ((const u_int8_t *)(p))[1] << 8))
static u_int64_t BE_READ_8(const u_int8_t *p) { u_int64_t v = 0; for (int i = 0; i < 8; i++) v = v << 8 | p[i]; return v; }
enum ieee80211_opmode { IEEE80211_M_STA = 1, IEEE80211_M_IBSS = 0, IEEE80211_M_HOSTAP = 6 };
enum ieee80211_state { IEEE80211_S_INIT, IEEE80211_S_SCAN, IEEE80211_S_AUTH, IEEE80211_S_ASSOC, IEEE80211_S_RUN };
enum { RSNA_SUPP_INITIALIZE, RSNA_SUPP_PTKSTART, RSNA_SUPP_PTKNEGOTIATING, RSNA_SUPP_PTKDONE };
struct ether_header { u_int8_t ether_dhost[6], ether_shost[6]; u_int16_t ether_type; } __packed;
struct ieee80211_frame { u_int8_t i_fc[2], i_dur[2], i_addr1[6], i_addr2[6], i_addr3[6], i_seq[2]; } __packed;
struct ieee80211_rxinfo { int dummy; };
struct ieee80211_ptk { u_int8_t kck[16], kek[16], tk[32]; };
struct ieee80211_pmk { u_int8_t pmk_key[IEEE80211_PMK_LEN]; };
struct ieee80211_sae { int sae_state; u_int8_t sae_pmk[IEEE80211_PMK_LEN]; };
struct ieee80211_node {
    int ni_rsnprotos; u_int32_t ni_rsnakms; int ni_rsncipher, ni_rsngroupcipher; int ni_port_valid, ni_rsn_supp_state;
    int ni_replaycnt_ok; u_int64_t ni_replaycnt; struct ieee80211_sae ni_sae; u_int8_t ni_pmk[IEEE80211_PMK_LEN];
    u_int32_t ni_flags; u_int8_t ni_nonce[EAPOL_KEY_NONCE_LEN]; u_int8_t ni_macaddr[6];
};
struct _ifnet { u_int64_t if_ibytes, if_imcasts; int if_flags; const char *if_xname; };
struct ieee80211_stats { u_int32_t is_rx_nombuf, is_rx_eapol_key, is_rx_eapol_replay, is_rx_eapol_badmic, is_rx_auth_unsupported; };
struct ieee80211com {
    struct _ifnet ic_if; struct ieee80211_stats ic_stats; enum ieee80211_opmode ic_opmode; enum ieee80211_state ic_state;
    struct ieee80211_node *ic_bss; u_int8_t ic_psk[IEEE80211_PMK_LEN]; u_int8_t ic_myaddr[6]; u_int8_t ic_nonce[EAPOL_KEY_NONCE_LEN];
    int ic_deauth_reason; int ic_assoc_status;
};
#define IEEE80211_SEND_MGMT(ic, ni, type, arg) (++g.mgmt_sent)
// The mbuf: one exact-size heap block, so any read past the frame is a sanitizer error.
struct mb { u_int8_t *base, *data; size_t len; bool freed; };
typedef struct mb *mbuf_t;
static size_t mbuf_len(mbuf_t m) { return m->len; }
static size_t mbuf_pkthdr_len(mbuf_t m) { return m->len; }
static void mbuf_adj(mbuf_t m, int n) { m->data += n; m->len -= n; }
static int mbuf_pullup(mbuf_t *m, size_t n) { return (*m)->len >= n ? 0 : 1; }
static void mbuf_freem(mbuf_t m) { m->freed = true; }
#define mtod(m, t) ((t)((m)->data))
// What the code under test did.
static struct { int allow_wpa3, auth_sae, auth_open, mgmt_sent, msg1_called, msg2_sent, msg3, group, pmksa; u_int8_t pmk_used[32]; } g;
static struct ieee80211_pmk cached_pmk;
static int ieee80211_node_allow_wpa3(struct ieee80211com *, const struct ieee80211_node *) { return g.allow_wpa3; }
static const char *ether_sprintf(const u_int8_t *) { return "x"; }
static void ieee80211_auth_sae(struct ieee80211com *, const struct ieee80211_frame *, const u_int8_t *, size_t, struct ieee80211_node *, struct ieee80211_rxinfo *, u_int16_t, u_int16_t) { ++g.auth_sae; }
static void ieee80211_auth_open(struct ieee80211com *, const struct ieee80211_frame *, struct ieee80211_node *, struct ieee80211_rxinfo *, u_int16_t, u_int16_t) { ++g.auth_open; }
static struct ieee80211_pmk *ieee80211_pmksa_find(struct ieee80211com *, struct ieee80211_node *, const u_int8_t *) { ++g.pmksa; return &cached_pmk; }
#define arc4random_buf test_arc4random_buf
static void arc4random_buf(void *p, size_t n) { memset(p, 0x5a, n); }
static void ieee80211_derive_ptk(enum ieee80211_akm, const u_int8_t *pmk, const u_int8_t *, const u_int8_t *, const u_int8_t *, const u_int8_t *, struct ieee80211_ptk *t) { memcpy(g.pmk_used, pmk, 32); memset(t, 0, sizeof *t); }
static int ieee80211_send_4way_msg2(struct ieee80211com *, struct ieee80211_node *, const u_int8_t *, const struct ieee80211_ptk *) { ++g.msg2_sent; return 0; }
static void ieee80211_recv_4way_msg3(struct ieee80211com *, struct ieee80211_eapol_key *, struct ieee80211_node *) { ++g.msg3; }
static void ieee80211_recv_4way_msg2or4(struct ieee80211com *, struct ieee80211_eapol_key *, struct ieee80211_node *) {}
static void ieee80211_recv_eapol_key_req(struct ieee80211com *, struct ieee80211_eapol_key *, struct ieee80211_node *) {}
static void ieee80211_recv_wpa_group_msg1(struct ieee80211com *, struct ieee80211_eapol_key *, struct ieee80211_node *) { ++g.group; }
static void ieee80211_recv_rsn_group_msg1(struct ieee80211com *, struct ieee80211_eapol_key *, struct ieee80211_node *) { ++g.group; }
static void ieee80211_recv_group_msg2(struct ieee80211com *, struct ieee80211_eapol_key *, struct ieee80211_node *) {}
void ieee80211_recv_4way_msg1(struct ieee80211com *ic, struct ieee80211_eapol_key *key, struct ieee80211_node *ni);
static void msg1_hook() { ++g.msg1_called; }
int ieee80211_node_sae_assoc(struct ieee80211com *ic, const struct ieee80211_node *ni);
''' + sae_assoc + '\n' + lengths + '\n' + key_input + '\n' + msg1.replace('{\n', '{\n    msg1_hook();\n', 1) + '\n' + recv_auth + r'''

static const u_int8_t PSK[32] = {0x11}, SAE_PMK[32] = {0x22}, CACHED[32] = {0x33};
static struct ieee80211com ic;
static struct ieee80211_node bss;

static void reset(int allow, u_int32_t akm, int sae_state, int desc_cipher_ccmp = 1) {
    memset(&g, 0, sizeof g); memset(&ic, 0, sizeof ic); memset(&bss, 0, sizeof bss);
    g.allow_wpa3 = allow;
    ic.ic_opmode = IEEE80211_M_STA; ic.ic_state = IEEE80211_S_RUN; ic.ic_bss = &bss; memcpy(ic.ic_psk, PSK, 32);
    bss.ni_rsnprotos = IEEE80211_PROTO_RSN; bss.ni_rsnakms = akm; bss.ni_rsn_supp_state = RSNA_SUPP_PTKSTART;
    bss.ni_rsncipher = bss.ni_rsngroupcipher = desc_cipher_ccmp ? IEEE80211_CIPHER_CCMP : IEEE80211_CIPHER_TKIP;
    bss.ni_sae.sae_state = sae_state; memcpy(bss.ni_sae.sae_pmk, SAE_PMK, 32);
    memcpy(cached_pmk.pmk_key, CACHED, 32);
    last_log.clear(); log_lines = 0;
}

// An EAPOL-Key frame behind an Ethernet header, in a heap block of exactly its size.
static void eapol(u_int16_t info, u_int16_t bodylen, u_int16_t paylen, size_t keydata, u_int8_t desc_type = 2, u_int8_t first_kde = 0) {
    const size_t n = sizeof(struct ether_header) + sizeof(struct ieee80211_eapol_key) + keydata;
    u_int8_t *buf = (u_int8_t *)malloc(n);
    memset(buf, 0, n);
    struct ieee80211_eapol_key *k = (struct ieee80211_eapol_key *)(buf + sizeof(struct ether_header));
    k->version = 2; k->type = 3; k->desc = desc_type;
    k->len[0] = bodylen >> 8; k->len[1] = bodylen & 0xff;
    k->info[0] = info >> 8; k->info[1] = info & 0xff;
    k->paylen[0] = paylen >> 8; k->paylen[1] = paylen & 0xff;
    k->replaycnt[7] = 1;
    if (keydata >= 2) { buf[n - keydata] = first_kde; buf[n - keydata + 1] = (u_int8_t)(keydata - 2); }
    struct mb m = { buf, buf, n, false };
    ieee80211_eapol_key_input(&ic, &m, &bss);
    assert(m.freed);
    free(buf);
}
static const size_t KEY = sizeof(struct ieee80211_eapol_key);
static u_int16_t body_for(size_t keydata) { return (u_int16_t)(KEY - 4 + keydata); }
#define MSG1(ver) (u_int16_t)(EAPOL_KEY_PAIRWISE | EAPOL_KEY_KEYACK | (ver))

static void auth(u_int16_t algo, u_int16_t seq, u_int16_t status) {
    u_int8_t *buf = (u_int8_t *)malloc(sizeof(struct ieee80211_frame) + 6);
    memset(buf, 0, sizeof(struct ieee80211_frame));
    u_int8_t *f = buf + sizeof(struct ieee80211_frame);
    f[0] = algo & 0xff; f[1] = algo >> 8; f[2] = seq & 0xff; f[3] = seq >> 8; f[4] = status & 0xff; f[5] = status >> 8;
    struct mb m = { buf, buf, sizeof(struct ieee80211_frame) + 6, false };
    struct ieee80211_rxinfo rxi = {};
    ieee80211_recv_auth(&ic, &m, &bss, &rxi);
    free(buf);
}

int main() {
    assert(KEY == 99);
    // ---- 1. the length rule, every combination: accepted means header and key data lie inside what arrived
    for (unsigned body = 0; body < 400; ++body)
        for (unsigned pay = 0; pay < 400; ++pay)
            for (size_t pkt : {(size_t)0, (size_t)98, (size_t)99, (size_t)150, (size_t)300, (size_t)500})
                if (ieee80211_eapol_key_lengths(pkt, (u_int16_t)body, (u_int16_t)pay) == NULL)
                    assert(4 + body >= KEY && 4 + body <= pkt && KEY + pay <= 4 + body && 4 + body <= MCLBYTES);
    for (unsigned body = 0; body < 95; ++body)
        assert(ieee80211_eapol_key_lengths(4096, (u_int16_t)body, 65535) != NULL && ieee80211_eapol_key_lengths(4096, (u_int16_t)body, 0) != NULL);
    assert(ieee80211_eapol_key_lengths(99, 95, 0) == NULL && ieee80211_eapol_key_lengths(99, 95, 1) != NULL);
    assert(ieee80211_eapol_key_lengths(200, 196, 101) == NULL && ieee80211_eapol_key_lengths(200, 196, 102) != NULL);
    assert(ieee80211_eapol_key_lengths(4000, 2044, 0) == NULL && ieee80211_eapol_key_lengths(4000, 2045, 0) != NULL);
    assert(ieee80211_eapol_key_lengths(150, 196, 0) != NULL);

    // ---- 2. the spoofed short frame: body shorter than the header, key data length 65535. Dropped before any parser.
    for (u_int16_t body : {(u_int16_t)0, (u_int16_t)1, (u_int16_t)50, (u_int16_t)94}) {
        reset(0, IEEE80211_AKM_PSK, SAE_STATE_NOTHING);
        eapol(MSG1(EAPOL_KEY_DESC_V2), body, 65535, 0);
        assert(g.msg1_called == 0 && last_log.find("bad body length") != std::string::npos);
        reset(1, IEEE80211_AKM_SAE, SAE_STATE_ACCEPTED);
        eapol(MSG1(EAPOL_KEY_DESC_USE_AKM), body, 65535, 0);
        assert(g.msg1_called == 0);
    }
    reset(0, IEEE80211_AKM_PSK, SAE_STATE_NOTHING);                // key data longer than the declared body
    eapol(MSG1(EAPOL_KEY_DESC_V2), body_for(22), 23, 22);
    assert(g.msg1_called == 0 && last_log.find("bad key data length") != std::string::npos);

    // ---- 3. WPA2 unchanged: message 1 answered with the pre-shared key, also with a PMKID KDE in the key data
    reset(0, IEEE80211_AKM_PSK, SAE_STATE_NOTHING);
    eapol(MSG1(EAPOL_KEY_DESC_V2), body_for(0), 0, 0);
    assert(g.msg1_called == 1 && g.msg2_sent == 1 && memcmp(g.pmk_used, PSK, 32) == 0);
    reset(0, IEEE80211_AKM_PSK, SAE_STATE_NOTHING);
    eapol(MSG1(EAPOL_KEY_DESC_V2), body_for(22), 22, 22, 2, IEEE80211_ELEMID_VENDOR);
    assert(g.msg2_sent == 1 && memcmp(g.pmk_used, PSK, 32) == 0);
    // a WPA2/WPA3 network joined as WPA2 (switch off): the AKM chosen is PSK, the AP also offers SAE
    reset(0, IEEE80211_AKM_PSK, SAE_STATE_NOTHING);
    eapol(MSG1(EAPOL_KEY_DESC_V2), body_for(0), 0, 0);
    assert(g.msg2_sent == 1 && memcmp(g.pmk_used, PSK, 32) == 0);
    // SHA-256 PSK: descriptor version 3, the pre-shared key
    reset(0, IEEE80211_AKM_SHA256_PSK, SAE_STATE_NOTHING);
    eapol(MSG1(EAPOL_KEY_DESC_V3), body_for(0), 0, 0);
    assert(g.msg2_sent == 1 && memcmp(g.pmk_used, PSK, 32) == 0);
    // 802.1X: the cached key
    reset(0, IEEE80211_AKM_8021X, SAE_STATE_NOTHING);
    eapol(MSG1(EAPOL_KEY_DESC_V2), body_for(0), 0, 0);
    assert(g.msg2_sent == 1 && g.pmksa == 1 && memcmp(g.pmk_used, CACHED, 32) == 0);

    // ---- 4. SAE: nothing before SAE is accepted, whatever the descriptor version
    for (int state : {SAE_STATE_NOTHING, SAE_STATE_COMMITTED, SAE_STATE_CONFIRMED})
        for (int ver : {EAPOL_KEY_DESC_USE_AKM, EAPOL_KEY_DESC_V1, EAPOL_KEY_DESC_V2, EAPOL_KEY_DESC_V3}) {
            reset(1, IEEE80211_AKM_SAE, state);
            eapol(MSG1(ver), body_for(0), 0, 0);
            assert(g.msg1_called == 0 && g.msg2_sent == 0);
            assert(last_log.find("SAE has not been accepted") != std::string::npos);
            reset(1, IEEE80211_AKM_SAE, state);                    // group messages too
            eapol((u_int16_t)(EAPOL_KEY_KEYMIC | EAPOL_KEY_KEYACK | ver), body_for(0), 0, 0);
            assert(g.group == 0);
        }
    // after SAE: descriptor version 0 only, and SAE's key, never the pre-shared one
    reset(1, IEEE80211_AKM_SAE, SAE_STATE_ACCEPTED);
    eapol(MSG1(EAPOL_KEY_DESC_USE_AKM), body_for(0), 0, 0);
    assert(g.msg2_sent == 1 && memcmp(g.pmk_used, SAE_PMK, 32) == 0);
    for (int ver : {EAPOL_KEY_DESC_V1, EAPOL_KEY_DESC_V2, EAPOL_KEY_DESC_V3}) {
        reset(1, IEEE80211_AKM_SAE, SAE_STATE_ACCEPTED);
        eapol(MSG1(ver), body_for(0), 0, 0);
        assert(g.msg1_called == 0);
    }
    // a PTK rekey in RUN (SAE stays accepted for the association) still works
    reset(1, IEEE80211_AKM_SAE, SAE_STATE_ACCEPTED);
    bss.ni_rsn_supp_state = RSNA_SUPP_PTKDONE;
    eapol(MSG1(EAPOL_KEY_DESC_USE_AKM), body_for(0), 0, 0);
    assert(g.msg2_sent == 1 && memcmp(g.pmk_used, SAE_PMK, 32) == 0);
    // the switch turned off during the join: SAE was negotiated, so the same rules hold
    reset(0, IEEE80211_AKM_SAE, SAE_STATE_ACCEPTED);
    eapol(MSG1(EAPOL_KEY_DESC_USE_AKM), body_for(0), 0, 0);
    assert(g.msg2_sent == 1 && memcmp(g.pmk_used, SAE_PMK, 32) == 0);
    reset(0, IEEE80211_AKM_SAE, SAE_STATE_NOTHING);
    eapol(MSG1(EAPOL_KEY_DESC_V3), body_for(0), 0, 0);
    assert(g.msg1_called == 0);

    // ---- 5. message 1 called directly (the kept early message 1 is replayed this way): no pre-shared key fallback
    for (int allow : {1, 0}) {
        reset(allow, IEEE80211_AKM_SAE, SAE_STATE_CONFIRMED);
        struct ieee80211_eapol_key k = {};
        ieee80211_recv_4way_msg1(&ic, &k, &bss);
        assert(g.msg2_sent == 0 && !(bss.ni_flags & IEEE80211_NODE_PMK));
    }

    // ---- 6. authentication: an SAE join answers only SAE frames
    for (int allow : {1, 0}) {                                     // selected, or negotiated with the switch since turned off
        for (u_int16_t status : {(u_int16_t)0, (u_int16_t)17}) {
            reset(allow, IEEE80211_AKM_SAE, SAE_STATE_COMMITTED); ic.ic_state = IEEE80211_S_AUTH;
            auth(IEEE80211_AUTH_ALG_OPEN, 2, status);
            assert(g.auth_open == 0 && g.auth_sae == 0 && ic.ic_stats.is_rx_auth_unsupported == 1);
            assert(last_log.find("this join uses SAE") != std::string::npos);
        }
        reset(allow, IEEE80211_AKM_SAE, SAE_STATE_COMMITTED); ic.ic_state = IEEE80211_S_AUTH;
        auth(IEEE80211_AUTH_ALG_SHARED, 2, 0);
        assert(g.auth_open == 0 && g.mgmt_sent == 0);
        reset(allow, IEEE80211_AKM_SAE, SAE_STATE_COMMITTED); ic.ic_state = IEEE80211_S_AUTH;
        auth(IEEE80211_AUTH_ALG_SAE, 1, 0);
        assert(g.auth_sae == 1 && g.auth_open == 0 && ic.ic_stats.is_rx_auth_unsupported == 0);
    }
    // the AP offers SAE but the switch is off and PSK was chosen: open authentication as before
    reset(0, IEEE80211_AKM_PSK, SAE_STATE_NOTHING); ic.ic_state = IEEE80211_S_AUTH;
    auth(IEEE80211_AUTH_ALG_OPEN, 2, 0);
    assert(g.auth_open == 1 && log_lines == 0 && ic.ic_deauth_reason == IEEE80211_REASON_UNSPECIFIED && ic.ic_assoc_status == 0xffff);
    reset(0, IEEE80211_AKM_PSK, SAE_STATE_NOTHING); ic.ic_state = IEEE80211_S_AUTH;
    auth(IEEE80211_AUTH_ALG_SHARED, 2, 0);
    assert(g.auth_open == 0 && ic.ic_stats.is_rx_auth_unsupported == 1);
    reset(1, IEEE80211_AKM_SAE, SAE_STATE_NOTHING); ic.ic_bss = NULL;   // no BSS yet: the rule has nothing to go by
    auth(IEEE80211_AUTH_ALG_OPEN, 2, 0);
    assert(g.auth_open == 1);
    reset(1, IEEE80211_AKM_SAE, SAE_STATE_NOTHING); ic.ic_opmode = IEEE80211_M_HOSTAP;   // station mode only
    auth(IEEE80211_AUTH_ALG_OPEN, 1, 0);
    assert(g.auth_open == 1);
    puts("ok: an SAE join takes no open authentication, no EAPOL-Key frame before SAE and never the pre-shared key; "
         "short EAPOL-Key frames are dropped before any parser; WPA2, SHA-256 PSK, 802.1X and a completed SAE join unchanged");
}
'''
with tempfile.TemporaryDirectory(prefix='qwz-sae-enforce-') as directory:
    src = Path(directory) / 'test.cpp'
    exe = Path(directory) / 'test'
    src.write_text(code)
    subprocess.run(['xcrun', 'clang++', '-std=c++14', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-unused-function',
                    '-Wno-unused-variable', '-Wno-unused-but-set-variable', '-Wno-sign-compare', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    str(src), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True)
