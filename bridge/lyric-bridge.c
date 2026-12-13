/*
 * lyricBridge: tells the widget what is playing, and presses the buttons.
 *
 *   lyricBridge <ws-url> [players,in,order,of,preference]
 *
 * Watches every MPRIS player on the session bus, picks the one that matters and reports it over the
 * widget's WebSocket as {"type":"tick", ...} whenever something changes. No change, no message.
 * The widget sends back {"cmd": "play"|"pause"|"next"|"previous"|"seek"|"sync", "player", "posMs",
 * "seq"}; play and pause are checked afterwards and answered with {"type":"cmd_result", ...}.
 */
#define _GNU_SOURCE

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#if defined(USE_ELOGIND)
#include <elogind/sd-bus.h>
#elif defined(USE_BASU)
#include <basu/sd-bus.h>
#else
#include <systemd/sd-bus.h>
#endif

#define MPRIS "org.mpris.MediaPlayer2"
#define MPRIS_PLAYER "org.mpris.MediaPlayer2.Player"
#define MPRIS_PATH "/org/mpris/MediaPlayer2"
#define PREFIX_LEN (sizeof(MPRIS))
#define CALL_TIMEOUT_US (2 * 1000000ULL)

static volatile sig_atomic_t g_stop = 0;

static void handle_sig(int sig) {
    (void)sig;
    g_stop = 1;
}

/* ---- WebSocket client ------------------------------------------------------------------ */

static uint64_t monotonic_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000L);
}

static bool write_all(int fd, const void *buf, size_t len) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t off = 0;
    while (off < len) {
        ssize_t n = write(fd, p + off, len - off);
        if (n < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                struct pollfd pfd = { .fd = fd, .events = POLLOUT };
                if (poll(&pfd, 1, 2000) <= 0) return false;
                continue;
            }
            return false;
        }
        off += (size_t)n;
    }
    return true;
}

static bool read_exact(int fd, void *buf, size_t len, int timeout_ms) {
    uint8_t *p = (uint8_t *)buf;
    size_t off = 0;
    while (off < len) {
        struct pollfd pfd = { .fd = fd, .events = POLLIN };
        int pr = poll(&pfd, 1, timeout_ms);
        if (pr <= 0) return false;
        ssize_t n = read(fd, p + off, len - off);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            return false;
        }
        off += (size_t)n;
    }
    return true;
}

static void random_bytes(uint8_t *out, size_t len) {
    int fd = open("/dev/urandom", O_RDONLY);
    if (fd >= 0) {
        size_t off = 0;
        while (off < len) {
            ssize_t n = read(fd, out + off, len - off);
            if (n <= 0) break;
            off += (size_t)n;
        }
        close(fd);
        if (off == len) return;
    }
    uint64_t s = monotonic_ms() ^ (uint64_t)getpid();
    for (size_t i = 0; i < len; i++) {
        s = s * 6364136223846793005ULL + 1442695040888963407ULL;
        out[i] = (uint8_t)(s >> 56);
    }
}

static int parse_ws_url(const char *url, char *host, size_t host_sz, char *port, size_t port_sz, char *path, size_t path_sz) {
    const char *p = url;
    if (strncmp(p, "ws://", 5) == 0) {
        p += 5;
    } else {
        return -1;
    }
    const char *slash = strchr(p, '/');
    const char *host_end = slash ? slash : p + strlen(p);
    const char *colon = memchr(p, ':', (size_t)(host_end - p));

    if (colon) {
        size_t hlen = (size_t)(colon - p);
        size_t plen = (size_t)(host_end - colon - 1);
        if (hlen == 0 || hlen >= host_sz || plen == 0 || plen >= port_sz) return -1;
        memcpy(host, p, hlen);
        host[hlen] = '\0';
        memcpy(port, colon + 1, plen);
        port[plen] = '\0';
    } else {
        size_t hlen = (size_t)(host_end - p);
        if (hlen == 0 || hlen >= host_sz) return -1;
        memcpy(host, p, hlen);
        host[hlen] = '\0';
        snprintf(port, port_sz, "80");
    }

    if (slash) {
        snprintf(path, path_sz, "%s", slash);
    } else {
        snprintf(path, path_sz, "/");
    }
    return 0;
}

static int connect_tcp(const char *host, const char *port, int timeout_ms) {
    struct addrinfo hints = {0}, *res = NULL;
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;

    if (getaddrinfo(host, port, &hints, &res) != 0 || !res) {
        return -1;
    }

    int sock = -1;
    for (struct addrinfo *it = res; it; it = it->ai_next) {
        int s = socket(it->ai_family, it->ai_socktype, it->ai_protocol);
        if (s < 0) continue;

        int flags = fcntl(s, F_GETFL, 0);
        if (flags >= 0) fcntl(s, F_SETFL, flags | O_NONBLOCK);

        int rc = connect(s, it->ai_addr, it->ai_addrlen);
        if (rc == 0 || (rc < 0 && errno == EINPROGRESS)) {
            struct pollfd pfd = { .fd = s, .events = POLLOUT };
            if (poll(&pfd, 1, timeout_ms) == 1) {
                int err = 0;
                socklen_t elen = sizeof(err);
                if (getsockopt(s, SOL_SOCKET, SO_ERROR, &err, &elen) == 0 && err == 0) {
                    if (flags >= 0) fcntl(s, F_SETFL, flags);
                    sock = s;
                    break;
                }
            }
        }
        close(s);
    }

    freeaddrinfo(res);
    return sock;
}

static void base64(const uint8_t *in, size_t len, char *out) {
    static const char tbl[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    for (size_t i = 0; i < len; i += 3) {
        uint32_t v = (uint32_t)in[i] << 16 | (i + 1 < len ? (uint32_t)in[i + 1] << 8 : 0) | (i + 2 < len ? in[i + 2] : 0);
        *out++ = tbl[v >> 18 & 63];
        *out++ = tbl[v >> 12 & 63];
        *out++ = i + 1 < len ? tbl[v >> 6 & 63] : '=';
        *out++ = i + 2 < len ? tbl[v & 63] : '=';
    }
    *out = '\0';
}

static bool ws_handshake(int sock, const char *host, const char *port, const char *path) {
    uint8_t nonce[16];
    random_bytes(nonce, sizeof(nonce));

    char ws_key[32];
    base64(nonce, sizeof(nonce), ws_key);

    char req[1024];
    int n = snprintf(req, sizeof(req),
                     "GET %s HTTP/1.1\r\n"
                     "Host: %s:%s\r\n"
                     "Upgrade: websocket\r\n"
                     "Connection: Upgrade\r\n"
                     "Sec-WebSocket-Key: %s\r\n"
                     "Sec-WebSocket-Version: 13\r\n\r\n",
                     path, host, port, ws_key);
    if (n <= 0 || (size_t)n >= sizeof(req)) return false;
    if (!write_all(sock, req, (size_t)n)) return false;

    char resp[2048];
    size_t rlen = 0;
    while (rlen + 1 < sizeof(resp)) {
        struct pollfd pfd = { .fd = sock, .events = POLLIN };
        if (poll(&pfd, 1, 3000) <= 0) return false;
        ssize_t r = read(sock, resp + rlen, 1);
        if (r <= 0) return false;
        rlen += (size_t)r;
        resp[rlen] = '\0';
        if (rlen >= 4 && memcmp(resp + rlen - 4, "\r\n\r\n", 4) == 0) break;
    }

    return strstr(resp, " 101 ") != NULL;
}

static bool ws_send_frame(int sock, uint8_t opcode, const char *payload, size_t len) {
    uint8_t header[14];
    size_t hlen = 0;
    header[hlen++] = (uint8_t)(0x80 | (opcode & 0x0f));

    if (len < 126) {
        header[hlen++] = (uint8_t)(0x80 | len);
    } else if (len <= 0xffff) {
        header[hlen++] = 0x80 | 126;
        header[hlen++] = (uint8_t)((len >> 8) & 0xff);
        header[hlen++] = (uint8_t)(len & 0xff);
    } else {
        header[hlen++] = 0x80 | 127;
        uint64_t l64 = (uint64_t)len;
        for (int shift = 56; shift >= 0; shift -= 8) {
            header[hlen++] = (uint8_t)((l64 >> shift) & 0xff);
        }
    }

    uint8_t mask[4];
    random_bytes(mask, sizeof(mask));
    memcpy(header + hlen, mask, 4);
    hlen += 4;

    uint8_t *buf = malloc(hlen + len);
    if (!buf) return false;
    memcpy(buf, header, hlen);
    for (size_t i = 0; i < len; i++) {
        buf[hlen + i] = (uint8_t)payload[i] ^ mask[i & 3];
    }

    bool ok = write_all(sock, buf, hlen + len);
    free(buf);
    return ok;
}

static bool ws_send_text(int sock, const char *json, size_t len) {
    return ws_send_frame(sock, 0x1, json, len);
}

/* Reads one frame. Returns its malloc'ed text ("" for control frames), or NULL once the socket is done. */
static char *ws_read(int sock) {
    uint8_t hdr[2], ext[8], mask[4] = {0};
    if (!read_exact(sock, hdr, 2, 1000)) return NULL;
    uint8_t opcode = hdr[0] & 0x0f;
    bool masked = (hdr[1] & 0x80) != 0;
    uint64_t plen = hdr[1] & 0x7f;
    size_t next = plen == 126 ? 2 : (plen == 127 ? 8 : 0);
    if (next) {
        if (!read_exact(sock, ext, next, 1000)) return NULL;
        plen = 0;
        for (size_t i = 0; i < next; i++) plen = (plen << 8) | ext[i];
    }
    if (masked && !read_exact(sock, mask, 4, 1000)) return NULL;
    if (plen > 65536) return NULL;
    char *payload = malloc((size_t)plen + 1);
    if (!payload) return NULL;
    if (plen > 0 && !read_exact(sock, payload, (size_t)plen, 1000)) {
        free(payload);
        return NULL;
    }
    for (size_t i = 0; masked && i < (size_t)plen; i++) payload[i] ^= (char)mask[i & 3];
    payload[plen] = '\0';
    if (opcode == 0x8) {
        free(payload);
        return NULL;
    }
    if (opcode == 0x9) ws_send_frame(sock, 0xA, payload, (size_t)plen);
    if (opcode != 0x1) payload[0] = '\0';
    return payload;
}

/* ---- Text helpers ------------------------------------------------------------------------ */

typedef struct {
    char *s;
    size_t len, cap;
} Buf;

static void buf_add(Buf *b, const char *s, size_t n) {
    if (b->len + n + 1 > b->cap) {
        size_t cap = (b->len + n + 1) * 2;
        char *p = realloc(b->s, cap);
        if (!p) abort();
        b->s = p;
        b->cap = cap;
    }
    memcpy(b->s + b->len, s, n);
    b->len += n;
    b->s[b->len] = '\0';
}

__attribute__((format(printf, 2, 3))) static void buf_fmt(Buf *b, const char *fmt, ...) {
    char tmp[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(tmp, sizeof(tmp), fmt, ap);
    va_end(ap);
    if (n > 0) buf_add(b, tmp, (size_t)n < sizeof(tmp) ? (size_t)n : sizeof(tmp) - 1);
}

/* A JSON string, quotes included. D-Bus guarantees valid UTF-8. */
static void buf_json(Buf *b, const char *s) {
    buf_add(b, "\"", 1);
    for (; s && *s; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') {
            char e[2] = { '\\', (char)c };
            buf_add(b, e, 2);
        } else if (c < 0x20) {
            buf_fmt(b, "\\u%04x", c);
        } else {
            buf_add(b, s, 1);
        }
    }
    buf_add(b, "\"", 1);
}

/* Value of a key in the flat JSON the widget sends (player names and numbers: nothing to unescape). */
static bool json_field(const char *json, const char *key, char *out, size_t out_sz) {
    char pat[64];
    snprintf(pat, sizeof(pat), "\"%s\":", key);
    out[0] = '\0';
    const char *p = strstr(json, pat);
    if (!p) return false;
    p += strlen(pat);
    const char *end = ",}";
    if (*p == '"') {
        p++;
        end = "\"";
    }
    size_t n = strcspn(p, end);
    if (n >= out_sz) return false;
    memcpy(out, p, n);
    out[n] = '\0';
    return true;
}

static void set_str(char **dst, const char *src) {
    char *n = strdup(src ? src : "");
    if (!n) abort();
    free(*dst);
    *dst = n;
}

/* ---- Players ------------------------------------------------------------------------------- */

typedef enum { STOPPED, PAUSED, PLAYING } Status;
static const char *const STATUS_NAME[] = { "Stopped", "Paused", "Playing" };

typedef struct Player {
    struct Player *next;
    char *name;   /* org.mpris.MediaPlayer2.foo */
    char *owner;  /* :1.23, signals come from this */
    bool loaded;  /* properties have arrived at least once */
    Status status;
    uint64_t playing_since_ms;

    char *title, *artist, *album, *cover, *url, *track_path, *text;
    char *artists_json;
    int64_t length_us;
    int browser_pid;  /* plasma-browser-integration: the browser it speaks for */
    bool can_seek;

    /* Clock: at anchor_ms the song was at anchor_us. */
    int64_t anchor_us;
    uint64_t anchor_ms;
    int64_t last_raw_us;
    uint64_t last_raw_ms;
    bool has_raw;
    bool stepped;           /* Position only refreshes now and then (spotifast: once a second) */
    uint64_t burst_until_ms; /* sample quickly until then, to catch the moment it refreshes */
    uint64_t seek_hold_ms;  /* just seeked: ignore positions from before the jump until then */

    sd_bus_slot *props_call, *pos_call;
    bool props_again;       /* changed while a request was under way */
    uint64_t props_due_ms, pos_due_ms;
} Player;

typedef struct {
    Player *player;
    Status want;
    bool toggled;
    uint64_t check_ms, give_up_ms;
    char seq[24], action[16];
} PendingCommand;

static sd_bus *g_bus;
static int g_sock = -1;
static Player *g_players;
static Player *g_current;
static const char *g_prefer = "";
static bool g_dirty = true;      /* something the widget should hear about */
static uint64_t g_gone_ms;       /* when the current player stopped or left, 0 if it has not */
static PendingCommand g_cmd;

static int64_t position_now(const Player *p, uint64_t now) {
    int64_t pos = p->anchor_us;
    if (p->status == PLAYING) pos += (int64_t)(now - p->anchor_ms) * 1000;
    if (pos < 0) pos = 0;
    if (p->length_us > 0 && pos > p->length_us) pos = p->length_us;
    return pos;
}

static void set_anchor(Player *p, int64_t us, uint64_t ms) {
    p->anchor_us = us;
    p->anchor_ms = ms;
    if (p == g_current) g_dirty = true;
}

static void start_burst(Player *p, uint64_t now) {
    p->burst_until_ms = now + 1600;
    p->pos_due_ms = now;
}

/* One reading of Position. Many players refresh it only about once a second, so a reading is never
 * ahead of the music but may be behind: the same value again, or one slightly in the past, says
 * nothing new. The instant it changes is when it is exact. */
static void on_position(Player *p, int64_t raw, uint64_t now) {
    bool first = !p->has_raw;
    bool same = p->has_raw && raw == p->last_raw_us;
    uint64_t gap = now - p->last_raw_ms;
    int64_t since = p->has_raw ? raw - p->last_raw_us : 0;
    p->has_raw = true;
    p->last_raw_us = raw;
    p->last_raw_ms = now;

    if (now < p->seek_hold_ms) {
        int64_t off = raw - position_now(p, now);
        if (off > 1500000 || off < -1500000) return;
        p->seek_hold_ms = 0;
    }
    if (p->status != PLAYING) {
        if (raw != p->anchor_us) set_anchor(p, raw, now);
        return;
    }
    if (first) {
        set_anchor(p, raw, now);
        return;
    }
    if (same) {
        if (gap >= 15 && gap < 400) p->stepped = true;
        /* Nothing for a long time: the player is buffering, and the lyrics should wait too. */
        if (position_now(p, now) - raw > 2500000) set_anchor(p, raw, now);
        return;
    }
    int64_t drift = raw - position_now(p, now);
    int64_t slack = p->stepped ? 1150000 : 60000;
    if (p->stepped && gap <= 120 && since > 120000 && since < 5000000) {
        /* Caught it changing. */
        if (drift > 25000 || drift < -25000) set_anchor(p, raw, now - gap / 2);
    } else if (drift > 40000 || drift < -slack) {
        set_anchor(p, raw, now);
        if (p->stepped) start_burst(p, now);
    }
}

static void request_props(Player *p);

static int read_string_list(sd_bus_message *m, Buf *json, char **first) {
    int n = 0, r = sd_bus_message_enter_container(m, 'a', "s");
    if (r < 0) return r;
    const char *s;
    buf_add(json, "[", 1);
    while ((r = sd_bus_message_read(m, "s", &s)) > 0) {
        if (!*s) continue;
        if (n++) buf_add(json, ",", 1);
        else set_str(first, s);
        buf_json(json, s);
    }
    buf_add(json, "]", 1);
    return r < 0 ? r : sd_bus_message_exit_container(m);
}

typedef struct {
    char *title, *artist, *album, *cover, *url, *track_path, *text, *artists_json;
    int64_t length_us;
    int browser_pid;
} Meta;

/* Reads a variant holding a number of any type; some players send lengths as strings or doubles. */
static int64_t read_number(sd_bus_message *m, const char *sig) {
    int64_t v = 0;
    if (sd_bus_message_enter_container(m, 'v', sig) < 0) return 0;
    switch (sig[0]) {
    case 'x': case 't': sd_bus_message_read_basic(m, sig[0], &v); break;
    case 'i': { int32_t x = 0; sd_bus_message_read_basic(m, 'i', &x); v = x; break; }
    case 'u': { uint32_t x = 0; sd_bus_message_read_basic(m, 'u', &x); v = x; break; }
    case 'd': { double x = 0; sd_bus_message_read_basic(m, 'd', &x); v = (int64_t)x; break; }
    case 's': { const char *x = ""; sd_bus_message_read_basic(m, 's', &x); v = strtoll(x, NULL, 10); break; }
    default: sd_bus_message_skip(m, sig);
    }
    sd_bus_message_exit_container(m);
    return v;
}

static void read_text(sd_bus_message *m, const char *sig, char **dst) {
    const char *s = "";
    if (sd_bus_message_enter_container(m, 'v', sig) < 0) return;
    sd_bus_message_read_basic(m, sig[0], &s);
    set_str(dst, s);
    sd_bus_message_exit_container(m);
}

static int read_metadata(sd_bus_message *m, Meta *out) {
    int r = sd_bus_message_enter_container(m, 'v', "a{sv}");
    if (r < 0) return r;
    if ((r = sd_bus_message_enter_container(m, 'a', "{sv}")) < 0) return r;
    while ((r = sd_bus_message_enter_container(m, 'e', "sv")) > 0) {
        const char *key = NULL, *sig = NULL;
        char type;
        if ((r = sd_bus_message_read(m, "s", &key)) < 0) return r;
        if ((r = sd_bus_message_peek_type(m, &type, &sig)) < 0) return r;
        bool str = sig && (!strcmp(sig, "s") || !strcmp(sig, "o"));
        if (str && !strcmp(key, "xesam:title")) read_text(m, sig, &out->title);
        else if (str && !strcmp(key, "xesam:album")) read_text(m, sig, &out->album);
        else if (str && !strcmp(key, "xesam:url")) read_text(m, sig, &out->url);
        else if (str && !strcmp(key, "xesam:asText")) read_text(m, sig, &out->text);
        else if (str && !strcmp(key, "mpris:artUrl")) read_text(m, sig, &out->cover);
        else if (str && !strcmp(key, "mpris:trackid")) read_text(m, sig, &out->track_path);
        else if (sig && !strcmp(key, "mpris:length")) out->length_us = read_number(m, sig);
        else if (sig && !strcmp(key, "kde:pid")) out->browser_pid = (int)read_number(m, sig);
        else if (!strcmp(key, "xesam:artist") && str) {
            read_text(m, sig, &out->artist);
        } else if (!strcmp(key, "xesam:artist") && sig && !strcmp(sig, "as")) {
            Buf j = {0};
            if ((r = sd_bus_message_enter_container(m, 'v', "as")) < 0) return r;
            if ((r = read_string_list(m, &j, &out->artist)) < 0) {
                free(j.s);
                return r;
            }
            free(out->artists_json);
            out->artists_json = j.s;
            sd_bus_message_exit_container(m);
        } else if ((r = sd_bus_message_skip(m, "v")) < 0) return r;
        if ((r = sd_bus_message_exit_container(m)) < 0) return r;
    }
    sd_bus_message_exit_container(m);
    return sd_bus_message_exit_container(m);
}

static bool take(char **dst, char **src) {
    if (!*src) set_str(src, "");
    bool changed = !*dst || strcmp(*dst, *src) != 0;
    free(*dst);
    *dst = *src;
    *src = NULL;
    return changed;
}

static void command_progress(uint64_t now);

static int on_props(sd_bus_message *m, void *userdata, sd_bus_error *err) {
    (void)err;
    Player *p = userdata;
    uint64_t now = monotonic_ms();
    p->props_call = sd_bus_slot_unref(p->props_call);
    p->props_due_ms = now + (p == g_current && p->status == PLAYING ? 1000 : 5000);

    Meta meta = {0};
    Status status = STOPPED;
    int64_t pos = -1;
    bool can_seek = true, ok = !sd_bus_message_is_method_error(m, NULL);
    if (ok && sd_bus_message_enter_container(m, 'a', "{sv}") >= 0) {
        while (ok && sd_bus_message_enter_container(m, 'e', "sv") > 0) {
            const char *key = NULL, *sig = NULL, *s = NULL;
            char type;
            ok = sd_bus_message_read(m, "s", &key) >= 0 && sd_bus_message_peek_type(m, &type, &sig) >= 0;
            if (!ok) break;
            if (!strcmp(key, "PlaybackStatus") && !strcmp(sig, "s")) {
                ok = sd_bus_message_read(m, "v", "s", &s) >= 0;
                if (ok) status = !strcmp(s, "Playing") ? PLAYING : (!strcmp(s, "Paused") ? PAUSED : STOPPED);
            } else if (!strcmp(key, "Position")) {
                pos = read_number(m, sig);
            } else if (!strcmp(key, "CanSeek") && !strcmp(sig, "b")) {
                int b = 1;
                ok = sd_bus_message_read(m, "v", "b", &b) >= 0;
                can_seek = b;
            } else if (!strcmp(key, "Metadata") && !strcmp(sig, "a{sv}")) {
                ok = read_metadata(m, &meta) >= 0;
            } else {
                ok = sd_bus_message_skip(m, "v") >= 0;
            }
            ok = ok && sd_bus_message_exit_container(m) >= 0;
        }
    }
    if (ok) {
        bool was_playing = p->status == PLAYING;
        if (!meta.artists_json) {
            Buf j = {0};
            buf_add(&j, "[", 1);
            if (meta.artist && *meta.artist) buf_json(&j, meta.artist);
            buf_add(&j, "]", 1);
            meta.artists_json = j.s;
        }
        bool song = take(&p->title, &meta.title);
        song |= take(&p->artist, &meta.artist);
        song |= take(&p->album, &meta.album);
        song |= take(&p->url, &meta.url);
        bool other = take(&p->cover, &meta.cover) | take(&p->artists_json, &meta.artists_json);
        other |= p->length_us != meta.length_us;
        take(&p->track_path, &meta.track_path);
        take(&p->text, &meta.text);
        p->length_us = meta.length_us;
        p->browser_pid = meta.browser_pid;
        p->can_seek = can_seek;
        bool state = p->status != status || !p->loaded;
        if (state && status != PLAYING && was_playing) {
            p->anchor_us = position_now(p, now); /* freeze; the reading below corrects it */
            p->anchor_ms = now;
        }
        if (state && status == PLAYING) {
            p->playing_since_ms = now;
            p->anchor_ms = now;
            p->has_raw = false;
        }
        p->status = status;
        p->loaded = true;
        if (song) {
            p->has_raw = false;
            p->seek_hold_ms = 0;
        }
        if (pos >= 0) on_position(p, pos, now);
        if ((song || state) && status == PLAYING) start_burst(p, now);
        if ((song || other || state) && p == g_current) g_dirty = true;
    }
    free(meta.title); free(meta.artist); free(meta.album); free(meta.cover);
    free(meta.url); free(meta.track_path); free(meta.text); free(meta.artists_json);

    if (p->props_again) {
        p->props_again = false;
        request_props(p);
    }
    command_progress(now);
    return 0;
}

static void request_props(Player *p) {
    if (p->props_call) {
        p->props_again = true;
        return;
    }
    sd_bus_message *m = NULL;
    if (sd_bus_message_new_method_call(g_bus, &m, p->name, MPRIS_PATH, "org.freedesktop.DBus.Properties", "GetAll") >= 0) {
        sd_bus_message_append(m, "s", MPRIS_PLAYER);
        sd_bus_message_set_auto_start(m, 0);
        sd_bus_call_async(g_bus, &p->props_call, m, on_props, p, CALL_TIMEOUT_US);
    }
    sd_bus_message_unref(m);
    p->props_due_ms = monotonic_ms() + 5000; /* sooner for the current player, see main() */
}

static int on_position_reply(sd_bus_message *m, void *userdata, sd_bus_error *err) {
    (void)err;
    Player *p = userdata;
    p->pos_call = sd_bus_slot_unref(p->pos_call);
    const char *sig = NULL;
    char type;
    if (!sd_bus_message_is_method_error(m, NULL) && sd_bus_message_peek_type(m, &type, &sig) > 0 && type == 'v')
        on_position(p, read_number(m, sig), monotonic_ms());
    return 0;
}

static void request_position(Player *p) {
    if (p->pos_call) return;
    sd_bus_message *m = NULL;
    if (sd_bus_message_new_method_call(g_bus, &m, p->name, MPRIS_PATH, "org.freedesktop.DBus.Properties", "Get") >= 0) {
        sd_bus_message_append(m, "ss", MPRIS_PLAYER, "Position");
        sd_bus_message_set_auto_start(m, 0);
        sd_bus_call_async(g_bus, &p->pos_call, m, on_position_reply, p, CALL_TIMEOUT_US);
    }
    sd_bus_message_unref(m);
}

/* ---- Who is on the bus ------------------------------------------------------------------------ */

static bool is_player_name(const char *name) {
    return !strncmp(name, MPRIS ".", PREFIX_LEN) && strcmp(name + PREFIX_LEN, "playerctld") != 0;
}

static Player *find_player(const char *name) {
    for (Player *p = g_players; p; p = p->next)
        if (!strcmp(p->name, name)) return p;
    return NULL;
}

static void add_player(const char *name, const char *owner) {
    Player *p = find_player(name);
    if (!p) {
        p = calloc(1, sizeof(*p));
        if (!p) abort();
        set_str(&p->name, name);
        p->next = g_players;
        g_players = p;
    }
    set_str(&p->owner, owner);
    request_props(p);
}

static void command_lost(void);

static void remove_player(const char *name) {
    for (Player **pp = &g_players; *pp; pp = &(*pp)->next) {
        Player *p = *pp;
        if (strcmp(p->name, name)) continue;
        *pp = p->next;
        if (g_current == p) g_current = NULL;
        if (g_cmd.player == p) command_lost();
        sd_bus_slot_unref(p->props_call);
        sd_bus_slot_unref(p->pos_call);
        free(p->name); free(p->owner); free(p->title); free(p->artist); free(p->album); free(p->cover);
        free(p->url); free(p->track_path); free(p->text); free(p->artists_json);
        free(p);
        return;
    }
}

static int on_owner_changed(sd_bus_message *m, void *userdata, sd_bus_error *err) {
    (void)userdata; (void)err;
    const char *name, *old, *owner;
    if (sd_bus_message_read(m, "sss", &name, &old, &owner) < 0 || !is_player_name(name)) return 0;
    if (*owner) add_player(name, owner);
    else remove_player(name);
    return 0;
}

static int on_props_changed(sd_bus_message *m, void *userdata, sd_bus_error *err) {
    (void)userdata; (void)err;
    const char *sender = sd_bus_message_get_sender(m);
    for (Player *p = g_players; p && sender; p = p->next)
        if (p->owner && !strcmp(p->owner, sender)) request_props(p);
    return 0;
}

static int on_seeked(sd_bus_message *m, void *userdata, sd_bus_error *err) {
    (void)userdata; (void)err;
    const char *sender = sd_bus_message_get_sender(m);
    int64_t pos = 0;
    if (!sender || sd_bus_message_read(m, "x", &pos) < 0) return 0;
    uint64_t now = monotonic_ms();
    for (Player *p = g_players; p; p = p->next) {
        if (!p->owner || strcmp(p->owner, sender)) continue;
        set_anchor(p, pos, now);
        p->last_raw_us = pos;
        p->last_raw_ms = now;
        p->seek_hold_ms = now + 1200;
        start_burst(p, now);
    }
    return 0;
}

/* Place in the user's list of preferred players; a large number when it is not there. */
static int preference(const Player *p) {
    const char *name = p->name + PREFIX_LEN;
    const char *inst = strstr(name, ".instance");
    size_t nlen = inst ? (size_t)(inst - name) : strlen(name);
    int i = 0;
    for (const char *s = g_prefer; *s; i++) {
        while (*s == ' ' || *s == ',') s++;
        size_t n = strcspn(s, ",");
        size_t t = n;
        while (t > 0 && s[t - 1] == ' ') t--;
        if (t && t == nlen && !strncasecmp(s, name, t)) return i;
        s += n;
    }
    return 1000;
}

static bool is_browser(const Player *p) {
    static const char *const names[] = { "brave", "chrom", "firefox", "plasma-browser-integration", "vivaldi",
                                         "opera", "edge", "msedge", "librewolf", "zen", "waterfox", "floorp", NULL };
    for (int i = 0; names[i]; i++)
        if (!strncasecmp(p->name + PREFIX_LEN, names[i], strlen(names[i]))) return true;
    return false;
}

/* Is this a song? Videos and reels in a browser have no album, so they are left alone unless the
 * user asked for that player. */
static bool is_music(const Player *p) {
    if (!p->loaded || p->status == STOPPED || !*p->title || !*p->artist) return false;
    if (is_browser(p) && !*p->album && preference(p) == 1000) return false;
    /* The browser and Plasma's browser integration announce the same tab: keep the latter. */
    const char *inst = strstr(p->name, ".instance");
    if (inst && is_browser(p)) {
        int pid = atoi(inst + 9);
        for (const Player *q = g_players; q; q = q->next)
            if (q != p && pid > 0 && q->browser_pid == pid && q->loaded && q->status != STOPPED && *q->title) return false;
    }
    return true;
}

static bool better(const Player *a, const Player *b) {
    if (!b) return true;
    if (a->status != b->status) return a->status > b->status; /* playing beats paused */
    int pa = preference(a), pb = preference(b);
    if (pa != pb) return pa < pb;
    if (a == g_current || b == g_current) return a == g_current;  /* stay where we are */
    return a->playing_since_ms > b->playing_since_ms;
}

static bool g_showing = false; /* the widget was last told about a song */

static void choose_player(uint64_t now) {
    Player *best = NULL;
    for (Player *p = g_players; p; p = p->next)
        if (is_music(p) && better(p, best)) best = p;
    if (best) {
        g_gone_ms = 0;
    } else if (g_showing) {
        /* Players often look stopped, or are gone, for a moment between two songs. */
        if (!g_gone_ms) g_gone_ms = now;
        if (now - g_gone_ms < 1500) return;
        g_gone_ms = 0;
        g_dirty = true;
    }
    if (best != g_current) {
        g_current = best;
        g_dirty = true;
        if (best && best->status == PLAYING) start_burst(best, now);
    }
}

/* ---- Talking to the widget ----------------------------------------------------------------------- */

static void buf_field(Buf *b, const char *key, const char *value) {
    buf_fmt(b, ",\"%s\":", key);
    buf_json(b, value ? value : "");
}

static uint64_t hash_str(uint64_t h, const char *s) {
    for (; s && *s; s++) h = (h ^ (uint8_t)*s) * 1099511628211ULL;
    return (h ^ 0x1f) * 1099511628211ULL;
}

static void send_tick(uint64_t now) {
    Buf b = {0};
    const Player *p = g_current;
    g_showing = p != NULL;
    if (!p) {
        buf_fmt(&b, "{\"type\":\"tick\",\"id\":\"\"}");
    } else {
        uint64_t h = 14695981039346656037ULL;
        h = hash_str(hash_str(hash_str(hash_str(h, p->title), p->artist), p->album), p->url);
        buf_fmt(&b, "{\"type\":\"tick\",\"id\":\"mpris-%016llx\"", (unsigned long long)h);
        buf_field(&b, "player", p->name);
        buf_fmt(&b, ",\"info\":{\"status\":\"%s\",\"position\":%lld,\"length\":%lld", STATUS_NAME[p->status],
                (long long)position_now(p, now) * 1000, (long long)p->length_us * 1000);
        buf_field(&b, "title", p->title);
        buf_field(&b, "artist", p->artist);
        buf_fmt(&b, ",\"artists\":");
        buf_add(&b, p->artists_json, strlen(p->artists_json));
        buf_field(&b, "album", p->album);
        buf_field(&b, "cover", p->cover);
        buf_field(&b, "url", p->url);
        if (strchr(p->text, '[')) buf_field(&b, "text", p->text); /* synced lyrics from the file's tags */
        buf_fmt(&b, "}}");
    }
    if (!ws_send_text(g_sock, b.s, b.len)) g_stop = 1;
    free(b.s);
}

static void send_result(const char *action, const char *seq, bool ok, const char *error) {
    Buf b = {0};
    buf_fmt(&b, "{\"type\":\"cmd_result\",\"source\":\"mpris\",\"ok\":%s", ok ? "true" : "false");
    buf_field(&b, "action", action);
    buf_field(&b, "seq", seq);
    buf_field(&b, "error", error);
    buf_add(&b, "}", 1);
    if (!ws_send_text(g_sock, b.s, b.len)) g_stop = 1;
    free(b.s);
}

/* Fire and forget: what counts is the state the player reports afterwards. */
static void call_player(Player *p, const char *method) {
    sd_bus_message *m = NULL;
    if (sd_bus_message_new_method_call(g_bus, &m, p->name, MPRIS_PATH, MPRIS_PLAYER, method) >= 0) {
        sd_bus_message_set_expect_reply(m, 0);
        sd_bus_send(g_bus, m, NULL);
    }
    sd_bus_message_unref(m);
}

/* Did Play/Pause work? Some players ignore Play or Pause but do understand PlayPause, so that is
 * tried once before giving up. */
static void command_progress(uint64_t now) {
    PendingCommand *c = &g_cmd;
    if (!c->player) return;
    if (c->player->status == c->want || (c->want == PAUSED && c->player->status == STOPPED)) {
        c->player = NULL;
        send_result(c->action, c->seq, true, "");
    } else if (now >= c->give_up_ms) {
        c->player = NULL;
        g_dirty = true;
        send_result(c->action, c->seq, false, "the player did not react");
    } else if (now >= c->check_ms) {
        if (!c->toggled && now + 1500 >= c->give_up_ms) {
            c->toggled = true;
            call_player(c->player, "PlayPause");
        }
        c->check_ms = now + 250;
        request_props(c->player);
    }
}

static void command_lost(void) {
    g_cmd.player = NULL;
    send_result(g_cmd.action, g_cmd.seq, false, "the player quit");
}

static void seek_player(Player *p, int64_t us, uint64_t now) {
    int64_t from = position_now(p, now);
    if (p->length_us > 0 && us > p->length_us) us = p->length_us;
    if (sd_bus_object_path_is_valid(p->track_path) && strcmp(p->track_path, "/org/mpris/MediaPlayer2/TrackList/NoTrack"))
        sd_bus_call_method_async(g_bus, NULL, p->name, MPRIS_PATH, MPRIS_PLAYER, "SetPosition", NULL, NULL, "ox", p->track_path, us);
    else
        sd_bus_call_method_async(g_bus, NULL, p->name, MPRIS_PATH, MPRIS_PLAYER, "Seek", NULL, NULL, "x", us - from);
    set_anchor(p, us, now);
    p->seek_hold_ms = now + 1200;
    start_burst(p, now);
}

static void handle_command(const char *json) {
    char cmd[16], name[256], seq[24], pos[32];
    uint64_t now = monotonic_ms();
    if (!json_field(json, "cmd", cmd, sizeof(cmd))) return;
    json_field(json, "player", name, sizeof(name));
    json_field(json, "seq", seq, sizeof(seq));
    json_field(json, "posMs", pos, sizeof(pos));
    if (!strcmp(cmd, "sync")) {
        g_dirty = true;
        return;
    }
    /* Always the player the widget shows, never "whichever one is first". */
    Player *p = *name ? find_player(name) : g_current;
    if (!p || !p->loaded) {
        send_result(cmd, seq, false, "the player is gone");
        return;
    }
    if (!strcmp(cmd, "play") || !strcmp(cmd, "pause")) {
        bool play = cmd[1] == 'l';
        g_cmd = (PendingCommand){ .player = p, .want = play ? PLAYING : PAUSED, .check_ms = now + 150, .give_up_ms = now + 2800 };
        snprintf(g_cmd.seq, sizeof(g_cmd.seq), "%s", seq);
        snprintf(g_cmd.action, sizeof(g_cmd.action), "%s", cmd);
        call_player(p, play ? "Play" : "Pause");
        return;
    }
    if (!strcmp(cmd, "next")) call_player(p, "Next");
    else if (!strcmp(cmd, "previous")) call_player(p, "Previous");
    else if (!strcmp(cmd, "seek") && p->can_seek) seek_player(p, strtoll(pos, NULL, 10) * 1000, now);
    else {
        send_result(cmd, seq, false, "not supported by the player");
        g_dirty = true;
        return;
    }
    p->props_due_ms = now + 200;
    send_result(cmd, seq, true, "");
}

/* ---- Main ------------------------------------------------------------------------------------------- */

static int setup_bus(void) {
    int r = sd_bus_open_user(&g_bus);
    if (r < 0) return r;
    const char *const common = "type='signal',path='" MPRIS_PATH "',";
    char rule[512];
    snprintf(rule, sizeof(rule), "%sinterface='org.freedesktop.DBus.Properties',member='PropertiesChanged',arg0='" MPRIS_PLAYER "'", common);
    if ((r = sd_bus_add_match(g_bus, NULL, rule, on_props_changed, NULL)) < 0) return r;
    snprintf(rule, sizeof(rule), "%sinterface='" MPRIS_PLAYER "',member='Seeked'", common);
    if ((r = sd_bus_add_match(g_bus, NULL, rule, on_seeked, NULL)) < 0) return r;
    r = sd_bus_add_match(g_bus, NULL, "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
                         "member='NameOwnerChanged',arg0namespace='" MPRIS "'", on_owner_changed, NULL);
    if (r < 0) return r;

    char **names = NULL;
    if ((r = sd_bus_list_names(g_bus, &names, NULL)) < 0) return r;
    for (char **n = names; n && *n; n++) {
        sd_bus_creds *creds = NULL;
        const char *owner = NULL;
        if (is_player_name(*n) && sd_bus_get_name_creds(g_bus, *n, SD_BUS_CREDS_UNIQUE_NAME, &creds) >= 0
            && sd_bus_creds_get_unique_name(creds, &owner) >= 0)
            add_player(*n, owner);
        sd_bus_creds_unref(creds);
        free(*n);
    }
    free(names);
    return 0;
}

static void sooner(uint64_t *t, uint64_t candidate) {
    if (candidate < *t) *t = candidate;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: %s <ws-url> [players]\n", argv[0]);
        return 1;
    }
    if (argc > 2) g_prefer = argv[2];
    signal(SIGINT, handle_sig);
    signal(SIGTERM, handle_sig);
    signal(SIGPIPE, SIG_IGN);

    char host[128], port[16], path[256];
    if (parse_ws_url(argv[1], host, sizeof(host), port, sizeof(port), path, sizeof(path)) != 0) {
        fprintf(stderr, "Invalid ws:// URL: %s\n", argv[1]);
        return 1;
    }
    g_sock = connect_tcp(host, port, 3000);
    if (g_sock < 0 || !ws_handshake(g_sock, host, port, path)) return 1;
    /* The path of the URL is the key that proves we were started by the widget. */
    Buf hello = {0};
    buf_fmt(&hello, "{\"type\":\"pid\",\"pid\":%d", (int)getpid());
    buf_field(&hello, "key", path + (*path == '/'));
    buf_fmt(&hello, "}");
    if (!ws_send_text(g_sock, hello.s, hello.len)) return 1;
    free(hello.s);

    int r = setup_bus();
    if (r < 0) {
        fprintf(stderr, "D-Bus: %s\n", strerror(-r));
        return 1;
    }
    /* Give the first replies a moment, so the widget does not start with "nothing playing". */
    uint64_t quiet_until = monotonic_ms() + 250;

    while (!g_stop) {
        while ((r = sd_bus_process(g_bus, NULL)) > 0) {}
        if (r < 0) break;

        uint64_t now = monotonic_ms(), wake = now + 5000;
        choose_player(now);
        command_progress(now);
        for (Player *p = g_players; p; p = p->next) {
            /* Signals tell us about changes; the slow refresh is for players that forget to. */
            if (!p->props_call) {
                if (p == g_current && p->props_due_ms > now + 2000) p->props_due_ms = now + 2000;
                if (now >= p->props_due_ms) request_props(p);
                sooner(&wake, p->props_due_ms);
            }
            if (p == g_current && p->status == PLAYING && now < p->burst_until_ms) {
                if (now >= p->pos_due_ms) {
                    request_position(p);
                    p->pos_due_ms = now + 40;
                }
                sooner(&wake, p->pos_due_ms);
            }
        }
        if (g_dirty && (g_current || (now >= quiet_until && !g_gone_ms))) {
            g_dirty = false;
            send_tick(now);
        } else if (g_dirty && now < quiet_until) {
            sooner(&wake, quiet_until);
        }
        if (g_gone_ms) sooner(&wake, g_gone_ms + 1500);
        if (g_cmd.player) sooner(&wake, g_cmd.check_ms);
        sd_bus_flush(g_bus);

        uint64_t bus_us = 0;
        if (sd_bus_get_timeout(g_bus, &bus_us) >= 0 && bus_us != UINT64_MAX) sooner(&wake, bus_us / 1000 + 1);
        struct pollfd fds[2] = {
            { .fd = g_sock, .events = POLLIN },
            { .fd = sd_bus_get_fd(g_bus), .events = (short)sd_bus_get_events(g_bus) },
        };
        now = monotonic_ms();
        if (poll(fds, 2, wake > now ? (int)(wake - now) : 0) < 0 && errno != EINTR) break;
        if (fds[0].revents) {
            char *msg = ws_read(g_sock);
            if (!msg) break; /* the widget is gone */
            handle_command(msg);
            free(msg);
        }
    }
    g_cmd.player = NULL;
    close(g_sock);
    while (g_players) remove_player(g_players->name);
    sd_bus_flush_close_unref(g_bus);
    return g_stop ? 0 : 1;
}
