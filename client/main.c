/*
 * DSH-98 Bridge - Phase 3 Step 3.2
 * Win98 / WinXP thin client (strict ANSI C89, Win32 GUI, GBK/CP936 source).
 *
 * This file is stored as GBK (CP936): every user-visible string is Simplified
 * Chinese and is emitted/consumed byte-for-byte with the bridge core, which
 * speaks GBK at the retro boundary.
 *
 * Hard rules inherited from Phase 3 Step 3.1 (real Windows 98 SE 4.10.2222):
 *   - SetConsoleOutputCP()/SetConsoleCP() must never be called (120 on Win98);
 *     this program is a GUI subsystem binary and needs no console code page.
 *   - CreateThread() must receive a valid DWORD thread-id address, never NULL.
 *   - %COMSPEC% output uses a temp file with a 15000 ms reap timeout.
 *   - Winsock 1.1 only: WSAStartup(MAKEWORD(1, 1), &wsa) + wsock32.lib.
 *   - ANSI C89: no //, no stdint.h/stdbool.h, no long long, no declarations
 *     after statements.
 *
 * Build: build.bat client      -> client\dsh98.exe       (nt_win GUI)
 *        build.bat clienttest  -> build\dsh98_clienttest.exe (console harness
 *                                 compiled from this same file for automation)
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winsock.h>
#include <tlhelp32.h>
#include <commdlg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
#include <limits.h>
#include <stdarg.h>
#include <time.h>
#include <sys/stat.h>
#ifdef DSH98_HEADLESS_TEST
#include <malloc.h>
#endif

/* Icon resource id, kept in sync with client\dsh98.rc. */
#define DSH98_ICON_ID            1

/* ------------------------------------------------------------------ */
/* Constants                                                          */
/* ------------------------------------------------------------------ */
#define DSH98_CLIENT_VERSION     "1.4.0"
#define DSH98_PROTO_VERSION      1
#define DSH98_DEFAULT_PORT       8765
#define DSH98_DEFAULT_UDP_PORT   8081
#define DSH98_DISCOVERY_REQUEST  "DISCOVER_DSH98_HOST"
#define DSH98_DISCOVERY_PREFIX   "DSH98_HOST|"
#define DSH98_CONFIG_NAME        "dsh98_client.ini"
#define DSH98_STAGING_DIR        "share"
#define DSH98_INBOX_DIR          "inbox"
#define DSH98_OUTBOX_DIR         "outbox"
#define DSH98_TOOLBOX_REPORT_MAX 6144
#define DSH98_OUTBOX_MAX_FILES   64
#define DSH98_OUTBOX_MAX_DEPTH   8
#define DSH98_BMP_SOFT_LIMIT     (1800UL * 1024UL)
#define DSH98_BMP_WIN9X_LIMIT    (2UL * 1024UL * 1024UL)
#define DSH98_SHOT_NAME_MAX      80

#define DSH98_LOG_MAX            100
#define DSH98_LOG_LINE           512
#define DSH98_LOG_CHUNK          480
/* v1.3.0: on Win2K/XP the task history ring is doubled (100 -> 200).  The
 * storage ring is always sized for the NT5 maximum; the Win9x branch only
 * displays the newest 100 rows (see task_history_limit()). */
#define DSH98_TASK_MAX           200
#define DSH98_TASK_HISTORY_WIN9X 100
#define DSH98_TASK_HISTORY_NT5   200
#define DSH98_TASK_LINE          140
#define DSH98_TASK_DETAIL_LINE   768
#define DSH98_CHAT_MAX           32768
/* Reply preview/spill thresholds: Win98 keeps the frozen 3,000-byte contract,
 * Win2K/XP lifts it to 16,000 bytes (still spilled to inbox\chat_*.txt). */
#define DSH98_REPLY_SPILL_WIN9X  3000
#define DSH98_REPLY_SPILL_NT5    16000
#define DSH98_REPLY_PREVIEW_MAX  16000
/* EDIT limit: Win9x keeps the predictable 64 KB ceiling; NT5 lifts it to 1 MB. */
#define DSH98_EDIT_LIMIT_WIN9X   0x0000FFFF
#define DSH98_EDIT_LIMIT_NT5     0x00100000
#define DSH98_VIEW_PAGE          16384
#define DSH98_VIEW_MAX_PAGES     1024
#define DSH98_VIEW_MAX_BYTES     (8L * 1024L * 1024L)
#define DSH98_SESSION_FILE_MAX   (8L * 1024L * 1024L)
#define DSH98_ARCHIVE_MAX        30
#define DSH98_ARCHIVE_LINE       200

/* v1.3.0 streaming download: fixed 8 KB receive buffers, 256 KB ranged
 * chunks, and a long per-chunk read timeout (the daemon uses 180 s too). */
#define DSH98_DOWNLOAD_BUF       8192
#define DSH98_DOWNLOAD_CHUNK     262144L
#define DSH98_DOWNLOAD_TIMEOUT_MS 180000
#define DSH98_UPLOAD_BUF         8192
#define DSH98_UPLOAD_CHUNK       262144L
#define DSH98_PUSH_LIMIT_WIN9X   (2UL * 1024UL * 1024UL)
#define DSH98_PUSH_LIMIT_NT5     (25UL * 1024UL * 1024UL)
#define DSH98_DIAG_LOG_MAX_BYTES 6144
#define DSH98_PROC_LIST_MAX      (4L * 1024L)
#define DSH98_PROC_MAX_ROWS      64

#define DSH98_CONNECT_TIMEOUT_MS 5000
#define DSH98_HTTP_TIMEOUT_MS    15000
#define DSH98_CHAT_TIMEOUT_MS    120000
#define DSH98_ARCHIVE_TIMEOUT_MS 60000
#define DSH98_DISCOVERY_WAIT_MS  1500
#define DSH98_PROCESS_WAIT_MS    15000

#define DSH98_MAX_RESPONSE       (17L * 1024L * 1024L)
#define DSH98_MAX_TEXT_READ      (32L * 1024L)
#define DSH98_MAX_LIST_ENTRIES   100
#define DSH98_MAX_CAPS           10

#define DSH98_RESULT_OK          0
#define DSH98_RESULT_ERROR       1
#define DSH98_RESULT_AUTH        2
#define DSH98_RESULT_PAIR        3

#define DSH98_UI_IDLE            0
#define DSH98_UI_CONNECTING      1
#define DSH98_UI_CONNECTED       2
#define DSH98_UI_NEEDS_PAIR      3

/* Worker -> UI thread window-operation request (avoid cross-thread ShowWindow). */
#define DSH98_WM_UI_ACTION       (WM_APP + 3)
#define DSH98_UI_ACTION_MINIMIZE 1
#define DSH98_UI_ACTION_RESTORE  2
#define DSH98_TOOLBOX_MAX_ATTACHMENTS 16

/* ------------------------------------------------------------------ */
/* Small growable byte buffer                                         */
/* ------------------------------------------------------------------ */
typedef struct sbuf {
    char *data;
    size_t len;
    size_t cap;
} sbuf;

/* ------------------------------------------------------------------ */
/* Minimal JSON document model                                        */
/* ------------------------------------------------------------------ */
#define JV_NULL   0
#define JV_BOOL   1
#define JV_NUMBER 2
#define JV_STRING 3
#define JV_ARRAY  4
#define JV_OBJECT 5

typedef struct jval {
    int type;
    int boolean;
    long number;
    char *text;
    struct jval *child;
    struct jval *next;
    char *key;
} jval;

typedef struct jpool {
    char *base;
    size_t used;
    size_t cap;
} jpool;

/* ------------------------------------------------------------------ */
/* HTTP response                                                      */
/* ------------------------------------------------------------------ */
typedef struct http_resp {
    int status;
    sbuf body;
    char sha256[65];
    char crc32[9];
} http_resp;

/* ------------------------------------------------------------------ */
/* Connection context (worker-thread private copy)                    */
/* ------------------------------------------------------------------ */
typedef struct client_conn {
    char host[64];
    int port;
    char token[65];
    char device_id[64];
    char device_name[72];
    char os_name[72];
    char base_dir[MAX_PATH];
    unsigned long last_heartbeat;
    int registered;
} client_conn;

/* ------------------------------------------------------------------ */
/* Shared UI/worker state                                             */
/* ------------------------------------------------------------------ */
typedef struct client_state {
    CRITICAL_SECTION lock;
    HANDLE stop_event;

    char host[64];
    int port;
    int udp_port;
    char token[65];
    char device_id[64];
    char device_name[72];
    char os_name[72];

    int paired;
    int connected;
    int registered;
    int ui_state;
    char status[200];

    char pairing_code[8];
    int pair_request;
    int discover_request;
    int connect_request;
    int disconnect_request;
    int chat_request;
    char chat_text[DSH98_CHAT_MAX];

    /* v1.4.0 Milestone 2: local toolbox mode.  Clicking the 工具箱 button
     * never touches the network; it only arms this state so the next chat
     * input is interpreted as a local menu number (1..8, 0 cancels). */
    int toolbox_armed;
    int toolbox_request;
    int toolbox_choice;

    /* v1.2.0 conversation sessions.  session_id is persisted in the ini so a
     * restart continues the same desktop-side session. */
    char session_id[64];
    char session_title[72];
    int newchat_request;
    int archive_list_request;
    int archive_open_request;
    int archive_activate_request;
    char archive_open_id[64];
    char archive_activate_id[64];

    /* Archive dialog snapshot, filled by the worker and copied by the UI
     * thread before the modal dialog is created. */
    int archive_count;
    char archive_ids[DSH98_ARCHIVE_MAX][64];
    char archive_lines[DSH98_ARCHIVE_MAX][DSH98_ARCHIVE_LINE];
    char archive_open_path[MAX_PATH * 2];

    /* v1.2.0 demo/redaction mode: persisted in dsh98_client.ini and applied
     * only to rendered text, never to the real host/token/device values or
     * to files written on disk. */
    int hide_sensitive;

    unsigned long log_seq;
    char log_ring[DSH98_LOG_MAX][DSH98_LOG_LINE];
    /* 1 when the ring entry ends a logical line (append CRLF after it); 0
     * when it is one segment of a longer text that continues in the next
     * entry (concatenate without a line break). */
    unsigned char log_eol[DSH98_LOG_MAX];

    unsigned long task_seq;
    char task_ring[DSH98_TASK_MAX][DSH98_TASK_LINE];
    /* Full per-task detail for the double-click viewer (task id, capability,
     * full file name, byte count, SHA-256/CRC32).  Indexed by the same ring
     * slot as task_ring. */
    char task_detail_ring[DSH98_TASK_MAX][DSH98_TASK_DETAIL_LINE];

    /* Bumped by the worker thread whenever host/port are published by UDP
     * discovery so the UI thread can mirror the values into the edit boxes. */
    unsigned long endpoint_seq;

    unsigned long tasks_completed;
    unsigned long tasks_failed;
    unsigned long chat_replies;
    /* Pending task count shown in the top status bar.  Updated from /poll,
     * /heartbeat and immediately after every task terminal report. */
    long pending_tasks;
} client_state;

static client_state g_state;

/* ------------------------------------------------------------------ */
/* v1.3.0 runtime OS tier                                             */
/*                                                                    */
/* One binary must run on both Win98 SE/Me and Win2K/XP.  GetVersion() */
/* is a plain Win32 (and Win16-era) API available everywhere: bit 31   */
/* set means a 9x platform, otherwise it is NT.  Only NT major >= 5    */
/* (Windows 2000 5.0 / XP 5.1 / Server 2003 5.2+) is the enhanced tier. */
/* ------------------------------------------------------------------ */
static int g_is_nt_2k_plus = 0;
static char g_os_tier[8] = "win9x";

/* Main window handle used by the worker thread to minimise the client
 * window before a full-screen capture (NULL in the headless test build). */
static HWND g_main_hwnd = NULL;
static HANDLE g_ui_action_event = NULL;

/* outbox\ scan results (GUI worker thread only). */
#ifndef DSH98_HEADLESS_TEST
typedef struct outbox_entry {
    char relative[260];
    char full[MAX_PATH * 2];
    unsigned long size;
    unsigned long size_high;
} outbox_entry;

static outbox_entry g_outbox_entries[DSH98_OUTBOX_MAX_FILES];
static int g_outbox_count = 0;
#endif

/* Process list (proc.list) scratch: the EnumWindows callback fills the main
 * window title for a PID after the ToolHelp32 snapshot enumerated processes. */
typedef struct proc_row {
    DWORD pid;
    char name[48];
    char title[80];
} proc_row;

static proc_row g_proc_rows[DSH98_PROC_MAX_ROWS];
static int g_proc_row_count = 0;

/* ------------------------------------------------------------------ */
/* Multi-threaded C run-time start-up (critical: heap locking)         */
/*                                                                    */
/* The GUI runs the network stack on a worker thread while the UI      */
/* timer keeps calling malloc()/free() for redacted status/log text.   */
/* Watcom's clib3r.lib keeps the allocator lock hooks in the data      */
/* symbols __AccessNHeap / __ReleaseNHeap; mainwnt.c initialises them  */
/* to __NullAccHeapRtn_ (a bare RET) until __InitMultipleThread_ runs. */
/* Without that call the near-heap free list is unprotected, so two    */
/* threads free/coalesce blocks concurrently and eventually corrupt it */
/* (real v1.2.0 crash: write through a trashed "next free block" link  */
/* inside __MemFree, offset 0x0040df55).                               */
/*                                                                    */
/* imthread.obj (inside clib3r.lib) is the start-up record object that */
/* __WinMain's __InitRtns() invokes: it runs __NTThreadInit_ and then  */
/* __InitMultipleThread_, installing the heap / stdio / TDList         */
/* semaphores before any thread exists.  A library member is only      */
/* linked when something references it, so take the address of the     */
/* __imthread (C name _imthread) record here.  The volatile store      */
/* keeps the reference alive in every optimisation level.              */
/* ------------------------------------------------------------------ */
extern unsigned char _imthread;
static const void *volatile g_crt_mt_startup;

/* ------------------------------------------------------------------ */
/* Prototypes                                                         */
/* ------------------------------------------------------------------ */
static int sb_init(sbuf *buffer, size_t capacity);
static void sb_free(sbuf *buffer);
static void sb_reset(sbuf *buffer);
static int sb_reserve(sbuf *buffer, size_t extra);
static int sb_append(sbuf *buffer, const char *text, size_t length);
static int sb_puts(sbuf *buffer, const char *text);
static int sb_putc(sbuf *buffer, char value);
static int sb_printf(sbuf *buffer, const char *format, ...);
static int sb_normalize_crlf(sbuf *buffer, const char *text);

static int jparse(const char *text, size_t length, jpool *pool, jval **result);
static jval *jv_member(jval *object, const char *key);
static const char *jv_string(jval *value);
static const char *jv_member_string(jval *object, const char *key);
static long jv_integer(jval *value);
static long jv_member_int(jval *object, const char *key);
static int jv_bool(jval *value);
static int sb_json_string_len(sbuf *buffer, const char *text, size_t length);
static int sb_json_string(sbuf *buffer, const char *text);

#ifdef DSH98_HEADLESS_TEST
static unsigned long crc32_bytes(const unsigned char *data, size_t length);
#endif
static unsigned long crc32_update(unsigned long state, const unsigned char *data, size_t length);
static unsigned long crc32_finish(unsigned long state);
#ifdef DSH98_HEADLESS_TEST
static void sha256_hex(const unsigned char *data, size_t length, char *out_hex);
#endif
static void hex_encode(const unsigned char *source, size_t length, char *out_hex);
static int hex_decode(const char *hex, unsigned char *out, size_t capacity);

static void str_copy(char *target, size_t size, const char *source);
static void str_format(char *target, size_t size, const char *format, ...);
static void str_trim(char *text);
static int str_ieq(const char *left, const char *right);
static int str_prefix_ieq(const char *value, const char *prefix);
static int str_starts_with(const char *value, const char *prefix);
static void str_lower(char *text);
static int session_id_valid(const char *value);
static void redact_sensitive_to_sbuf(const char *input, sbuf *out);
#ifndef DSH98_HEADLESS_TEST
static void redact_sensitive_text(const char *input, char *output, size_t size);
#endif
static void sanitize_line(char *text);
#ifndef DSH98_HEADLESS_TEST
static int is_six_digits(const char *text);
#endif

static void os_detect(char *name_out, size_t name_size, char *version_out, size_t version_size, char *family_out, size_t family_size);
static void detect_runtime_os(void);
static int runtime_is_nt5(void);
static int reply_spill_limit(void);
#ifndef DSH98_HEADLESS_TEST
static int task_history_limit(void);
#endif
static const char *runtime_mode_text(void);
static unsigned long edit_limit_bytes(void);
static void path_exe_dir(char *out, size_t size);
static void path_join(char *out, size_t size, const char *base, const char *leaf);
static int path_join_checked(char *out, size_t size, const char *base, const char *leaf);
static int dir_ensure(const char *path);
static void ensure_client_directories(void);
static int file_exists(const char *path);
static int safe_rel_path(const char *input, char *out, size_t out_size, int allow_empty, int require_file);
static int safe_inbox_name(const char *name);
static int url_encode_path(const char *text, char *out, size_t out_size);
static int read_file_bytes(const char *path, sbuf *out, size_t max_bytes, int *truncated);
static int write_bytes_chunked(const char *path, const char *data, size_t length);
static int write_reply_file(const char *data, size_t length, char *name_out, size_t name_size);
static int file_sha256_crc32(const char *path, char *sha_out, char *crc_out);
static long bytes_to_mb(unsigned long bytes);
static int disk_space_mb(const char *root, long *free_mb, long *total_mb);

static void state_init(void);
static void state_close(void);
static void state_log_push(const char *line, int end_of_line);
static void state_logf(const char *format, ...);
static void state_task_row(const char *format, ...);
static void state_task_detail_latest(const char *detail);
static void task_build_detail(const char *task_id, const char *kind, jval *payload,
                              const char *result_json, const char *error_text,
                              char *out, size_t out_size);
static size_t gbk_chunk_length(const char *text, size_t length, size_t limit);
static void state_log_text(const char *prefix, const char *text);
static void client_log_chat_reply(const char *prefix, const char *reply);
static int session_file_path(char *out, size_t size, const char *session_id);
static int session_append_turn(const char *session_id, const char *user_text,
                               const char *reply, char *error, size_t error_size);
static int client_record_turn(const char *session_id, const char *title,
                              const char *user_text, const char *reply,
                              char *error, size_t error_size);
#ifndef DSH98_HEADLESS_TEST
static void client_log_user_text(const char *text);
static int chat_inbox_latest(char *path_out, size_t path_size);
static void state_set_status(const char *text);
static void client_status_refresh(void);
static void state_set_ui(int ui_state);
static void state_clear_token(void);
static void state_clear_log(void);
#endif

static int config_load(void);
static int config_save(void);

static void http_resp_init(http_resp *response);
static void http_resp_free(http_resp *response);
static int http_request(const client_conn *conn, const char *method, const char *path,
                        const char *body, size_t body_length, int authenticated,
                        http_resp *response, int timeout_ms);
static int http_request_full(const client_conn *conn, const char *method, const char *path,
                             const char *body, size_t body_length, int authenticated,
                             const char *content_type, const char *extra_headers,
                             http_resp *response, int timeout_ms, int force_content_length);
static int http_upload_chunk(const client_conn *conn, const char *path,
                             const char *data, size_t length,
                             const char *sha_hex, const char *crc_hex,
                             http_resp *response, int timeout_ms,
                             char *error, size_t error_size);
static void http_error_text(const http_resp *response, char *error, size_t error_size);

static int discovery_probe(int udp_port, char *host_out, size_t host_size, int *port_out);

static int client_pair(const client_conn *conn, const char *code, char *device_id,
                       size_t device_id_size, char *token, size_t token_size,
                       char *error, size_t error_size);
static int client_register(const client_conn *conn, char *error, size_t error_size);
static int client_heartbeat(const client_conn *conn, long *pending, char *error, size_t error_size);
static int client_ack(const client_conn *conn, const char *task_id, char *error, size_t error_size);
static int client_report(const client_conn *conn, const char *task_id, const char *status,
                         const char *result_json, const char *error_text,
                         char *error, size_t error_size);
static int client_poll(client_conn *conn, int *processed, char *error, size_t error_size);
static int client_run_task(client_conn *conn, jval *task, char *error, size_t error_size);
static int client_chat(const client_conn *conn, const char *text, sbuf *reply,
                       char *session_id_out, size_t session_id_size,
                       char *title_out, size_t title_size,
                       char *error, size_t error_size);
static int client_chat_full(const client_conn *conn, const char *text,
                            const char *attachments_json, int screenshot_flag,
                            sbuf *reply,
                            char *session_id_out, size_t session_id_size,
                            char *title_out, size_t title_size,
                            char *error, size_t error_size);
static int client_download_file(const client_conn *conn, const char *name, const char *url_path,
                                const char *task_id, int overwrite,
                                const char *expect_sha, const char *expect_crc,
                                long *size_out, char *sha_out, char *crc_out,
                                char *error, size_t error_size);
static void conn_sync_from_state(client_conn *conn);
static void conn_reset(client_conn *conn);
#ifndef DSH98_HEADLESS_TEST
static void client_serve_tick(client_conn *conn);
#endif

static int task_sys_info(sbuf *result);
static int task_diag_snapshot(sbuf *result);
static int task_proc_list(sbuf *result, char *error, size_t error_size);
static int task_diag_logs(sbuf *result, char *error, size_t error_size);
static int task_fs_list(jval *payload, sbuf *result, char *error, size_t error_size);
static int task_fs_read(jval *payload, sbuf *result, char *error, size_t error_size);
static int task_fs_pull(client_conn *conn, const char *task_id, jval *payload,
                        sbuf *result, char *error, size_t error_size);
static int task_file_download(client_conn *conn, const char *task_id, jval *payload,
                              sbuf *result, char *error, size_t error_size);
static int task_screen_capture(client_conn *conn, sbuf *result,
                               char *error, size_t error_size);

#ifndef DSH98_HEADLESS_TEST
static int gui_run(HINSTANCE instance, int show_command);
#endif

#ifdef DSH98_HEADLESS_TEST
static int headless_run(int argc, char *argv[]);
static int run_mb_selftest(void);
#endif

/* ------------------------------------------------------------------ */
/* Byte buffer helpers                                                */
/* ------------------------------------------------------------------ */
int _vsnprintf(char *buffer, unsigned int count, const char *format, va_list args);

static int sb_init(sbuf *buffer, size_t capacity)
{
    if (capacity < 64) {
        capacity = 64;
    }
    buffer->data = (char *)malloc(capacity);
    if (buffer->data == NULL) {
        buffer->len = 0;
        buffer->cap = 0;
        return 0;
    }
    buffer->data[0] = '\0';
    buffer->len = 0;
    buffer->cap = capacity;
    return 1;
}

static void sb_free(sbuf *buffer)
{
    if (buffer->data != NULL) {
        free(buffer->data);
        buffer->data = NULL;
    }
    buffer->len = 0;
    buffer->cap = 0;
}

static void sb_reset(sbuf *buffer)
{
    buffer->len = 0;
    if (buffer->data != NULL) {
        buffer->data[0] = '\0';
    }
}

static int sb_reserve(sbuf *buffer, size_t extra)
{
    size_t needed;
    size_t capacity;
    char *grown;

    if (extra > (size_t)(DSH98_MAX_RESPONSE)) {
        return 0;
    }
    needed = buffer->len + extra + 1;
    if (needed <= buffer->cap) {
        return 1;
    }
    capacity = buffer->cap ? buffer->cap : 128;
    while (capacity < needed) {
        if (capacity > (size_t)(DSH98_MAX_RESPONSE)) {
            return 0;
        }
        capacity *= 2;
    }
    grown = (char *)realloc(buffer->data, capacity);
    if (grown == NULL) {
        return 0;
    }
    buffer->data = grown;
    buffer->cap = capacity;
    return 1;
}

static int sb_append(sbuf *buffer, const char *text, size_t length)
{
    if (length == 0) {
        return 1;
    }
    if (!sb_reserve(buffer, length)) {
        return 0;
    }
    memcpy(buffer->data + buffer->len, text, length);
    buffer->len += length;
    buffer->data[buffer->len] = '\0';
    return 1;
}

static int sb_puts(sbuf *buffer, const char *text)
{
    return sb_append(buffer, text, strlen(text));
}

static int sb_putc(sbuf *buffer, char value)
{
    if (!sb_reserve(buffer, 1)) {
        return 0;
    }
    buffer->data[buffer->len] = value;
    buffer->len++;
    buffer->data[buffer->len] = '\0';
    return 1;
}

static int sb_printf(sbuf *buffer, const char *format, ...)
{
    char temp[2048];
    int written;
    va_list args;

    va_start(args, format);
    written = _vsnprintf(temp, (unsigned int)(sizeof(temp) - 1), format, args);
    va_end(args);
    if (written < 0) {
        temp[0] = '\0';
        written = 0;
    }
    temp[sizeof(temp) - 1] = '\0';
    return sb_append(buffer, temp, strlen(temp));
}

/* Normalise every line ending to CRLF.  Windows 95/98/XP multiline EDIT
 * controls only break lines on \r\n; a bare \n is rendered as a control
 * character, which is exactly why long model replies used to run together.
 * Lone \r and lone \n both become \r\n; already-correct pairs are kept. */
static int sb_normalize_crlf(sbuf *buffer, const char *text)
{
    size_t index;
    char value;

    if (text == NULL) {
        return 1;
    }
    index = 0;
    while (text[index] != '\0') {
        value = text[index];
        if (value == '\r') {
            if (!sb_puts(buffer, "\r\n")) {
                return 0;
            }
            if (text[index + 1] == '\n') {
                index++;
            }
        } else if (value == '\n') {
            if (!sb_puts(buffer, "\r\n")) {
                return 0;
            }
        } else {
            if (!sb_putc(buffer, value)) {
                return 0;
            }
        }
        index++;
    }
    return 1;
}

/* ------------------------------------------------------------------ */
/* Small string helpers                                               */
/* ------------------------------------------------------------------ */
static void str_copy(char *target, size_t size, const char *source)
{
    size_t length;

    if (size == 0) {
        return;
    }
    if (source == NULL) {
        target[0] = '\0';
        return;
    }
    length = strlen(source);
    if (length >= size) {
        length = size - 1;
    }
    memcpy(target, source, length);
    target[length] = '\0';
}

static void str_format(char *target, size_t size, const char *format, ...)
{
    char buffer[1024];
    va_list args;

    if (size == 0) {
        return;
    }
    va_start(args, format);
    _vsnprintf(buffer, (unsigned int)(sizeof(buffer) - 1), format, args);
    va_end(args);
    buffer[sizeof(buffer) - 1] = '\0';
    str_copy(target, size, buffer);
}

static void str_trim(char *text)
{
    size_t length;
    size_t start;

    length = strlen(text);
    start = 0;
    while (start < length && (text[start] == ' ' || text[start] == '\t' ||
                              text[start] == '\r' || text[start] == '\n')) {
        start++;
    }
    while (length > start && (text[length - 1] == ' ' || text[length - 1] == '\t' ||
                              text[length - 1] == '\r' || text[length - 1] == '\n')) {
        length--;
    }
    if (start > 0) {
        memmove(text, text + start, length - start);
    }
    text[length - start] = '\0';
}

static char str_lower_char(char value)
{
    if (value >= 'A' && value <= 'Z') {
        return (char)(value - 'A' + 'a');
    }
    return value;
}

static int str_ieq(const char *left, const char *right)
{
    size_t index;

    index = 0;
    while (left[index] != '\0' && right[index] != '\0') {
        if (str_lower_char(left[index]) != str_lower_char(right[index])) {
            return 0;
        }
        index++;
    }
    return left[index] == '\0' && right[index] == '\0';
}

static int str_prefix_ieq(const char *value, const char *prefix)
{
    size_t index;

    index = 0;
    while (prefix[index] != '\0') {
        if (value[index] == '\0') {
            return 0;
        }
        if (str_lower_char(value[index]) != str_lower_char(prefix[index])) {
            return 0;
        }
        index++;
    }
    return 1;
}

static int str_starts_with(const char *value, const char *prefix)
{
    size_t index;

    index = 0;
    while (prefix[index] != '\0') {
        if (value[index] != prefix[index]) {
            return 0;
        }
        index++;
    }
    return 1;
}

static void str_lower(char *text)
{
    size_t index;

    index = 0;
    while (text[index] != '\0') {
        text[index] = str_lower_char(text[index]);
        index++;
    }
}

/* Session ids come from the bridge and are used as part of a file name, so
 * they are validated in C before any path is built: "sess-" prefix, total
 * length 5..53 and only [A-Za-z0-9_-] after the prefix (same rule as the
 * daemon's ^sess-[A-Za-z0-9_-]{4,48}$). */
static int session_id_valid(const char *value)
{
    size_t length;
    size_t index;
    unsigned char ch;

    if (value == NULL || !str_prefix_ieq(value, "sess-")) {
        return 0;
    }
    length = strlen(value);
    if (length < 5 || length > 53) {
        return 0;
    }
    for (index = 4; index < length; index++) {
        ch = (unsigned char)value[index];
        if ((ch >= (unsigned char)'A' && ch <= (unsigned char)'Z') ||
            (ch >= (unsigned char)'a' && ch <= (unsigned char)'z') ||
            (ch >= (unsigned char)'0' && ch <= (unsigned char)'9') ||
            ch == (unsigned char)'_' || ch == (unsigned char)'-') {
            continue;
        }
        return 0;
    }
    return 1;
}

/* ------------------------------------------------------------------ */
/* v1.2.0 "隐藏敏感信息" redaction (display only; files stay raw)      */
/* ------------------------------------------------------------------ */
static int redact_is_hex(char value)
{
    if (value >= '0' && value <= '9') {
        return 1;
    }
    if (value >= 'a' && value <= 'f') {
        return 1;
    }
    if (value >= 'A' && value <= 'F') {
        return 1;
    }
    return 0;
}

static int redact_is_digit(char value)
{
    return value >= '0' && value <= '9';
}

/* ASCII token character: device ids and literal-match boundaries. */
static int redact_is_word(char value)
{
    if ((value >= '0' && value <= '9') ||
        (value >= 'a' && value <= 'z') ||
        (value >= 'A' && value <= 'Z')) {
        return 1;
    }
    return value == '_' || value == '-';
}

/* A CP936 double-byte pair.  The scanner copies it as one unit so a redaction
 * can never cut a Chinese character in half. */
static int redact_gbk_pair(const char *text, size_t index)
{
    unsigned char lead;
    unsigned char trail;

    lead = (unsigned char)text[index];
    if (lead < 0x81U || lead > 0xFEU) {
        return 0;
    }
    trail = (unsigned char)text[index + 1];
    if (trail < 0x40U || trail > 0xFEU || trail == 0x7FU) {
        return 0;
    }
    return 1;
}

/* 1..3 digits, no sign, value <= 255. */
static int redact_parse_octet(const char *text, size_t index, size_t length,
                              long *value_out, size_t *next_out)
{
    long value;
    size_t count;

    value = 0;
    count = 0;
    while (index + count < length && count < 3 &&
           redact_is_digit(text[index + count])) {
        value = value * 10 + (long)(text[index + count] - '0');
        count++;
    }
    if (count == 0 || value > 255) {
        return 0;
    }
    *value_out = value;
    *next_out = index + count;
    return 1;
}

static int redact_match_ipv4(const char *text, size_t index, size_t length,
                             int prev_single, size_t *match_end)
{
    size_t cursor;
    size_t next;
    long octet;
    int part;

    if (index >= length || !redact_is_digit(text[index])) {
        return 0;
    }
    if (index > 0 && prev_single &&
        (redact_is_digit(text[index - 1]) || text[index - 1] == '.')) {
        return 0;
    }
    cursor = index;
    octet = 0;
    for (part = 0; part < 4; part++) {
        if (!redact_parse_octet(text, cursor, length, &octet, &next)) {
            return 0;
        }
        cursor = next;
        if (part < 3) {
            if (cursor >= length || text[cursor] != '.') {
                return 0;
            }
            cursor++;
        }
    }
    if (cursor < length &&
        (redact_is_digit(text[cursor]) || text[cursor] == '.')) {
        return 0;
    }
    *match_end = cursor;
    return 1;
}

/* Only these three well-known IPv4 literals stay readable in demo mode. */
static int redact_ipv4_exempt(const char *text, size_t start, size_t end)
{
    size_t length;

    length = end - start;
    if (length == 7 && memcmp(text + start, "0.0.0.0", 7) == 0) {
        return 1;
    }
    if (length == 9 && memcmp(text + start, "127.0.0.1", 9) == 0) {
        return 1;
    }
    if (length == 15 && memcmp(text + start, "255.255.255.255", 15) == 0) {
        return 1;
    }
    return 0;
}

static int redact_all_hex(const char *text, size_t length)
{
    size_t index;

    for (index = 0; index < length; index++) {
        if (!redact_is_hex(text[index])) {
            return 0;
        }
    }
    return 1;
}

/* Exact match of the real configured device token, with hex boundaries. */
static int redact_match_known_token(const char *text, size_t index, size_t length,
                                    const char *token, int prev_single,
                                    size_t *match_end)
{
    if (token == NULL || strlen(token) != 64) {
        return 0;
    }
    if (index + 64 > length) {
        return 0;
    }
    if (index > 0 && prev_single && redact_is_hex(text[index - 1])) {
        return 0;
    }
    if (memcmp(text + index, token, 64) != 0) {
        return 0;
    }
    if (index + 64 < length && redact_is_hex(text[index + 64])) {
        return 0;
    }
    *match_end = index + 64;
    return 1;
}

/* Compare [start,end) case-insensitively with a lowercase word. */
static int redact_component_is(const char *text, size_t start, size_t end,
                               const char *word)
{
    size_t word_length;
    size_t index;

    word_length = strlen(word);
    if (end < start || end - start != word_length) {
        return 0;
    }
    for (index = 0; index < word_length; index++) {
        if (str_lower_char(text[start + index]) != word[index]) {
            return 0;
        }
    }
    return 1;
}

/* Recognise a sensitive key at index ("token"/"secret" last component,
 * "authorization" or "bearer"), then the separator/quote run and exactly 64
 * hex.  Returns the value span; the caller keeps the key text verbatim. */
static int redact_match_key_token(const char *text, size_t index, size_t length,
                                  int prev_single, size_t *token_start,
                                  size_t *token_end)
{
    size_t key_end;
    size_t component_start;
    size_t cursor;
    size_t offset;
    char value;
    int is_key_word;

    if (index >= length) {
        return 0;
    }
    if (index > 0 && prev_single && redact_is_word(text[index - 1])) {
        return 0;
    }
    key_end = index;
    while (key_end < length && redact_is_word(text[key_end])) {
        key_end++;
    }
    if (key_end == index) {
        return 0;
    }
    component_start = key_end;
    while (component_start > index) {
        value = text[component_start - 1];
        if (value == '-' || value == '_') {
            break;
        }
        component_start--;
    }
    is_key_word = redact_component_is(text, component_start, key_end, "token") ||
                  redact_component_is(text, component_start, key_end, "secret") ||
                  redact_component_is(text, index, key_end, "authorization") ||
                  redact_component_is(text, index, key_end, "bearer");
    if (!is_key_word) {
        return 0;
    }
    cursor = key_end;
    while (cursor < length && (text[cursor] == ' ' || text[cursor] == '\t')) {
        cursor++;
    }
    if (cursor < length && (text[cursor] == ':' || text[cursor] == '=')) {
        cursor++;
        while (cursor < length && (text[cursor] == ' ' || text[cursor] == '\t')) {
            cursor++;
        }
    }
    if (cursor < length && (text[cursor] == '"' || text[cursor] == '\'')) {
        cursor++;
    }
    if (cursor + 64 > length) {
        return 0;
    }
    for (offset = 0; offset < 64; offset++) {
        if (!redact_is_hex(text[cursor + offset])) {
            return 0;
        }
    }
    if (cursor + 64 < length && redact_is_hex(text[cursor + 64])) {
        return 0;
    }
    *token_start = cursor;
    *token_end = cursor + 64;
    return 1;
}

static int redact_match_users_path(const char *text, size_t index, size_t length,
                                   size_t *match_end)
{
    size_t cursor;

    if (index + 9 > length || !str_prefix_ieq(text + index, "C:\\Users\\")) {
        return 0;
    }
    cursor = index + 9;
    while (cursor < length) {
        if (text[cursor] == '\\') {
            *match_end = cursor + 1;
            return 1;
        }
        if (text[cursor] == '\r' || text[cursor] == '\n') {
            *match_end = cursor;
            return 1;
        }
        if (redact_gbk_pair(text, cursor)) {
            cursor += 2;
        } else {
            cursor++;
        }
    }
    *match_end = length;
    return 1;
}

static int redact_match_dev(const char *text, size_t index, size_t length,
                            int prev_single, size_t *match_end)
{
    size_t cursor;

    if (index + 4 > length || !str_prefix_ieq(text + index, "dev-")) {
        return 0;
    }
    if (index > 0 && prev_single && redact_is_word(text[index - 1])) {
        return 0;
    }
    cursor = index + 4;
    while (cursor < length && redact_is_word(text[cursor])) {
        cursor++;
    }
    if (cursor == index + 4) {
        return 0;
    }
    *match_end = cursor;
    return 1;
}

static int redact_match_literal(const char *text, size_t index, size_t length,
                                const char *literal, int prev_single)
{
    size_t literal_length;
    char previous;
    char next;

    literal_length = strlen(literal);
    if (literal_length == 0 || index + literal_length > length) {
        return 0;
    }
    if (memcmp(text + index, literal, literal_length) != 0) {
        return 0;
    }
    if (index > 0 && prev_single) {
        previous = text[index - 1];
        if (redact_is_word(previous) || previous == '.') {
            return 0;
        }
    }
    if (index + literal_length < length) {
        next = text[index + literal_length];
        if (redact_is_word(next) || next == '.') {
            return 0;
        }
    }
    return 1;
}

/* The configured host is matched unless it is one of the three well-known
 * IPv4 literals that stay readable (a 127.0.0.2 host is redactable). */
static int redact_host_excluded(const char *host)
{
    size_t length;
    size_t match_end;

    if (host == NULL || host[0] == '\0') {
        return 1;
    }
    length = strlen(host);
    if (!redact_match_ipv4(host, 0, length, 0, &match_end)) {
        return 0;
    }
    if (match_end != length) {
        return 0;
    }
    return redact_ipv4_exempt(host, 0, length);
}

static int redact_match_six_digits(const char *text, size_t index, size_t length,
                                   int prev_single, size_t *match_end)
{
    size_t offset;

    if (index + 6 > length) {
        return 0;
    }
    if (index > 0 && prev_single && redact_is_digit(text[index - 1])) {
        return 0;
    }
    for (offset = 0; offset < 6; offset++) {
        if (!redact_is_digit(text[index + offset])) {
            return 0;
        }
    }
    if (index + 6 < length && redact_is_digit(text[index + 6])) {
        return 0;
    }
    *match_end = index + 6;
    return 1;
}

/* Redact GBK text for display only.  Rules are tried left to right at every
 * character boundary: the real device token or a key-qualified 64-hex value,
 * configured host, device name, IPv4 (three literals exempt), C:\Users\<name>\
 * paths, dev- ids, and standalone 6-digit runs.  GBK pairs are copied whole so
 * no replacement can split a double-byte character. */
static void redact_sensitive_to_sbuf(const char *input, sbuf *out)
{
    char host[64];
    char device_name[72];
    char token[65];
    size_t length;
    size_t index;
    size_t match_end;
    size_t token_start;
    size_t token_end;
    int hidden;
    int prev_single;

    if (out == NULL || input == NULL) {
        return;
    }
    hidden = 0;
    host[0] = '\0';
    device_name[0] = '\0';
    token[0] = '\0';
    EnterCriticalSection(&g_state.lock);
    hidden = g_state.hide_sensitive;
    str_copy(host, sizeof(host), g_state.host);
    str_copy(device_name, sizeof(device_name), g_state.device_name);
    str_copy(token, sizeof(token), g_state.token);
    LeaveCriticalSection(&g_state.lock);
    if (!hidden) {
        sb_puts(out, input);
        return;
    }
    if (redact_host_excluded(host)) {
        host[0] = '\0';
    }
    if (strlen(token) != 64 || !redact_all_hex(token, 64)) {
        token[0] = '\0';
    }
    length = strlen(input);
    index = 0;
    prev_single = 0;
    while (index < length) {
        if (redact_gbk_pair(input, index)) {
            sb_append(out, input + index, 2);
            index += 2;
            prev_single = 0;
            continue;
        }
        if (token[0] != '\0' && redact_is_hex(input[index]) &&
            redact_match_known_token(input, index, length, token, prev_single,
                                     &match_end)) {
            sb_puts(out, "****[TOKEN已隐藏]****");
            index = match_end;
            prev_single = 0;
            continue;
        }
        if (redact_match_key_token(input, index, length, prev_single,
                                   &token_start, &token_end)) {
            sb_append(out, input + index, token_start - index);
            sb_puts(out, "****[TOKEN已隐藏]****");
            index = token_end;
            prev_single = 0;
            continue;
        }
        if (host[0] != '\0' &&
            redact_match_literal(input, index, length, host, prev_single)) {
            sb_puts(out, "[IP已隐藏]");
            index += strlen(host);
            prev_single = 0;
            continue;
        }
        if (device_name[0] != '\0' &&
            redact_match_literal(input, index, length, device_name, prev_single)) {
            sb_puts(out, "[设备名已隐藏]");
            index += strlen(device_name);
            prev_single = 0;
            continue;
        }
        if (redact_is_digit(input[index]) &&
            redact_match_ipv4(input, index, length, prev_single, &match_end)) {
            if (redact_ipv4_exempt(input, index, match_end)) {
                sb_append(out, input + index, match_end - index);
            } else {
                sb_puts(out, "***.***.***.***");
            }
            index = match_end;
            prev_single = 0;
            continue;
        }
        if ((input[index] == 'C' || input[index] == 'c') &&
            redact_match_users_path(input, index, length, &match_end)) {
            if (match_end > index && input[match_end - 1] == '\\') {
                sb_puts(out, "C:\\Users\\***\\");
            } else {
                sb_puts(out, "C:\\Users\\***");
            }
            index = match_end;
            prev_single = 0;
            continue;
        }
        if ((input[index] == 'D' || input[index] == 'd') &&
            redact_match_dev(input, index, length, prev_single, &match_end)) {
            sb_puts(out, "dev-****");
            index = match_end;
            prev_single = 0;
            continue;
        }
        if (redact_is_digit(input[index]) &&
            redact_match_six_digits(input, index, length, prev_single, &match_end)) {
            sb_puts(out, "******");
            index = match_end;
            prev_single = 0;
            continue;
        }
        sb_putc(out, input[index]);
        index++;
        prev_single = 1;
    }
}

#ifndef DSH98_HEADLESS_TEST
static void redact_sensitive_text(const char *input, char *output, size_t size)
{
    sbuf buffer;
    size_t length;

    if (output == NULL || size == 0) {
        return;
    }
    output[0] = '\0';
    if (input == NULL) {
        return;
    }
    length = strlen(input);
    if (!sb_init(&buffer, length + 64)) {
        str_copy(output, size, input);
        return;
    }
    redact_sensitive_to_sbuf(input, &buffer);
    str_copy(output, size, buffer.data);
    sb_free(&buffer);
}
#endif /* !DSH98_HEADLESS_TEST */

#ifndef DSH98_HEADLESS_TEST
static int is_six_digits(const char *text)
{
    int index;

    if (text == NULL) {
        return 0;
    }
    index = 0;
    while (text[index] != '\0') {
        if (text[index] < '0' || text[index] > '9') {
            return 0;
        }
        index++;
    }
    return index == 6;
}
#endif

static void sanitize_line(char *text)
{
    size_t index;

    index = 0;
    while (text[index] != '\0') {
        if (text[index] == '\r' || text[index] == '\n' || text[index] == '\t') {
            text[index] = ' ';
        }
        index++;
    }
}

/* ------------------------------------------------------------------ */
/* Hex helpers                                                        */
/* ------------------------------------------------------------------ */
static void hex_encode(const unsigned char *source, size_t length, char *out_hex)
{
    static const char digits[] = "0123456789abcdef";
    size_t index;

    for (index = 0; index < length; index++) {
        out_hex[index * 2] = digits[(source[index] >> 4) & 0x0F];
        out_hex[index * 2 + 1] = digits[source[index] & 0x0F];
    }
    out_hex[length * 2] = '\0';
}

static int hex_value(char value)
{
    if (value >= '0' && value <= '9') {
        return (int)(value - '0');
    }
    if (value >= 'a' && value <= 'f') {
        return (int)(value - 'a') + 10;
    }
    if (value >= 'A' && value <= 'F') {
        return (int)(value - 'A') + 10;
    }
    return -1;
}

static int hex_decode(const char *hex, unsigned char *out, size_t capacity)
{
    size_t length;
    size_t index;
    int high;
    int low;

    length = strlen(hex);
    if (length % 2 != 0 || length / 2 > capacity) {
        return 0;
    }
    for (index = 0; index < length; index += 2) {
        high = hex_value(hex[index]);
        low = hex_value(hex[index + 1]);
        if (high < 0 || low < 0) {
            return 0;
        }
        out[index / 2] = (unsigned char)((high << 4) | low);
    }
    return (int)(length / 2);
}

/* ------------------------------------------------------------------ */
/* CRC32 (IEEE 802.3, zlib compatible)                                */
/* ------------------------------------------------------------------ */
static unsigned long g_crc_table[256];
static int g_crc_ready = 0;

static void crc32_build_table(void)
{
    unsigned long current;
    unsigned int index;
    unsigned int bit;

    for (index = 0; index < 256; index++) {
        current = (unsigned long)index;
        for (bit = 0; bit < 8; bit++) {
            if ((current & 1UL) != 0UL) {
                current = 0xEDB88320UL ^ (current >> 1);
            } else {
                current = current >> 1;
            }
        }
        g_crc_table[index] = current;
    }
    g_crc_ready = 1;
}

static unsigned long crc32_update(unsigned long state, const unsigned char *data, size_t length)
{
    size_t index;

    if (!g_crc_ready) {
        crc32_build_table();
    }
    for (index = 0; index < length; index++) {
        state = g_crc_table[(state ^ (unsigned long)data[index]) & 0xFFUL] ^ (state >> 8);
    }
    return state;
}

static unsigned long crc32_finish(unsigned long state)
{
    return state ^ 0xFFFFFFFFUL;
}

#ifdef DSH98_HEADLESS_TEST
static unsigned long crc32_bytes(const unsigned char *data, size_t length)
{
    if (!g_crc_ready) {
        crc32_build_table();
    }
    return crc32_finish(crc32_update(0xFFFFFFFFUL, data, length));
}
#endif

/* ------------------------------------------------------------------ */
/* SHA-256 (FIPS 180-4), 32-bit unsigned long arithmetic              */
/* ------------------------------------------------------------------ */
typedef struct sha256_ctx {
    unsigned long state[8];
    unsigned long bytes_lo;
    unsigned long bytes_hi;
    unsigned char buffer[64];
    unsigned int used;
} sha256_ctx;

#define SHA256_ROR(value, bits) \
    ((((value) >> (bits)) | ((value) << (32U - (bits)))) & 0xFFFFFFFFUL)

static const unsigned long g_sha256_k[64] = {
    0x428a2f98UL, 0x71374491UL, 0xb5c0fbcfUL, 0xe9b5dba5UL,
    0x3956c25bUL, 0x59f111f1UL, 0x923f82a4UL, 0xab1c5ed5UL,
    0xd807aa98UL, 0x12835b01UL, 0x243185beUL, 0x550c7dc3UL,
    0x72be5d74UL, 0x80deb1feUL, 0x9bdc06a7UL, 0xc19bf174UL,
    0xe49b69c1UL, 0xefbe4786UL, 0x0fc19dc6UL, 0x240ca1ccUL,
    0x2de92c6fUL, 0x4a7484aaUL, 0x5cb0a9dcUL, 0x76f988daUL,
    0x983e5152UL, 0xa831c66dUL, 0xb00327c8UL, 0xbf597fc7UL,
    0xc6e00bf3UL, 0xd5a79147UL, 0x06ca6351UL, 0x14292967UL,
    0x27b70a85UL, 0x2e1b2138UL, 0x4d2c6dfcUL, 0x53380d13UL,
    0x650a7354UL, 0x766a0abbUL, 0x81c2c92eUL, 0x92722c85UL,
    0xa2bfe8a1UL, 0xa81a664bUL, 0xc24b8b70UL, 0xc76c51a3UL,
    0xd192e819UL, 0xd6990624UL, 0xf40e3585UL, 0x106aa070UL,
    0x19a4c116UL, 0x1e376c08UL, 0x2748774cUL, 0x34b0bcb5UL,
    0x391c0cb3UL, 0x4ed8aa4aUL, 0x5b9cca4fUL, 0x682e6ff3UL,
    0x748f82eeUL, 0x78a5636fUL, 0x84c87814UL, 0x8cc70208UL,
    0x90befffaUL, 0xa4506cebUL, 0xbef9a3f7UL, 0xc67178f2UL
};

static unsigned long sha256_sigma0(unsigned long value)
{
    return SHA256_ROR(value, 7) ^ SHA256_ROR(value, 18) ^ (value >> 3);
}

static unsigned long sha256_sigma1(unsigned long value)
{
    return SHA256_ROR(value, 17) ^ SHA256_ROR(value, 19) ^ (value >> 10);
}

static void sha256_block(sha256_ctx *ctx, const unsigned char *block)
{
    unsigned long w[64];
    unsigned long a;
    unsigned long b;
    unsigned long c;
    unsigned long d;
    unsigned long e;
    unsigned long f;
    unsigned long g;
    unsigned long h;
    unsigned long t1;
    unsigned long t2;
    unsigned int index;

    for (index = 0; index < 16; index++) {
        w[index] = ((unsigned long)block[index * 4] << 24) |
                   ((unsigned long)block[index * 4 + 1] << 16) |
                   ((unsigned long)block[index * 4 + 2] << 8) |
                   ((unsigned long)block[index * 4 + 3]);
    }
    for (index = 16; index < 64; index++) {
        w[index] = (sha256_sigma1(w[index - 2]) + w[index - 7] +
                    sha256_sigma0(w[index - 15]) + w[index - 16]) & 0xFFFFFFFFUL;
    }
    a = ctx->state[0];
    b = ctx->state[1];
    c = ctx->state[2];
    d = ctx->state[3];
    e = ctx->state[4];
    f = ctx->state[5];
    g = ctx->state[6];
    h = ctx->state[7];
    for (index = 0; index < 64; index++) {
        t1 = (h + (SHA256_ROR(e, 6) ^ SHA256_ROR(e, 11) ^ SHA256_ROR(e, 25)) +
              ((e & f) ^ ((~e) & g)) + g_sha256_k[index] + w[index]) & 0xFFFFFFFFUL;
        t2 = ((SHA256_ROR(a, 2) ^ SHA256_ROR(a, 13) ^ SHA256_ROR(a, 22)) +
              ((a & b) ^ (a & c) ^ (b & c))) & 0xFFFFFFFFUL;
        h = g;
        g = f;
        f = e;
        e = (d + t1) & 0xFFFFFFFFUL;
        d = c;
        c = b;
        b = a;
        a = (t1 + t2) & 0xFFFFFFFFUL;
    }
    ctx->state[0] = (ctx->state[0] + a) & 0xFFFFFFFFUL;
    ctx->state[1] = (ctx->state[1] + b) & 0xFFFFFFFFUL;
    ctx->state[2] = (ctx->state[2] + c) & 0xFFFFFFFFUL;
    ctx->state[3] = (ctx->state[3] + d) & 0xFFFFFFFFUL;
    ctx->state[4] = (ctx->state[4] + e) & 0xFFFFFFFFUL;
    ctx->state[5] = (ctx->state[5] + f) & 0xFFFFFFFFUL;
    ctx->state[6] = (ctx->state[6] + g) & 0xFFFFFFFFUL;
    ctx->state[7] = (ctx->state[7] + h) & 0xFFFFFFFFUL;
}

static void sha256_init(sha256_ctx *ctx)
{
    ctx->state[0] = 0x6a09e667UL;
    ctx->state[1] = 0xbb67ae85UL;
    ctx->state[2] = 0x3c6ef372UL;
    ctx->state[3] = 0xa54ff53aUL;
    ctx->state[4] = 0x510e527fUL;
    ctx->state[5] = 0x9b05688cUL;
    ctx->state[6] = 0x1f83d9abUL;
    ctx->state[7] = 0x5be0cd19UL;
    ctx->bytes_lo = 0;
    ctx->bytes_hi = 0;
    ctx->used = 0;
}

static void sha256_update(sha256_ctx *ctx, const unsigned char *data, size_t length)
{
    size_t index;
    unsigned long add_lo;

    add_lo = (unsigned long)length;
    ctx->bytes_lo += add_lo;
    if (ctx->bytes_lo < add_lo) {
        ctx->bytes_hi++;
    }
    for (index = 0; index < length; index++) {
        ctx->buffer[ctx->used] = data[index];
        ctx->used++;
        if (ctx->used == 64) {
            sha256_block(ctx, ctx->buffer);
            ctx->used = 0;
        }
    }
}

static void sha256_final(sha256_ctx *ctx, unsigned char *digest)
{
    unsigned long bits_lo;
    unsigned long bits_hi;
    unsigned int index;

    ctx->buffer[ctx->used] = 0x80;
    ctx->used++;
    if (ctx->used > 56) {
        while (ctx->used < 64) {
            ctx->buffer[ctx->used] = 0;
            ctx->used++;
        }
        sha256_block(ctx, ctx->buffer);
        ctx->used = 0;
    }
    while (ctx->used < 56) {
        ctx->buffer[ctx->used] = 0;
        ctx->used++;
    }
    bits_hi = (ctx->bytes_hi << 3) | (ctx->bytes_lo >> 29);
    bits_lo = ctx->bytes_lo << 3;
    ctx->buffer[56] = (unsigned char)((bits_hi >> 24) & 0xFFUL);
    ctx->buffer[57] = (unsigned char)((bits_hi >> 16) & 0xFFUL);
    ctx->buffer[58] = (unsigned char)((bits_hi >> 8) & 0xFFUL);
    ctx->buffer[59] = (unsigned char)(bits_hi & 0xFFUL);
    ctx->buffer[60] = (unsigned char)((bits_lo >> 24) & 0xFFUL);
    ctx->buffer[61] = (unsigned char)((bits_lo >> 16) & 0xFFUL);
    ctx->buffer[62] = (unsigned char)((bits_lo >> 8) & 0xFFUL);
    ctx->buffer[63] = (unsigned char)(bits_lo & 0xFFUL);
    sha256_block(ctx, ctx->buffer);
    for (index = 0; index < 8; index++) {
        digest[index * 4] = (unsigned char)((ctx->state[index] >> 24) & 0xFFUL);
        digest[index * 4 + 1] = (unsigned char)((ctx->state[index] >> 16) & 0xFFUL);
        digest[index * 4 + 2] = (unsigned char)((ctx->state[index] >> 8) & 0xFFUL);
        digest[index * 4 + 3] = (unsigned char)(ctx->state[index] & 0xFFUL);
    }
}

#ifdef DSH98_HEADLESS_TEST
static void sha256_hex(const unsigned char *data, size_t length, char *out_hex)
{
    sha256_ctx ctx;
    unsigned char digest[32];

    sha256_init(&ctx);
    sha256_update(&ctx, data, length);
    sha256_final(&ctx, digest);
    hex_encode(digest, sizeof(digest), out_hex);
}
#endif

/* ------------------------------------------------------------------ */
/* Minimal JSON reader                                                */
/*                                                                    */
/* The bridge speaks JSON for every control plane call.  A tiny        */
/* recursive-descent reader is enough for the well-formed, schema-     */
/* constrained responses the daemon produces and keeps the client      */
/* free of C99 / library dependencies.                                 */
/* ------------------------------------------------------------------ */
typedef struct jparser {
    const char *cursor;
    const char *end;
    jpool *pool;
    int depth;
} jparser;

static void jpool_init(jpool *pool, size_t capacity)
{
    pool->base = (char *)malloc(capacity);
    pool->used = 0;
    pool->cap = pool->base ? capacity : 0;
}

static void jpool_free(jpool *pool)
{
    if (pool->base != NULL) {
        free(pool->base);
        pool->base = NULL;
    }
    pool->used = 0;
    pool->cap = 0;
}

static char *jpool_alloc(jpool *pool, size_t length)
{
    size_t aligned;
    char *slice;

    aligned = (length + 3U) & ~(size_t)3U;
    if (pool->base == NULL || aligned < length || pool->used + aligned > pool->cap) {
        return NULL;
    }
    slice = pool->base + pool->used;
    pool->used += aligned;
    memset(slice, 0, aligned);
    return slice;
}

static void jskip_space(jparser *parser)
{
    while (parser->cursor < parser->end) {
        char value;
        value = *parser->cursor;
        if (value == ' ' || value == '\t' || value == '\r' || value == '\n') {
            parser->cursor++;
            continue;
        }
        break;
    }
}

static int jhex4(const char *text, unsigned int *out)
{
    unsigned int value;
    int index;
    int digit;

    value = 0;
    for (index = 0; index < 4; index++) {
        digit = hex_value(text[index]);
        if (digit < 0) {
            return 0;
        }
        value = (value << 4) | (unsigned int)digit;
    }
    *out = value;
    return 1;
}

static int jparse_string(jparser *parser, char **out)
{
    const char *scan;
    const char *probe;
    char *dest;
    size_t raw_length;
    size_t written;
    char value;

    if (parser->cursor >= parser->end || *parser->cursor != '"') {
        return 0;
    }
    scan = parser->cursor + 1;
    /* First pass: measure the raw literal so the pool slice stays bounded. */
    probe = scan;
    raw_length = 0;
    while (probe < parser->end) {
        if (*probe == '\\') {
            if (probe + 1 >= parser->end) {
                return 0;
            }
            probe += 2;
            raw_length += 2;
            continue;
        }
        if (*probe == '"') {
            break;
        }
        probe++;
        raw_length++;
    }
    if (probe >= parser->end) {
        return 0;
    }
    dest = jpool_alloc(parser->pool, raw_length + 1);
    if (dest == NULL) {
        return 0;
    }
    written = 0;
    while (scan < parser->end) {
        value = *scan;
        scan++;
        if (value == '"') {
            dest[written] = '\0';
            parser->cursor = scan;
            *out = dest;
            return 1;
        }
        if (value == '\\') {
            unsigned int codepoint;
            if (scan >= parser->end) {
                return 0;
            }
            value = *scan;
            scan++;
            switch (value) {
            case '"':
                dest[written] = '"';
                written++;
                break;
            case '\\':
                dest[written] = '\\';
                written++;
                break;
            case '/':
                dest[written] = '/';
                written++;
                break;
            case 'b':
                dest[written] = '\b';
                written++;
                break;
            case 'f':
                dest[written] = '\f';
                written++;
                break;
            case 'n':
                dest[written] = '\n';
                written++;
                break;
            case 'r':
                dest[written] = '\r';
                written++;
                break;
            case 't':
                dest[written] = '\t';
                written++;
                break;
            case 'u':
                if (scan + 4 > parser->end) {
                    return 0;
                }
                if (!jhex4(scan, &codepoint)) {
                    return 0;
                }
                scan += 4;
                /* The bridge serialises with ensure_ascii=false, so \u escapes
                 * only represent ASCII control characters in practice.  Any
                 * non-ASCII code point becomes '?' rather than corrupting the
                 * GBK byte stream. */
                if (codepoint < 0x80U) {
                    dest[written] = (char)codepoint;
                } else {
                    dest[written] = '?';
                }
                written++;
                break;
            default:
                return 0;
            }
            continue;
        }
        if ((unsigned char)value < 0x20U && value != '\t') {
            return 0;
        }
        dest[written] = value;
        written++;
    }
    return 0;
}

static int jparse_value(jparser *parser, jval *out);

static int jparse_object(jparser *parser, jval *out)
{
    jval *last;
    jval *child;
    char *key;

    out->type = JV_OBJECT;
    last = NULL;
    parser->cursor++;
    jskip_space(parser);
    if (parser->cursor < parser->end && *parser->cursor == '}') {
        parser->cursor++;
        return 1;
    }
    for (;;) {
        jskip_space(parser);
        key = NULL;
        if (!jparse_string(parser, &key)) {
            return 0;
        }
        jskip_space(parser);
        if (parser->cursor >= parser->end || *parser->cursor != ':') {
            return 0;
        }
        parser->cursor++;
        jskip_space(parser);
        child = (jval *)jpool_alloc(parser->pool, sizeof(jval));
        if (child == NULL) {
            return 0;
        }
        if (!jparse_value(parser, child)) {
            return 0;
        }
        child->key = key;
        if (last == NULL) {
            out->child = child;
        } else {
            last->next = child;
        }
        last = child;
        jskip_space(parser);
        if (parser->cursor >= parser->end) {
            return 0;
        }
        if (*parser->cursor == ',') {
            parser->cursor++;
            continue;
        }
        if (*parser->cursor == '}') {
            parser->cursor++;
            return 1;
        }
        return 0;
    }
}

static int jparse_array(jparser *parser, jval *out)
{
    jval *last;
    jval *child;

    out->type = JV_ARRAY;
    last = NULL;
    parser->cursor++;
    jskip_space(parser);
    if (parser->cursor < parser->end && *parser->cursor == ']') {
        parser->cursor++;
        return 1;
    }
    for (;;) {
        jskip_space(parser);
        child = (jval *)jpool_alloc(parser->pool, sizeof(jval));
        if (child == NULL) {
            return 0;
        }
        if (!jparse_value(parser, child)) {
            return 0;
        }
        if (last == NULL) {
            out->child = child;
        } else {
            last->next = child;
        }
        last = child;
        jskip_space(parser);
        if (parser->cursor >= parser->end) {
            return 0;
        }
        if (*parser->cursor == ',') {
            parser->cursor++;
            continue;
        }
        if (*parser->cursor == ']') {
            parser->cursor++;
            return 1;
        }
        return 0;
    }
}

static int jparse_number(jparser *parser, jval *out)
{
    char text[64];
    size_t used;
    int seen_digit;

    used = 0;
    seen_digit = 0;
    if (parser->cursor < parser->end &&
        (*parser->cursor == '-' || *parser->cursor == '+')) {
        text[used] = *parser->cursor;
        used++;
        parser->cursor++;
    }
    while (parser->cursor < parser->end && used + 1 < sizeof(text)) {
        char value;
        value = *parser->cursor;
        if ((value >= '0' && value <= '9')) {
            seen_digit = 1;
        } else if (value != '.' && value != 'e' && value != 'E' &&
                   value != '+' && value != '-') {
            break;
        }
        text[used] = value;
        used++;
        parser->cursor++;
    }
    if (!seen_digit) {
        return 0;
    }
    text[used] = '\0';
    out->type = JV_NUMBER;
    out->number = strtol(text, NULL, 10);
    return 1;
}

static int jparse_value(jparser *parser, jval *out)
{
    char value;

    if (parser->depth > 24) {
        return 0;
    }
    jskip_space(parser);
    if (parser->cursor >= parser->end) {
        return 0;
    }
    value = *parser->cursor;
    parser->depth++;
    switch (value) {
    case '{':
        if (!jparse_object(parser, out)) {
            parser->depth--;
            return 0;
        }
        break;
    case '[':
        if (!jparse_array(parser, out)) {
            parser->depth--;
            return 0;
        }
        break;
    case '"':
        out->type = JV_STRING;
        if (!jparse_string(parser, &out->text)) {
            parser->depth--;
            return 0;
        }
        break;
    case 't':
        if (parser->end - parser->cursor < 4 || strncmp(parser->cursor, "true", 4) != 0) {
            parser->depth--;
            return 0;
        }
        parser->cursor += 4;
        out->type = JV_BOOL;
        out->boolean = 1;
        break;
    case 'f':
        if (parser->end - parser->cursor < 5 || strncmp(parser->cursor, "false", 5) != 0) {
            parser->depth--;
            return 0;
        }
        parser->cursor += 5;
        out->type = JV_BOOL;
        out->boolean = 0;
        break;
    case 'n':
        if (parser->end - parser->cursor < 4 || strncmp(parser->cursor, "null", 4) != 0) {
            parser->depth--;
            return 0;
        }
        parser->cursor += 4;
        out->type = JV_NULL;
        break;
    default:
        if (!jparse_number(parser, out)) {
            parser->depth--;
            return 0;
        }
        break;
    }
    parser->depth--;
    return 1;
}

static int jparse(const char *text, size_t length, jpool *pool, jval **result)
{
    jparser parser;
    jval *root;

    if (text == NULL || length == 0) {
        return 0;
    }
    jpool_init(pool, length * 4 + 2048);
    if (pool->base == NULL) {
        return 0;
    }
    root = (jval *)jpool_alloc(pool, sizeof(jval));
    if (root == NULL) {
        jpool_free(pool);
        return 0;
    }
    parser.cursor = text;
    parser.end = text + length;
    parser.pool = pool;
    parser.depth = 0;
    if (!jparse_value(&parser, root)) {
        jpool_free(pool);
        return 0;
    }
    jskip_space(&parser);
    if (parser.cursor != parser.end) {
        jpool_free(pool);
        return 0;
    }
    *result = root;
    return 1;
}

static jval *jv_member(jval *object, const char *key)
{
    jval *item;

    if (object == NULL || object->type != JV_OBJECT) {
        return NULL;
    }
    item = object->child;
    while (item != NULL) {
        if (item->key != NULL && strcmp(item->key, key) == 0) {
            return item;
        }
        item = item->next;
    }
    return NULL;
}

static const char *jv_string(jval *value)
{
    if (value == NULL || value->type != JV_STRING || value->text == NULL) {
        return "";
    }
    return value->text;
}

static const char *jv_member_string(jval *object, const char *key)
{
    return jv_string(jv_member(object, key));
}

static long jv_integer(jval *value)
{
    if (value == NULL) {
        return 0;
    }
    if (value->type == JV_NUMBER) {
        return value->number;
    }
    if (value->type == JV_BOOL) {
        return value->boolean ? 1 : 0;
    }
    return 0;
}

static long jv_member_int(jval *object, const char *key)
{
    return jv_integer(jv_member(object, key));
}

static int jv_bool(jval *value)
{
    if (value == NULL) {
        return 0;
    }
    if (value->type == JV_BOOL) {
        return value->boolean;
    }
    if (value->type == JV_NUMBER) {
        return value->number != 0;
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* Minimal JSON writer                                                */
/* ------------------------------------------------------------------ */
static int sb_json_string_len(sbuf *buffer, const char *text, size_t length)
{
    size_t index;
    char escaped[8];

    if (!sb_putc(buffer, '"')) {
        return 0;
    }
    for (index = 0; index < length; index++) {
        unsigned char value;
        value = (unsigned char)text[index];
        if (value == '"' || value == '\\') {
            if (!sb_putc(buffer, '\\') || !sb_putc(buffer, (char)value)) {
                return 0;
            }
            continue;
        }
        if (value == '\n') {
            if (!sb_puts(buffer, "\\n")) {
                return 0;
            }
            continue;
        }
        if (value == '\r') {
            if (!sb_puts(buffer, "\\r")) {
                return 0;
            }
            continue;
        }
        if (value == '\t') {
            if (!sb_puts(buffer, "\\t")) {
                return 0;
            }
            continue;
        }
        if (value < 0x20U) {
            sprintf(escaped, "\\u%04x", (unsigned int)value);
            if (!sb_puts(buffer, escaped)) {
                return 0;
            }
            continue;
        }
        if (!sb_putc(buffer, (char)value)) {
            return 0;
        }
    }
    return sb_putc(buffer, '"');
}

static int sb_json_string(sbuf *buffer, const char *text)
{
    return sb_json_string_len(buffer, text, strlen(text));
}

/* ------------------------------------------------------------------ */
/* Platform detection                                                 */
/* ------------------------------------------------------------------ */
static void os_detect(char *name_out, size_t name_size, char *version_out, size_t version_size,
                      char *family_out, size_t family_size)
{
    OSVERSIONINFOA info;
    DWORD version;
    DWORD major;
    DWORD minor;
    DWORD build;
    char version_text[32];

    major = 0;
    minor = 0;
    build = 0;
    version_text[0] = '\0';
    str_copy(family_out, family_size, "unknown");
    ZeroMemory(&info, sizeof(info));
    info.dwOSVersionInfoSize = sizeof(info);
    if (GetVersionExA(&info) == FALSE) {
        version = GetVersion();
        major = version & 0xFFUL;
        minor = (version >> 8) & 0xFFUL;
        build = (version >> 16) & 0xFFFFUL;
        str_copy(name_out, name_size, "Windows");
        sprintf(version_text, "%lu.%lu.%lu", (unsigned long)major, (unsigned long)minor,
                (unsigned long)build);
        str_copy(version_out, version_size, version_text);
        return;
    }
    major = info.dwMajorVersion;
    minor = info.dwMinorVersion;
    /* On WIN_98_9X the high word of dwBuildNumber carries the major version;
     * only the low 16 bits are the real build number (e.g. 2222). */
    build = (DWORD)LOWORD(info.dwBuildNumber);
    if (info.dwPlatformId == VER_PLATFORM_WIN32_WINDOWS) {
        str_copy(family_out, family_size, "win9x");
        if (minor >= 90UL) {
            str_copy(name_out, name_size, "Windows Me");
        } else if (minor >= 10UL) {
            str_copy(name_out, name_size, "Windows 98");
        } else {
            str_copy(name_out, name_size, "Windows 95");
        }
    } else {
        str_copy(family_out, family_size, "winnt");
        if (major >= 6UL) {
            str_copy(name_out, name_size, "Windows Vista");
        } else if (major >= 5UL) {
            /* NT 5.0 = Windows 2000, 5.1 = XP, 5.2 = Server 2003. */
            if (minor == 0UL) {
                str_copy(name_out, name_size, "Windows 2000");
            } else {
                str_copy(name_out, name_size, "Windows XP");
            }
        } else {
            str_copy(name_out, name_size, "Windows NT");
        }
    }
    sprintf(version_text, "%lu.%lu.%lu", (unsigned long)major, (unsigned long)minor,
            (unsigned long)build);
    str_copy(version_out, version_size, version_text);
}

/* Lightweight run-time OS probe used by the single-binary adaptive paths.
 * GetVersion() is available on every Win32 generation (including Win95), so
 * this never imports an NT-only API.  Bit 31 of the return value is set on
 * Win9x; on NT the low byte is the major version.  NT 5.0 (Win2K) and 5.1/5.2
 * (XP / Server 2003) select the enhanced tier; everything else stays on the
 * strict Win98 fallback branch. */
static void detect_runtime_os(void)
{
    DWORD version;
    DWORD major;

    version = GetVersion();
    major = version & 0xFFUL;
    if ((version & 0x80000000UL) == 0UL && major >= 5UL) {
        g_is_nt_2k_plus = 1;
        str_copy(g_os_tier, sizeof(g_os_tier), "nt5");
    } else {
        g_is_nt_2k_plus = 0;
        str_copy(g_os_tier, sizeof(g_os_tier), "win9x");
    }
}

static int runtime_is_nt5(void)
{
    return g_is_nt_2k_plus;
}

static int reply_spill_limit(void)
{
    return g_is_nt_2k_plus ? DSH98_REPLY_SPILL_NT5 : DSH98_REPLY_SPILL_WIN9X;
}

#ifndef DSH98_HEADLESS_TEST
static int task_history_limit(void)
{
    return g_is_nt_2k_plus ? DSH98_TASK_HISTORY_NT5 : DSH98_TASK_HISTORY_WIN9X;
}
#endif

static const char *runtime_mode_text(void)
{
    return g_is_nt_2k_plus ? "Win2K/XP 增强模式" : "Win98/9x 保底模式";
}

static unsigned long edit_limit_bytes(void)
{
    return g_is_nt_2k_plus ? (unsigned long)DSH98_EDIT_LIMIT_NT5
                           : (unsigned long)DSH98_EDIT_LIMIT_WIN9X;
}

/* ------------------------------------------------------------------ */
/* Paths / directories / files                                        */
/* ------------------------------------------------------------------ */
static void path_exe_dir(char *out, size_t size)
{
    char module[MAX_PATH];
    long index;

    out[0] = '\0';
    if (GetModuleFileNameA(NULL, module, (DWORD)sizeof(module)) == 0) {
        return;
    }
    module[sizeof(module) - 1] = '\0';
    index = (long)strlen(module) - 1;
    while (index >= 0) {
        if (module[index] == '\\' || module[index] == '/') {
            module[index] = '\0';
            break;
        }
        index--;
    }
    str_copy(out, size, module);
}

static void path_join(char *out, size_t size, const char *base, const char *leaf)
{
    size_t base_length;

    out[0] = '\0';
    base_length = strlen(base);
    if (base_length == 0) {
        str_copy(out, size, leaf);
        return;
    }
    if (base_length + strlen(leaf) + 2 > size) {
        str_copy(out, size, leaf);
        return;
    }
    str_copy(out, size, base);
    if (out[base_length - 1] != '\\' && out[base_length - 1] != '/') {
        out[base_length] = '\\';
        out[base_length + 1] = '\0';
    }
    str_copy(out + strlen(out), size - strlen(out), leaf);
}

static int path_join_checked(char *out, size_t size, const char *base, const char *leaf)
{
    size_t needed;

    needed = strlen(base) + strlen(leaf) + 2;
    if (needed > size) {
        if (size > 0) {
            out[0] = '\0';
        }
        return 0;
    }
    path_join(out, size, base, leaf);
    return out[0] != '\0';
}

/* Canonical spelling used to de-duplicate tool-box scan directories.
 * GetTempPathA may return a short 8.3 path such as C:\DOCUME~1 while the
 * other candidates use C:\Documents and Settings.  GetLongPathNameA is
 * resolved dynamically so the single binary still loads on Windows 98
 * builds that do not export it; if resolution/canonicalisation fails we
 * keep the original spelling and only normalise separators/trailing
 * backslashes.  Comparison remains case-insensitive at the caller. */
typedef DWORD (WINAPI *dsh98_get_long_path_name_fn)(LPCSTR, LPSTR, DWORD);

static void path_canonical_existing(const char *path, char *out, size_t out_size)
{
    HMODULE module;
    dsh98_get_long_path_name_fn get_long_path;
    char long_path[MAX_PATH * 2];
    DWORD length;
    size_t used;
    size_t index;

    str_copy(out, out_size, path);
    module = GetModuleHandleA("kernel32.dll");
    get_long_path = NULL;
    if (module != NULL) {
        get_long_path = (dsh98_get_long_path_name_fn)(void *)GetProcAddress(
            module, "GetLongPathNameA");
    }
    if (get_long_path != NULL) {
        length = get_long_path(path, long_path, (DWORD)sizeof(long_path));
        if (length > 0 && length < (DWORD)sizeof(long_path)) {
            long_path[length] = '\0';
            str_copy(out, out_size, long_path);
        }
    }
    used = strlen(out);
    for (index = 0; index < used; index++) {
        if (out[index] == '/') {
            out[index] = '\\';
        }
    }
    while (used > 3 && out[used - 1] == '\\') {
        out[used - 1] = '\0';
        used--;
    }
}

/* Gate 2 XP finding: DN_STARTED is not a health predicate.  Normal platform
 * devices such as the programmable interrupt controller, system timer, DMA
 * controller, speaker, motherboard resources and HPET can report Problem=0
 * without DN_STARTED.  Only a non-zero Configuration Manager problem code is
 * an actual PnP anomaly; status remains in the signature for diagnostic
 * clarity and deterministic unit coverage of the false-positive case. */
static int pnp_problem_is_anomaly(unsigned long status, unsigned long problem)
{
    (void)status;
    return problem != 0UL;
}

static int dir_ensure(const char *path)
{
    DWORD attributes;
    DWORD error;

    if (path == NULL || path[0] == '\0') {
        return 0;
    }
    attributes = GetFileAttributesA(path);
    if (attributes != 0xFFFFFFFFUL) {
        return (attributes & FILE_ATTRIBUTE_DIRECTORY) != 0;
    }
    if (CreateDirectoryA(path, NULL)) {
        return 1;
    }
    error = GetLastError();
    return error == ERROR_ALREADY_EXISTS;
}

static void ensure_client_directories(void)
{
    char base[MAX_PATH];
    char directory[MAX_PATH * 2];

    path_exe_dir(base, sizeof(base));
    if (base[0] == '\0') {
        return;
    }
    path_join(directory, sizeof(directory), base, DSH98_STAGING_DIR);
    dir_ensure(directory);
    path_join(directory, sizeof(directory), base, DSH98_INBOX_DIR);
    dir_ensure(directory);
    path_join(directory, sizeof(directory), base, DSH98_OUTBOX_DIR);
    dir_ensure(directory);
}

static int file_exists(const char *path)
{
    if (path == NULL || path[0] == '\0') {
        return 0;
    }
    return GetFileAttributesA(path) != 0xFFFFFFFFUL;
}

static int is_reserved_name(const char *component)
{
    static const char *const reserved[] = {
        "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
    };
    char stem[32];
    size_t index;
    size_t used;

    used = 0;
    index = 0;
    while (component[index] != '\0' && component[index] != '.') {
        if (used + 1 < sizeof(stem)) {
            stem[used] = component[index];
            used++;
        }
        index++;
    }
    stem[used] = '\0';
    for (index = 0; index < sizeof(reserved) / sizeof(reserved[0]); index++) {
        if (str_ieq(stem, reserved[index])) {
            return 1;
        }
    }
    return 0;
}

static int safe_component_ok(const char *component)
{
    size_t length;

    length = strlen(component);
    if (length == 0 || length > 100) {
        return 0;
    }
    if (strcmp(component, ".") == 0 || strcmp(component, "..") == 0) {
        return 0;
    }
    if (strchr(component, ':') != NULL) {
        return 0;
    }
    if (component[length - 1] == ' ' || component[length - 1] == '.') {
        return 0;
    }
    return !is_reserved_name(component);
}

/* Mirrors dsh98_plugin/core/security.py:safe_relative_path(). */
static int safe_rel_path(const char *input, char *out, size_t out_size, int allow_empty,
                         int require_file)
{
    char work[300];
    size_t length;
    size_t index;
    size_t used;
    size_t start;
    size_t component_length;
    int saw_component;

    if (out_size == 0 || out == NULL) {
        return 0;
    }
    out[0] = '\0';
    if (input == NULL) {
        return 0;
    }
    length = strlen(input);
    if (length == 0) {
        return allow_empty;
    }
    if (length > 240 || length + 1 > sizeof(work)) {
        return 0;
    }
    for (index = 0; index < length; index++) {
        unsigned char value;
        value = (unsigned char)input[index];
        if (value < 0x20U || value == 0x7FU) {
            return 0;
        }
        work[index] = (input[index] == '\\') ? '/' : input[index];
    }
    work[length] = '\0';
    if (work[0] == '/' || work[0] == '~') {
        return 0;
    }
    if (length >= 2 && work[1] == ':') {
        return 0;
    }
    if (require_file && work[length - 1] == '/') {
        return 0;
    }
    used = 0;
    saw_component = 0;
    index = 0;
    while (index < length) {
        char component[128];

        start = index;
        while (index < length && work[index] != '/') {
            index++;
        }
        component_length = index - start;
        if (component_length == 0 || component_length >= sizeof(component)) {
            return 0;
        }
        memcpy(component, work + start, component_length);
        component[component_length] = '\0';
        if (!safe_component_ok(component)) {
            return 0;
        }
        if (saw_component) {
            if (used + 1 >= out_size) {
                return 0;
            }
            out[used] = '/';
            used++;
        }
        if (used + component_length + 1 > out_size) {
            return 0;
        }
        memcpy(out + used, component, component_length + 1);
        used += component_length;
        saw_component = 1;
        if (index < length && work[index] == '/') {
            index++;
        }
    }
    if (!saw_component) {
        return allow_empty;
    }
    return 1;
}

static int safe_inbox_name(const char *name)
{
    static const char *const sensitive[] = {
        "autoexec.bat", "config.sys", "win.ini", "system.ini", "boot.ini",
        "ntldr", "ntdetect.com", "io.sys", "msdos.sys", "bootmgr",
        "pagefile.sys", "hiberfil.sys", "swapfile.sys", "desktop.ini"
    };
    size_t length;
    size_t index;

    if (name == NULL) {
        return 0;
    }
    length = strlen(name);
    if (length < 1 || length > 120) {
        return 0;
    }
    if (strchr(name, '/') != NULL || strchr(name, '\\') != NULL) {
        return 0;
    }
    if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0) {
        return 0;
    }
    if (name[0] == '.') {
        return 0;
    }
    for (index = 0; index < length; index++) {
        unsigned char value;
        value = (unsigned char)name[index];
        if (value < 0x20U || value == 0x7FU) {
            return 0;
        }
    }
    if (name[length - 1] == ' ' || name[length - 1] == '.') {
        return 0;
    }
    if (is_reserved_name(name)) {
        return 0;
    }
    for (index = 0; index < sizeof(sensitive) / sizeof(sensitive[0]); index++) {
        if (str_ieq(name, sensitive[index])) {
            return 0;
        }
    }
    return 1;
}

/* ------------------------------------------------------------------ */
/* GBK -> UTF-8 (Windows XP and newer).  Windows 98 SE can refuse the  */
/* UTF-8 code page, so callers degrade to ASCII-only names instead of  */
/* corrupting the request.                                            */
/* ------------------------------------------------------------------ */
static int gbk_to_utf8(const char *input, char *out, size_t out_size)
{
    WCHAR wide[600];
    int wide_length;
    int converted;

    if (out_size == 0 || strlen(input) + 1 > sizeof(wide) / sizeof(WCHAR)) {
        return 0;
    }
    wide_length = MultiByteToWideChar(936, 0, input, -1, wide, 600);
    if (wide_length <= 0) {
        return 0;
    }
    converted = WideCharToMultiByte(CP_UTF8, 0, wide, -1, out, (int)out_size, NULL, NULL);
    return converted > 0;
}

static int url_encode_path(const char *text, char *out, size_t out_size)
{
    static const char hex_digits[] = "0123456789ABCDEF";
    char utf8[1800];
    size_t index;
    size_t used;
    unsigned char value;

    if (out_size == 0) {
        return 0;
    }
    out[0] = '\0';
    if (!gbk_to_utf8(text, utf8, sizeof(utf8))) {
        index = 0;
        while (text[index] != '\0') {
            if ((unsigned char)text[index] >= 0x80U) {
                return 0;
            }
            index++;
        }
        str_copy(utf8, sizeof(utf8), text);
    }
    used = 0;
    index = 0;
    while (utf8[index] != '\0') {
        value = (unsigned char)utf8[index];
        if ((value >= 'A' && value <= 'Z') || (value >= 'a' && value <= 'z') ||
            (value >= '0' && value <= '9') || value == '-' || value == '_' ||
            value == '.' || value == '~' || value == '/') {
            if (used + 2 > out_size) {
                return 0;
            }
            out[used] = (char)value;
            used++;
        } else {
            if (used + 4 > out_size) {
                return 0;
            }
            out[used] = '%';
            out[used + 1] = hex_digits[(value >> 4) & 0x0F];
            out[used + 2] = hex_digits[value & 0x0F];
            used += 3;
        }
        index++;
    }
    out[used] = '\0';
    return 1;
}

static int read_file_bytes(const char *path, sbuf *out, size_t max_bytes, int *truncated)
{
    HANDLE file;
    char chunk[4096];
    DWORD got;
    int ok;

    if (truncated != NULL) {
        *truncated = 0;
    }
    file = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                       NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        return 0;
    }
    ok = 1;
    for (;;) {
        got = 0;
        if (!ReadFile(file, chunk, (DWORD)sizeof(chunk), &got, NULL) || got == 0) {
            break;
        }
        if (out->len + (size_t)got > max_bytes) {
            size_t room;
            room = max_bytes > out->len ? max_bytes - out->len : 0;
            if (room > 0 && !sb_append(out, chunk, room)) {
                ok = 0;
            }
            if (truncated != NULL) {
                *truncated = 1;
            }
            break;
        }
        if (!sb_append(out, chunk, (size_t)got)) {
            ok = 0;
            break;
        }
    }
    CloseHandle(file);
    return ok;
}

static int file_sha256_crc32(const char *path, char *sha_out, char *crc_out)
{
    HANDLE file;
    sha256_ctx ctx;
    unsigned char chunk[4096];
    DWORD got;
    unsigned long crc;
    unsigned char digest[32];

    file = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                       NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        return 0;
    }
    sha256_init(&ctx);
    crc = 0xFFFFFFFFUL;
    for (;;) {
        size_t index;
        got = 0;
        if (!ReadFile(file, chunk, (DWORD)sizeof(chunk), &got, NULL) || got == 0) {
            break;
        }
        sha256_update(&ctx, chunk, (size_t)got);
        if (!g_crc_ready) {
            crc32_build_table();
        }
        for (index = 0; index < (size_t)got; index++) {
            crc = g_crc_table[(crc ^ (unsigned long)chunk[index]) & 0xFFUL] ^ (crc >> 8);
        }
    }
    CloseHandle(file);
    crc = crc ^ 0xFFFFFFFFUL;
    sha256_final(&ctx, digest);
    hex_encode(digest, sizeof(digest), sha_out);
    sprintf(crc_out, "%08lx", (unsigned long)crc);
    return 1;
}

/* ------------------------------------------------------------------ */
/* Capacity helpers: bytes are the storage unit, MB is display only    */
/* ------------------------------------------------------------------ */
static long bytes_to_mb(unsigned long bytes)
{
    unsigned long whole;
    unsigned long remainder;

    /* v1.4.0: round to the nearest MiB without overflowing a 32-bit unsigned
     * long: 535,719,936 bytes reports as 511 MB instead of truncating to 510.
     * Dividing first keeps both operands small on a 32-bit Win9x build. */
    whole = bytes / 1048576UL;
    remainder = bytes % 1048576UL;
    if (remainder >= 524288UL) {
        whole++;
    }
    return (long)whole;
}

/* GetDiskFreeSpaceA caps FAT32 numbers at 2047.7 MB on Windows 9x, so the
 * 64-bit GetDiskFreeSpaceExA is loaded dynamically and used when present;
 * Windows 95/98 without it fall back to the 32-bit API.  The 64-bit results
 * are read as two DWORD halves to stay inside ANSI C89 (no long long). */
typedef struct dsh98_uint64 {
    unsigned long low;
    unsigned long high;
} dsh98_uint64;

typedef BOOL (WINAPI *dsh98_disk_space_ex_fn)(const char *root, void *free_bytes,
                                              void *total_bytes, void *total_free_bytes);

static double dsh98_uint64_mb(unsigned long low, unsigned long high)
{
    return ((double)high * 4294967296.0 + (double)low) / 1048576.0;
}

static int disk_space_mb(const char *root, long *free_mb, long *total_mb)
{
    HMODULE module;
    FARPROC procedure;
    dsh98_disk_space_ex_fn query_ex;
    dsh98_uint64 free_bytes;
    dsh98_uint64 total_bytes;
    dsh98_uint64 total_free_bytes;
    DWORD sectors_per_cluster;
    DWORD bytes_per_sector;
    DWORD free_clusters;
    DWORD total_clusters;
    double factor;

    *free_mb = 0;
    *total_mb = 0;
    module = GetModuleHandleA("kernel32.dll");
    if (module == NULL) {
        module = LoadLibraryA("kernel32.dll");
    }
    query_ex = NULL;
    if (module != NULL) {
        procedure = GetProcAddress(module, "GetDiskFreeSpaceExA");
        if (procedure != NULL) {
            query_ex = (dsh98_disk_space_ex_fn)procedure;
        }
    }
    if (query_ex != NULL) {
        ZeroMemory(&free_bytes, sizeof(free_bytes));
        ZeroMemory(&total_bytes, sizeof(total_bytes));
        ZeroMemory(&total_free_bytes, sizeof(total_free_bytes));
        if (query_ex(root, &free_bytes, &total_bytes, &total_free_bytes)) {
            *free_mb = (long)dsh98_uint64_mb(free_bytes.low, free_bytes.high);
            *total_mb = (long)dsh98_uint64_mb(total_bytes.low, total_bytes.high);
            return 1;
        }
    }
    sectors_per_cluster = 0;
    bytes_per_sector = 0;
    free_clusters = 0;
    total_clusters = 0;
    if (!GetDiskFreeSpaceA(root, &sectors_per_cluster, &bytes_per_sector,
                           &free_clusters, &total_clusters)) {
        return 0;
    }
    factor = (double)sectors_per_cluster * (double)bytes_per_sector / 1048576.0;
    *free_mb = (long)(factor * (double)free_clusters);
    *total_mb = (long)(factor * (double)total_clusters);
    return 1;
}

/* ------------------------------------------------------------------ */
/* COMSPEC helper: temp-file redirection, 15000 ms reap timeout       */
/* ------------------------------------------------------------------ */
static int run_comspec_command(const char *command, sbuf *out, int timeout_ms)
{
    char comspec[MAX_PATH];
    char temp_path[MAX_PATH];
    char temp_file[MAX_PATH];
    char command_line[MAX_PATH * 3];
    STARTUPINFOA startup;
    PROCESS_INFORMATION process;
    DWORD wait_result;
    DWORD exit_code;
    DWORD got;
    DWORD creation_flags;
    HANDLE file;
    char chunk[512];
    int ok;

    if (GetEnvironmentVariableA("COMSPEC", comspec, (DWORD)sizeof(comspec)) == 0) {
        return 0;
    }
    if (GetTempPathA((DWORD)sizeof(temp_path), temp_path) == 0) {
        return 0;
    }
    if (GetTempFileNameA(temp_path, "DSH", 0, temp_file) == 0) {
        return 0;
    }
    DeleteFileA(temp_file);
    if (strlen(comspec) + strlen(command) + strlen(temp_file) + 16 > sizeof(command_line)) {
        DeleteFileA(temp_file);
        return 0;
    }
    sprintf(command_line, "\"%s\" /c %s > \"%s\"", comspec, command, temp_file);
    ZeroMemory(&startup, sizeof(startup));
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESHOWWINDOW;
    startup.wShowWindow = SW_HIDE;
    /* CREATE_NO_WINDOW is an NT-only flag.  On Win9x the combination of
     * STARTF_USESHOWWINDOW + SW_HIDE already suppresses the console window;
     * passing an unsupported flag there would make CreateProcess fail. */
    creation_flags = runtime_is_nt5() ? CREATE_NO_WINDOW : 0;
    ZeroMemory(&process, sizeof(process));
    if (!CreateProcessA(NULL, command_line, NULL, NULL, FALSE, creation_flags, NULL, NULL,
                        &startup, &process)) {
        DeleteFileA(temp_file);
        return 0;
    }
    exit_code = 0;
    wait_result = WaitForSingleObject(process.hProcess, (DWORD)timeout_ms);
    if (wait_result == WAIT_TIMEOUT) {
        TerminateProcess(process.hProcess, 1);
        WaitForSingleObject(process.hProcess, 3000);
    } else if (wait_result == WAIT_OBJECT_0) {
        GetExitCodeProcess(process.hProcess, &exit_code);
    }
    (void)exit_code;
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    ok = 0;
    file = CreateFileA(temp_file, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                       NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file != INVALID_HANDLE_VALUE) {
        for (;;) {
            got = 0;
            if (!ReadFile(file, chunk, (DWORD)sizeof(chunk), &got, NULL) || got == 0) {
                break;
            }
            if (!sb_append(out, chunk, (size_t)got)) {
                break;
            }
        }
        CloseHandle(file);
        ok = 1;
    }
    DeleteFileA(temp_file);
    return ok;
}

/* ------------------------------------------------------------------ */
/* Shared state helpers                                               */
/* ------------------------------------------------------------------ */
static void state_init(void)
{
    /* Anchor the __imthread reference (see the comment above g_state) so the
     * linker always pulls the multi-threaded run-time start-up record. */
    g_crt_mt_startup = (const void *)&_imthread;
    /* Single-binary OS adaptation must be decided before any layout, log
     * limit or capability is published. */
    detect_runtime_os();
    ZeroMemory(&g_state, sizeof(g_state));
    InitializeCriticalSection(&g_state.lock);
    g_state.stop_event = CreateEventA(NULL, TRUE, FALSE, NULL);
    g_ui_action_event = CreateEventA(NULL, TRUE, FALSE, NULL);
    g_state.port = DSH98_DEFAULT_PORT;
    g_state.udp_port = DSH98_DEFAULT_UDP_PORT;
    g_state.ui_state = DSH98_UI_IDLE;
    str_copy(g_state.status, sizeof(g_state.status), "未连接");
    ensure_client_directories();
}

static void state_close(void)
{
    if (g_state.stop_event != NULL) {
        CloseHandle(g_state.stop_event);
        g_state.stop_event = NULL;
    }
    if (g_ui_action_event != NULL) {
        CloseHandle(g_ui_action_event);
        g_ui_action_event = NULL;
    }
    DeleteCriticalSection(&g_state.lock);
}

static void state_log_push(const char *line, int end_of_line)
{
    sbuf debug_line;
    unsigned long slot;

    EnterCriticalSection(&g_state.lock);
    slot = g_state.log_seq % DSH98_LOG_MAX;
    str_copy(g_state.log_ring[slot], DSH98_LOG_LINE, line);
    g_state.log_eol[slot] = (unsigned char)(end_of_line ? 1 : 0);
    g_state.log_seq++;
    LeaveCriticalSection(&g_state.lock);
    /* The ring keeps raw text; only the debugger stream is redacted while
     * demo mode is active (the UI redacts when it renders the ring). */
    if (sb_init(&debug_line, 128)) {
        redact_sensitive_to_sbuf(line, &debug_line);
        OutputDebugStringA(debug_line.data);
        sb_free(&debug_line);
    } else {
        OutputDebugStringA(line);
    }
    if (end_of_line) {
        OutputDebugStringA("\r\n");
    }
}

static void state_logf(const char *format, ...)
{
    char buffer[1024];
    char line[DSH98_LOG_LINE];
    va_list args;
    SYSTEMTIME stamp;

    va_start(args, format);
    _vsnprintf(buffer, (unsigned int)(sizeof(buffer) - 1), format, args);
    va_end(args);
    buffer[sizeof(buffer) - 1] = '\0';
    sanitize_line(buffer);
    GetLocalTime(&stamp);
    str_format(line, sizeof(line), "[%02d:%02d:%02d] %s",
               (int)stamp.wHour, (int)stamp.wMinute, (int)stamp.wSecond, buffer);
    line[sizeof(line) - 1] = '\0';
    state_log_push(line, 1);
}

/* Return a cut length <= limit that never ends between the two bytes of a
 * GBK (CP936) double-byte character and never splits a CRLF pair.  The scan
 * starts at a character boundary and walks whole pairs, so a trailing lead
 * byte (or a lone \r of a \r\n pair) is moved into the next chunk instead of
 * being rendered as half a character / a missing line break. */
static size_t gbk_chunk_length(const char *text, size_t length, size_t limit)
{
    size_t take;
    size_t index;
    unsigned char lead;

    if (length == 0 || limit == 0) {
        return 0;
    }
    take = (length < limit) ? length : limit;
    if (take == length) {
        return take;
    }
    index = 0;
    while (index < take) {
        lead = (unsigned char)text[index];
        if (lead == (unsigned char)'\r') {
            if (index + 1U < length && text[index + 1] == '\n') {
                if (index + 2U <= take) {
                    index += 2U;
                } else {
                    take = index;
                    break;
                }
            } else {
                index++;
            }
        } else if (lead >= 0x81U && lead <= 0xFEU) {
            if (index + 2U <= take) {
                index += 2U;
            } else {
                take = index;
                break;
            }
        } else {
            index++;
        }
    }
    return take;
}

/* Long-text log path used for chat replies and user messages.  The fixed
 * 512-byte ring slot is not a truncation point any more: the body is cut on
 * GBK character boundaries into DSH98_LOG_CHUNK pieces, every piece becomes
 * one ring entry, and only the last piece terminates the line. */
static void state_log_text(const char *prefix, const char *text)
{
    char line[DSH98_LOG_LINE];
    char stamp_text[16];
    SYSTEMTIME stamp;
    size_t total;
    size_t offset;
    size_t head;
    size_t take;
    int ended;

    if (text == NULL) {
        text = "";
    }
    GetLocalTime(&stamp);
    str_format(stamp_text, sizeof(stamp_text), "[%02d:%02d:%02d] ",
               (int)stamp.wHour, (int)stamp.wMinute, (int)stamp.wSecond);
    total = strlen(text);
    offset = 0;
    ended = 0;
    do {
        head = 0;
        line[0] = '\0';
        if (offset == 0) {
            str_copy(line, sizeof(line), stamp_text);
            head = strlen(line);
            if (prefix != NULL && prefix[0] != '\0' &&
                head + strlen(prefix) < sizeof(line)) {
                str_copy(line + head, sizeof(line) - head, prefix);
                head = strlen(line);
            }
        }
        if (head >= sizeof(line) - 1) {
            break;
        }
        take = gbk_chunk_length(text + offset, total - offset, DSH98_LOG_CHUNK);
        if (take > sizeof(line) - 1 - head) {
            take = sizeof(line) - 1 - head;
        }
        if (take == 0) {
            break;
        }
        memcpy(line + head, text + offset, take);
        line[head + take] = '\0';
        offset += take;
        ended = (offset >= total) ? 1 : 0;
        state_log_push(line, ended);
    } while (offset < total);
}

/* Write bytes with CreateFile/WriteFile in 8 KB chunks (no giant temporary
 * buffer) and remove the partial file when any write fails. */
static int write_bytes_chunked(const char *path, const char *data, size_t length)
{
    HANDLE handle;
    DWORD written;
    size_t offset;
    size_t chunk;

    handle = CreateFileA(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS,
                         FILE_ATTRIBUTE_NORMAL, NULL);
    if (handle == INVALID_HANDLE_VALUE) {
        return 0;
    }
    offset = 0;
    while (offset < length) {
        chunk = length - offset;
        if (chunk > 8192U) {
            chunk = 8192U;
        }
        written = 0;
        if (WriteFile(handle, data + offset, (DWORD)chunk, &written, NULL) == FALSE ||
            written != (DWORD)chunk) {
            CloseHandle(handle);
            DeleteFileA(path);
            return 0;
        }
        offset += chunk;
    }
    CloseHandle(handle);
    return 1;
}

/* Persist one normalised long reply as <exe>\inbox\chat_YYYYMMDD_HHMMSS.txt
 * (adding -2, -3... on a same-second collision).  Returns the plain file name. */
static int write_reply_file(const char *data, size_t length, char *name_out, size_t name_size)
{
    char exe_dir[MAX_PATH];
    char inbox[MAX_PATH * 2];
    char target[MAX_PATH * 2];
    char part[MAX_PATH * 2];
    char base[64];
    char name[64];
    SYSTEMTIME now;
    int suffix;

    if (name_out != NULL && name_size > 0) {
        name_out[0] = '\0';
    }
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(inbox, sizeof(inbox), exe_dir, DSH98_INBOX_DIR);
    if (!dir_ensure(inbox)) {
        return 0;
    }
    GetLocalTime(&now);
    str_format(base, sizeof(base), "chat_%04d%02d%02d_%02d%02d%02d",
               (int)now.wYear, (int)now.wMonth, (int)now.wDay,
               (int)now.wHour, (int)now.wMinute, (int)now.wSecond);
    str_format(name, sizeof(name), "%s.txt", base);
    if (!path_join_checked(target, sizeof(target), inbox, name)) {
        return 0;
    }
    suffix = 1;
    while (file_exists(target) && suffix < 100) {
        suffix++;
        str_format(name, sizeof(name), "%s-%d.txt", base, suffix);
        if (!path_join_checked(target, sizeof(target), inbox, name)) {
            return 0;
        }
    }
    if (!safe_inbox_name(name)) {
        return 0;
    }
    str_format(part, sizeof(part), "%s.part", target);
    if (!write_bytes_chunked(part, data, length)) {
        return 0;
    }
    if (MoveFileA(part, target) == FALSE) {
        DeleteFileA(part);
        return 0;
    }
    if (name_out != NULL && name_size > 0) {
        str_copy(name_out, name_size, name);
    }
    return 1;
}

/* <exe>\inbox\session_<session_id>.txt holds the continuous local transcript
 * of one conversation.  The id is validated before it is used in a path. */
static int session_file_path(char *out, size_t size, const char *session_id)
{
    char exe_dir[MAX_PATH];
    char inbox[MAX_PATH * 2];
    char name[96];

    if (out == NULL || size == 0) {
        return 0;
    }
    out[0] = '\0';
    if (!session_id_valid(session_id)) {
        return 0;
    }
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(inbox, sizeof(inbox), exe_dir, DSH98_INBOX_DIR);
    str_format(name, sizeof(name), "session_%s.txt", session_id);
    return path_join_checked(out, size, inbox, name);
}

/* Append one completed turn to the session transcript as GBK bytes with CRLF
 * line endings, then replace the file atomically through .part + MoveFileA.
 * The existing transcript is read first (max 8 MiB) so history is preserved. */
static int session_append_turn(const char *session_id, const char *user_text,
                               const char *reply, char *error, size_t error_size)
{
    char target[MAX_PATH * 2];
    char part[MAX_PATH * 2];
    char exe_dir[MAX_PATH];
    char inbox[MAX_PATH * 2];
    sbuf user_norm;
    sbuf reply_norm;
    sbuf block;
    sbuf combined;
    SYSTEMTIME stamp;
    int truncated;
    int saved;
    int ok;

    if (error != NULL && error_size > 0) {
        error[0] = '\0';
    }
    if (!session_file_path(target, sizeof(target), session_id)) {
        str_copy(error, error_size, "会话 ID 或会话文件路径非法");
        return 0;
    }
    if (strlen(target) + 8 > sizeof(part)) {
        str_copy(error, error_size, "会话文件路径过长");
        return 0;
    }
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(inbox, sizeof(inbox), exe_dir, DSH98_INBOX_DIR);
    if (!dir_ensure(inbox)) {
        str_copy(error, error_size, "无法创建 inbox 目录");
        return 0;
    }
    ZeroMemory(&user_norm, sizeof(user_norm));
    ZeroMemory(&reply_norm, sizeof(reply_norm));
    ZeroMemory(&block, sizeof(block));
    ZeroMemory(&combined, sizeof(combined));
    if (!sb_init(&user_norm, 512) || !sb_init(&reply_norm, 1024) ||
        !sb_init(&block, 1024) || !sb_init(&combined, 1024)) {
        sb_free(&user_norm);
        sb_free(&reply_norm);
        sb_free(&block);
        sb_free(&combined);
        str_copy(error, error_size, "内存不足");
        return 0;
    }
    ok = 0;
    if (!sb_normalize_crlf(&user_norm, user_text != NULL ? user_text : "") ||
        !sb_normalize_crlf(&reply_norm, reply != NULL ? reply : "")) {
        str_copy(error, error_size, "内存不足");
    } else {
        GetLocalTime(&stamp);
        sb_printf(&block, "[%04d-%02d-%02d %02d:%02d:%02d] 我\r\n",
                  (int)stamp.wYear, (int)stamp.wMonth, (int)stamp.wDay,
                  (int)stamp.wHour, (int)stamp.wMinute, (int)stamp.wSecond);
        sb_puts(&block, user_norm.data);
        sb_puts(&block, "\r\n\r\n");
        sb_printf(&block, "[%04d-%02d-%02d %02d:%02d:%02d] DSH\r\n",
                  (int)stamp.wYear, (int)stamp.wMonth, (int)stamp.wDay,
                  (int)stamp.wHour, (int)stamp.wMinute, (int)stamp.wSecond);
        sb_puts(&block, reply_norm.data);
        sb_puts(&block, "\r\n\r\n");
        truncated = 0;
        if (file_exists(target) &&
            !read_file_bytes(target, &combined, (size_t)DSH98_SESSION_FILE_MAX, &truncated)) {
            str_copy(error, error_size, "读取已有会话记录失败");
        } else if (!sb_append(&combined, block.data, block.len)) {
            str_copy(error, error_size, "内存不足");
        } else {
            str_format(part, sizeof(part), "%s.part", target);
            saved = write_bytes_chunked(part, combined.data, combined.len);
            if (saved) {
                DeleteFileA(target);
                if (MoveFileA(part, target) == FALSE) {
                    DeleteFileA(part);
                    saved = 0;
                }
            }
            if (saved) {
                ok = 1;
            } else {
                str_copy(error, error_size, "写入会话记录失败");
            }
        }
    }
    sb_free(&user_norm);
    sb_free(&reply_norm);
    sb_free(&block);
    sb_free(&combined);
    return ok;
}

/* Adopt the session id/title returned by /chat, then append one completed
 * turn to the local session transcript.  Shared by the GUI "发送" path and
 * the /poll chat-task path so both behave identically; exactly one call per
 * completed turn, so a reply is never appended twice. */
static int client_record_turn(const char *session_id, const char *title,
                              const char *user_text, const char *reply,
                              char *error, size_t error_size)
{
    char adopted[64];
    int changed;

    if (error != NULL && error_size > 0) {
        error[0] = '\0';
    }
    adopted[0] = '\0';
    changed = 0;
    EnterCriticalSection(&g_state.lock);
    if (session_id != NULL && session_id[0] != '\0') {
        str_copy(adopted, sizeof(adopted), session_id);
    } else {
        str_copy(adopted, sizeof(adopted), g_state.session_id);
    }
    if (adopted[0] != '\0' && strcmp(g_state.session_id, adopted) != 0) {
        str_copy(g_state.session_id, sizeof(g_state.session_id), adopted);
        changed = 1;
    }
    if (title != NULL && title[0] != '\0' &&
        strcmp(g_state.session_title, title) != 0) {
        str_copy(g_state.session_title, sizeof(g_state.session_title), title);
        changed = 1;
    }
    LeaveCriticalSection(&g_state.lock);
    if (changed) {
        config_save();
    }
    if (!session_id_valid(adopted)) {
        return 0;
    }
    return session_append_turn(adopted, user_text, reply, error, error_size);
}

#ifndef DSH98_HEADLESS_TEST
/* Newest inbox\chat_*.txt file (timestamped names sort lexicographically). */
static int chat_inbox_latest(char *path_out, size_t path_size)
{
    char exe_dir[MAX_PATH];
    char inbox[MAX_PATH * 2];
    char pattern[MAX_PATH * 2];
    WIN32_FIND_DATAA entry;
    HANDLE find_handle;
    char best[64];
    int found;

    if (path_out == NULL || path_size == 0) {
        return 0;
    }
    path_out[0] = '\0';
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(inbox, sizeof(inbox), exe_dir, DSH98_INBOX_DIR);
    path_join(pattern, sizeof(pattern), inbox, "chat_*.txt");
    best[0] = '\0';
    found = 0;
    find_handle = FindFirstFileA(pattern, &entry);
    if (find_handle != INVALID_HANDLE_VALUE) {
        do {
            if ((entry.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0) {
                continue;
            }
            if (best[0] == '\0' || strcmp(entry.cFileName, best) > 0) {
                str_copy(best, sizeof(best), entry.cFileName);
                found = 1;
            }
        } while (FindNextFileA(find_handle, &entry) != FALSE);
        FindClose(find_handle);
    }
    if (!found) {
        return 0;
    }
    return path_join_checked(path_out, path_size, inbox, best);
}
#endif /* !DSH98_HEADLESS_TEST */

/* Chat replies keep their paragraph structure and are never silently cut:
 * line endings are normalised to CRLF, short replies are written to the run
 * log in GBK-safe chunks, and replies above the runtime spill threshold
 * (3,000 bytes on Win98, 16,000 on Win2K/XP) are saved to inbox\chat_*.txt
 * with only a preview in the main log.  The main EDIT therefore never
 * receives multi-megabyte text. */
static void client_log_chat_reply(const char *prefix, const char *reply)
{
    sbuf normalized;
    char name[64];
    char suffix[256];
    char preview[DSH98_REPLY_PREVIEW_MAX + 1];
    size_t cut;
    size_t spill_at;
    size_t preview_at;
    int nt5;

    if (reply == NULL) {
        reply = "";
    }
    nt5 = runtime_is_nt5();
    spill_at = (size_t)reply_spill_limit();
    preview_at = spill_at;
    if (!sb_init(&normalized, 512)) {
        state_log_text(prefix, reply);
        return;
    }
    if (!sb_normalize_crlf(&normalized, reply)) {
        sb_free(&normalized);
        state_log_text(prefix, reply);
        return;
    }
    if (normalized.len > spill_at &&
        write_reply_file(normalized.data, normalized.len, name, sizeof(name))) {
        cut = gbk_chunk_length(normalized.data, normalized.len, preview_at);
        if (cut > sizeof(preview) - 1) {
            cut = sizeof(preview) - 1;
        }
        memcpy(preview, normalized.data, cut);
        preview[cut] = '\0';
        state_log_text(prefix, preview);
        str_format(suffix, sizeof(suffix),
                   "（全文共 %lu 字节，已保存至 inbox\\%s，可点“查看全文”分页阅读；"
                   "当前为 %s）",
                   (unsigned long)normalized.len, name, nt5 ? "NT5 16 KB 预览" : "Win9x 3 KB 预览");
        state_logf("%s", suffix);
    } else {
        state_log_text(prefix, normalized.data);
    }
    sb_free(&normalized);
}

#ifndef DSH98_HEADLESS_TEST
/* A 32 KB pasted question must not bloat the main log either: the full text
 * goes to the request, the log shows up to 3,000 GBK bytes plus a note. */
static void client_log_user_text(const char *text)
{
    sbuf normalized;
    char preview[DSH98_REPLY_PREVIEW_MAX + 1];
    char note[128];
    size_t cut;
    size_t preview_at;

    if (text == NULL) {
        text = "";
    }
    preview_at = (size_t)reply_spill_limit();
    if (!sb_init(&normalized, 512)) {
        state_log_text("我：", text);
        return;
    }
    if (!sb_normalize_crlf(&normalized, text)) {
        sb_free(&normalized);
        state_log_text("我：", text);
        return;
    }
    if (normalized.len > preview_at) {
        cut = gbk_chunk_length(normalized.data, normalized.len, preview_at);
        if (cut > sizeof(preview) - 1) {
            cut = sizeof(preview) - 1;
        }
        memcpy(preview, normalized.data, cut);
        preview[cut] = '\0';
        state_log_text("我：", preview);
        str_format(note, sizeof(note), "（输入共 %lu 字节，仅显示前 %lu 字节）",
                   (unsigned long)normalized.len, (unsigned long)cut);
        state_logf("%s", note);
    } else {
        state_log_text("我：", normalized.data);
    }
    sb_free(&normalized);
}
#endif /* !DSH98_HEADLESS_TEST */


static void state_task_row(const char *format, ...)
{
    char buffer[DSH98_TASK_LINE];
    char line[DSH98_TASK_LINE];
    va_list args;
    SYSTEMTIME stamp;
    unsigned long slot;

    va_start(args, format);
    _vsnprintf(buffer, (unsigned int)(sizeof(buffer) - 1), format, args);
    va_end(args);
    buffer[sizeof(buffer) - 1] = '\0';
    sanitize_line(buffer);
    GetLocalTime(&stamp);
    str_format(line, sizeof(line), "%02d:%02d %s",
               (int)stamp.wHour, (int)stamp.wMinute, buffer);
    line[sizeof(line) - 1] = '\0';
    EnterCriticalSection(&g_state.lock);
    slot = g_state.task_seq % DSH98_TASK_MAX;
    str_copy(g_state.task_ring[slot], DSH98_TASK_LINE, line);
    g_state.task_seq++;
    LeaveCriticalSection(&g_state.lock);
}

/* Store the full detail text for the most recently appended task row. */
static void state_task_detail_latest(const char *detail)
{
    unsigned long slot;

    EnterCriticalSection(&g_state.lock);
    if (g_state.task_seq > 0) {
        slot = (g_state.task_seq - 1) % DSH98_TASK_MAX;
        str_copy(g_state.task_detail_ring[slot], DSH98_TASK_DETAIL_LINE,
                 detail != NULL ? detail : "");
    }
    LeaveCriticalSection(&g_state.lock);
}

/* v1.4.0: build the double-click task detail (task id, capability type,
 * full file name, byte count, SHA-256/CRC32, verification/error). */
static void task_build_detail(const char *task_id, const char *kind, jval *payload,
                              const char *result_json, const char *error_text,
                              char *out, size_t out_size)
{
    sbuf text;
    jpool pool;
    jval *root;
    const char *name;
    const char *path;
    const char *sha;
    const char *crc;
    long size;
    int verified;
    int parsed;
    int has_size;
    int has_verified;

    if (out == NULL || out_size == 0) {
        return;
    }
    out[0] = '\0';
    name = "";
    path = "";
    sha = "";
    crc = "";
    size = 0;
    verified = 0;
    has_size = 0;
    has_verified = 0;
    parsed = 0;
    root = NULL;
    ZeroMemory(&pool, sizeof(pool));
    if (!sb_init(&text, 512)) {
        str_copy(out, out_size, "内存不足，无法显示任务详情");
        return;
    }
    if (payload != NULL) {
        name = jv_member_string(payload, "name");
        path = jv_member_string(payload, "path");
    }
    if (result_json != NULL && result_json[0] != '\0' &&
        jparse(result_json, strlen(result_json), &pool, &root)) {
        const char *value;

        parsed = 1;
        value = jv_member_string(root, "name");
        if (value[0] != '\0') {
            name = value;
        }
        value = jv_member_string(root, "path");
        if (value[0] != '\0') {
            path = value;
        }
        value = jv_member_string(root, "sha256");
        if (value[0] != '\0') {
            sha = value;
        }
        value = jv_member_string(root, "crc32");
        if (value[0] != '\0') {
            crc = value;
        }
        if (jv_member(root, "size") != NULL) {
            size = jv_integer(jv_member(root, "size"));
            has_size = 1;
        }
        if (jv_member(root, "verified") != NULL) {
            verified = jv_bool(jv_member(root, "verified"));
            has_verified = 1;
        }
    }
    sb_puts(&text, "任务 ID: ");
    sb_puts(&text, task_id != NULL ? task_id : "");
    sb_puts(&text, "\r\n能力类型: ");
    sb_puts(&text, kind != NULL ? kind : "");
    if (name[0] != '\0' || path[0] != '\0') {
        sb_puts(&text, "\r\n文件名: ");
        if (name[0] != '\0' && path[0] != '\0' && strcmp(name, path) != 0) {
            sb_puts(&text, name);
            sb_puts(&text, " (");
            sb_puts(&text, path);
            sb_puts(&text, ")");
        } else if (name[0] != '\0') {
            sb_puts(&text, name);
        } else {
            sb_puts(&text, path);
        }
    }
    if (has_size) {
        sb_printf(&text, "\r\n字节数: %ld", size);
    }
    if (sha[0] != '\0') {
        sb_puts(&text, "\r\nSHA-256: ");
        sb_puts(&text, sha);
    }
    if (crc[0] != '\0') {
        sb_puts(&text, "\r\nCRC32: ");
        sb_puts(&text, crc);
    }
    if (has_verified) {
        sb_printf(&text, "\r\n校验: %s", verified ? "通过" : "未通过");
    }
    if (error_text != NULL && error_text[0] != '\0') {
        sb_puts(&text, "\r\n错误: ");
        sb_puts(&text, error_text);
    }
    str_copy(out, out_size, text.data);
    sb_free(&text);
    if (parsed) {
        jpool_free(&pool);
    }
}

#ifndef DSH98_HEADLESS_TEST
static void state_set_status(const char *text)
{
    EnterCriticalSection(&g_state.lock);
    str_copy(g_state.status, sizeof(g_state.status), text);
    LeaveCriticalSection(&g_state.lock);
}

/* Rebuild the top status bar from the shared state.  Called right after a
 * task reaches a terminal state so "(待处理任务 X)" drops immediately instead
 * of waiting for the next 15 s /poll heartbeat. */
static void client_status_refresh(void)
{
    char status[200];
    char host[64];
    char device[64];
    int port;
    int connected;
    long pending;

    status[0] = '\0';
    EnterCriticalSection(&g_state.lock);
    connected = g_state.connected && g_state.registered;
    str_copy(host, sizeof(host), g_state.host);
    str_copy(device, sizeof(device), g_state.device_id);
    port = g_state.port;
    pending = g_state.pending_tasks;
    if (pending < 0) {
        pending = 0;
    }
    LeaveCriticalSection(&g_state.lock);
    if (connected) {
        str_format(status, sizeof(status), "已连接 %s:%d · 设备 %s（待处理任务 %ld）",
                   host, port, device, pending);
    } else {
        str_copy(status, sizeof(status), "未连接");
    }
    state_set_status(status);
}
#endif

#ifndef DSH98_HEADLESS_TEST
static void state_set_ui(int ui_state)
{
    EnterCriticalSection(&g_state.lock);
    g_state.ui_state = ui_state;
    LeaveCriticalSection(&g_state.lock);
}
#endif

#ifndef DSH98_HEADLESS_TEST
static void state_clear_token(void)
{
    EnterCriticalSection(&g_state.lock);
    g_state.token[0] = '\0';
    g_state.device_id[0] = '\0';
    g_state.paired = 0;
    g_state.connected = 0;
    g_state.registered = 0;
    g_state.ui_state = DSH98_UI_NEEDS_PAIR;
    str_copy(g_state.status, sizeof(g_state.status), "需要重新配对");
    LeaveCriticalSection(&g_state.lock);
    config_save();
}
#endif

#ifndef DSH98_HEADLESS_TEST
/* Drop every buffered run-log entry.  The UI timer notices log_seq moving
 * backwards and clears the read-only EDIT, so the next entry starts a fresh
 * log (used when a new conversation starts or another one is activated). */
static void state_clear_log(void)
{
    EnterCriticalSection(&g_state.lock);
    g_state.log_seq = 0;
    ZeroMemory(g_state.log_ring, sizeof(g_state.log_ring));
    ZeroMemory(g_state.log_eol, sizeof(g_state.log_eol));
    LeaveCriticalSection(&g_state.lock);
}
#endif

/* ------------------------------------------------------------------ */
/* Configuration file (kept next to dsh98.exe)                        */
/* ------------------------------------------------------------------ */
static void config_path(char *out, size_t size)
{
    char base[MAX_PATH];
    path_exe_dir(base, sizeof(base));
    path_join(out, size, base, DSH98_CONFIG_NAME);
}

static void config_assign(const char *key, const char *value)
{
    if (str_ieq(key, "host")) {
        str_copy(g_state.host, sizeof(g_state.host), value);
    } else if (str_ieq(key, "port")) {
        long port;
        port = strtol(value, NULL, 10);
        if (port > 0 && port <= 65535) {
            g_state.port = (int)port;
        }
    } else if (str_ieq(key, "udp_port")) {
        long port;
        port = strtol(value, NULL, 10);
        if (port > 0 && port <= 65535) {
            g_state.udp_port = (int)port;
        }
    } else if (str_ieq(key, "device_name")) {
        str_copy(g_state.device_name, sizeof(g_state.device_name), value);
    } else if (str_ieq(key, "os_name")) {
        str_copy(g_state.os_name, sizeof(g_state.os_name), value);
    } else if (str_ieq(key, "device_id")) {
        str_copy(g_state.device_id, sizeof(g_state.device_id), value);
    } else if (str_ieq(key, "token")) {
        unsigned char decoded[32];
        if ((int)strlen(value) == 64 && hex_decode(value, decoded, sizeof(decoded)) == 32) {
            str_copy(g_state.token, sizeof(g_state.token), value);
        }
    } else if (str_ieq(key, "session_id")) {
        if (session_id_valid(value)) {
            str_copy(g_state.session_id, sizeof(g_state.session_id), value);
        }
    } else if (str_ieq(key, "hide_sensitive")) {
        g_state.hide_sensitive = (value[0] == '1') ? 1 : 0;
    }
}

static int config_load(void)
{
    char path[MAX_PATH * 2];
    FILE *handle;
    char line[512];
    int loaded;

    config_path(path, sizeof(path));
    handle = fopen(path, "rb");
    if (handle == NULL) {
        return 0;
    }
    loaded = 0;
    while (fgets(line, (int)sizeof(line), handle) != NULL) {
        char *separator;
        str_trim(line);
        if (line[0] == '\0' || line[0] == '#') {
            continue;
        }
        separator = strchr(line, '=');
        if (separator == NULL) {
            continue;
        }
        *separator = '\0';
        str_trim(line);
        separator++;
        str_trim(separator);
        config_assign(line, separator);
        loaded = 1;
    }
    fclose(handle);
    if (g_state.token[0] != '\0') {
        g_state.paired = 1;
        g_state.connected = 1;
        g_state.ui_state = DSH98_UI_CONNECTING;
        str_copy(g_state.status, sizeof(g_state.status), "正在连接已配对的主机");
    }
    return loaded;
}

static int config_save(void)
{
    char path[MAX_PATH * 2];
    FILE *handle;
    char host[64];
    char token[65];
    char device_id[64];
    char device_name[72];
    char os_name[72];
    char session_id[64];
    int port;
    int udp_port;
    int hide_sensitive;

    EnterCriticalSection(&g_state.lock);
    str_copy(host, sizeof(host), g_state.host);
    str_copy(token, sizeof(token), g_state.token);
    str_copy(device_id, sizeof(device_id), g_state.device_id);
    str_copy(device_name, sizeof(device_name), g_state.device_name);
    str_copy(os_name, sizeof(os_name), g_state.os_name);
    str_copy(session_id, sizeof(session_id), g_state.session_id);
    port = g_state.port;
    udp_port = g_state.udp_port;
    hide_sensitive = g_state.hide_sensitive;
    LeaveCriticalSection(&g_state.lock);

    config_path(path, sizeof(path));
    handle = fopen(path, "wb");
    if (handle == NULL) {
        return 0;
    }
    fprintf(handle, "# DSH-98 Bridge client configuration\r\n");
    fprintf(handle, "version=1\r\n");
    fprintf(handle, "host=%s\r\n", host);
    fprintf(handle, "port=%d\r\n", port);
    fprintf(handle, "udp_port=%d\r\n", udp_port);
    fprintf(handle, "device_name=%s\r\n", device_name);
    fprintf(handle, "os_name=%s\r\n", os_name);
    fprintf(handle, "device_id=%s\r\n", device_id);
    fprintf(handle, "token=%s\r\n", token);
    fprintf(handle, "session_id=%s\r\n", session_id);
    fprintf(handle, "hide_sensitive=%d\r\n", hide_sensitive);
    fflush(handle);
    fclose(handle);
    return 1;
}

/* ------------------------------------------------------------------ */
/* Socket helpers (Winsock 1.1, non-blocking connect + select budget)  */
/* ------------------------------------------------------------------ */
static int wait_socket(SOCKET sock, int for_write, int timeout_ms)
{
    fd_set set;
    struct timeval timeout;
    int selected;

    if (timeout_ms <= 0) {
        return 0;
    }
    FD_ZERO(&set);
    FD_SET(sock, &set);
    timeout.tv_sec = timeout_ms / 1000;
    timeout.tv_usec = (timeout_ms % 1000) * 1000;
    if (for_write) {
        selected = select((int)sock + 1, NULL, &set, NULL, &timeout);
    } else {
        selected = select((int)sock + 1, &set, NULL, NULL, &timeout);
    }
    return selected > 0;
}

static struct in_addr *resolve_ipv4(const char *host, struct in_addr *out)
{
    unsigned long raw;
    struct hostent *resolved;

    raw = inet_addr(host);
    if (raw != INADDR_NONE) {
        out->s_addr = raw;
        return out;
    }
    resolved = gethostbyname(host);
    if (resolved == NULL || resolved->h_addr_list == NULL || resolved->h_addr_list[0] == NULL) {
        return NULL;
    }
    memcpy(&out->s_addr, resolved->h_addr_list[0], (size_t)resolved->h_length);
    return out;
}

static SOCKET net_connect(const char *host, int port, int timeout_ms)
{
    SOCKET sock;
    struct sockaddr_in target;
    struct in_addr address;
    u_long nonblocking;
    int result;
    int error;
    int error_length;

    sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (sock == INVALID_SOCKET) {
        return INVALID_SOCKET;
    }
    ZeroMemory(&address, sizeof(address));
    if (resolve_ipv4(host, &address) == NULL) {
        closesocket(sock);
        return INVALID_SOCKET;
    }
    ZeroMemory(&target, sizeof(target));
    target.sin_family = AF_INET;
    target.sin_port = htons((u_short)port);
    target.sin_addr.s_addr = address.s_addr;

    nonblocking = 1;
    ioctlsocket(sock, FIONBIO, &nonblocking);
    result = connect(sock, (struct sockaddr *)&target, (int)sizeof(target));
    if (result == SOCKET_ERROR) {
        error = WSAGetLastError();
        if (error != WSAEWOULDBLOCK) {
            closesocket(sock);
            return INVALID_SOCKET;
        }
        if (!wait_socket(sock, 1, timeout_ms)) {
            closesocket(sock);
            return INVALID_SOCKET;
        }
        error = 0;
        error_length = (int)sizeof(error);
        getsockopt(sock, SOL_SOCKET, SO_ERROR, (char *)&error, &error_length);
        if (error != 0) {
            closesocket(sock);
            return INVALID_SOCKET;
        }
    }
    return sock;
}

static int net_send_all(SOCKET sock, const char *data, size_t length, int timeout_ms)
{
    size_t sent;
    DWORD start;
    int result;

    sent = 0;
    start = GetTickCount();
    while (sent < length) {
        int remaining;
        remaining = timeout_ms - (int)(GetTickCount() - start);
        if (remaining <= 0) {
            return 0;
        }
        if (!wait_socket(sock, 1, remaining)) {
            return 0;
        }
        result = send(sock, data + sent, (int)(length - sent), 0);
        if (result == SOCKET_ERROR) {
            int error;
            error = WSAGetLastError();
            if (error == WSAEWOULDBLOCK) {
                continue;
            }
            return 0;
        }
        if (result == 0) {
            return 0;
        }
        sent += (size_t)result;
    }
    return 1;
}

static size_t find_header_end(const char *data, size_t length)
{
    size_t index;

    if (length < 4) {
        return (size_t)-1;
    }
    for (index = 0; index + 3 < length; index++) {
        if (data[index] == '\r' && data[index + 1] == '\n' &&
            data[index + 2] == '\r' && data[index + 3] == '\n') {
            return index;
        }
    }
    return (size_t)-1;
}

static int header_value(const char *headers, const char *name, char *out, size_t size)
{
    const char *cursor;
    size_t name_length;

    if (size == 0) {
        return 0;
    }
    out[0] = '\0';
    name_length = strlen(name);
    cursor = headers;
    while (*cursor != '\0') {
        const char *line_end;
        const char *colon;
        line_end = strstr(cursor, "\r\n");
        if (line_end == NULL) {
            line_end = cursor + strlen(cursor);
        }
        colon = cursor;
        while (colon < line_end && *colon != ':') {
            colon++;
        }
        if (colon < line_end) {
            size_t header_length;
            header_length = (size_t)(colon - cursor);
            if (header_length == name_length && str_prefix_ieq(cursor, name)) {
                const char *value;
                const char *end;
                size_t copy_length;
                value = colon + 1;
                end = line_end;
                while (value < end && (*value == ' ' || *value == '\t')) {
                    value++;
                }
                while (end > value && (end[-1] == ' ' || end[-1] == '\t')) {
                    end--;
                }
                copy_length = (size_t)(end - value);
                if (copy_length >= size) {
                    copy_length = size - 1;
                }
                memcpy(out, value, copy_length);
                out[copy_length] = '\0';
                return 1;
            }
        }
        if (*line_end == '\0') {
            break;
        }
        cursor = line_end + 2;
    }
    return 0;
}

static void http_resp_init(http_resp *response)
{
    response->status = 0;
    response->sha256[0] = '\0';
    response->crc32[0] = '\0';
    sb_init(&response->body, 512);
}

static void http_resp_free(http_resp *response)
{
    sb_free(&response->body);
}

/* ------------------------------------------------------------------ */
/* HTTP/1.0 request: explicit Content-Length, Connection: close, no    */
/* chunked encoding.  Body bytes are GBK JSON for bridge endpoints.    */
/* ------------------------------------------------------------------ */
static int http_request_full(const client_conn *conn, const char *method, const char *path,
                             const char *body, size_t body_length, int authenticated,
                             const char *content_type, const char *extra_headers,
                             http_resp *response, int timeout_ms, int force_content_length)
{
    SOCKET sock;
    sbuf request;
    sbuf raw;
    DWORD start;
    size_t header_end;
    long content_length;
    int ok;
    char chunk[4096];
    int result;

    sock = INVALID_SOCKET;
    header_end = (size_t)-1;
    content_length = -1;
    ok = 0;
    response->status = 0;
    response->sha256[0] = '\0';
    response->crc32[0] = '\0';
    if (!sb_init(&request, 1024)) {
        return -1;
    }
    if (!sb_init(&raw, 4096)) {
        sb_free(&request);
        return -1;
    }
    if (!sb_printf(&request, "%s %s HTTP/1.0\r\n", method, path)) {
        goto cleanup;
    }
    if (!sb_printf(&request, "Host: %s:%d\r\n", conn->host, conn->port)) {
        goto cleanup;
    }
    if (!sb_puts(&request, "Connection: close\r\n")) {
        goto cleanup;
    }
    if (!sb_printf(&request, "User-Agent: DSH98-Client/%s\r\n", DSH98_CLIENT_VERSION)) {
        goto cleanup;
    }
    if (authenticated && conn->token[0] != '\0') {
        if (!sb_printf(&request, "Authorization: Bearer %s\r\n", conn->token)) {
            goto cleanup;
        }
    }
    if ((body != NULL && body_length > 0) || force_content_length) {
        if (content_type == NULL) {
            content_type = "application/json; charset=gbk";
        }
        if (!sb_printf(&request, "Content-Type: %s\r\n", content_type)) {
            goto cleanup;
        }
        if (!sb_printf(&request, "Content-Length: %lu\r\n",
                       (unsigned long)body_length)) {
            goto cleanup;
        }
    }
    if (extra_headers != NULL && extra_headers[0] != '\0') {
        if (!sb_puts(&request, extra_headers)) {
            goto cleanup;
        }
    }
    if (!sb_puts(&request, "\r\n")) {
        goto cleanup;
    }
    if (body != NULL && body_length > 0) {
        if (!sb_append(&request, body, body_length)) {
            goto cleanup;
        }
    }

    sock = net_connect(conn->host, conn->port, DSH98_CONNECT_TIMEOUT_MS);
    if (sock == INVALID_SOCKET) {
        goto cleanup;
    }
    if (!net_send_all(sock, request.data, request.len, timeout_ms)) {
        goto cleanup;
    }

    start = GetTickCount();
    for (;;) {
        int remaining;
        fd_set read_set;
        struct timeval timeout;

        remaining = timeout_ms - (int)(GetTickCount() - start);
        if (remaining <= 0) {
            break;
        }
        FD_ZERO(&read_set);
        FD_SET(sock, &read_set);
        timeout.tv_sec = remaining / 1000;
        timeout.tv_usec = (remaining % 1000) * 1000;
        result = select((int)sock + 1, &read_set, NULL, NULL, &timeout);
        if (result <= 0) {
            break;
        }
        result = recv(sock, chunk, (int)sizeof(chunk), 0);
        if (result == SOCKET_ERROR) {
            int error;
            error = WSAGetLastError();
            if (error == WSAEWOULDBLOCK) {
                continue;
            }
            break;
        }
        if (result == 0) {
            break;
        }
        if (!sb_append(&raw, chunk, (size_t)result)) {
            break;
        }
        if ((long)raw.len > DSH98_MAX_RESPONSE) {
            break;
        }
        if (header_end == (size_t)-1) {
            header_end = find_header_end(raw.data, raw.len);
            if (header_end != (size_t)-1) {
                char header_block[4096];
                size_t block_length;
                char length_text[32];

                block_length = header_end;
                if (block_length >= sizeof(header_block)) {
                    block_length = sizeof(header_block) - 1;
                }
                memcpy(header_block, raw.data, block_length);
                header_block[block_length] = '\0';
                length_text[0] = '\0';
                if (header_value(header_block, "Content-Length", length_text, sizeof(length_text))) {
                    content_length = strtol(length_text, NULL, 10);
                }
                header_value(header_block, "X-Content-SHA256", response->sha256,
                             sizeof(response->sha256));
                header_value(header_block, "X-Content-CRC32", response->crc32,
                             sizeof(response->crc32));
                str_lower(response->sha256);
                str_lower(response->crc32);
                if (str_prefix_ieq(header_block, "HTTP/")) {
                    const char *space;
                    space = strchr(header_block, ' ');
                    if (space != NULL) {
                        response->status = (int)strtol(space + 1, NULL, 10);
                    }
                }
            }
        }
        if (header_end != (size_t)-1 && content_length >= 0) {
            size_t total_needed;
            total_needed = header_end + 4 + (size_t)content_length;
            if (raw.len >= total_needed) {
                break;
            }
        }
    }

    if (header_end == (size_t)-1 || response->status == 0) {
        goto cleanup;
    }
    {
        size_t body_start;
        size_t body_count;

        body_start = header_end + 4;
        if (body_start > raw.len) {
            body_start = raw.len;
        }
        body_count = raw.len - body_start;
        if (content_length >= 0 && body_count > (size_t)content_length) {
            body_count = (size_t)content_length;
        }
        if (!sb_append(&response->body, raw.data + body_start, body_count)) {
            goto cleanup;
        }
    }
    ok = 1;

cleanup:
    if (sock != INVALID_SOCKET) {
        closesocket(sock);
    }
    sb_free(&request);
    sb_free(&raw);
    return ok ? 0 : -1;
}

static int http_request(const client_conn *conn, const char *method, const char *path,
                        const char *body, size_t body_length, int authenticated,
                        http_resp *response, int timeout_ms)
{
    return http_request_full(conn, method, path, body, body_length, authenticated,
                             "application/json; charset=gbk", NULL, response,
                             timeout_ms, 0);
}

/* v1.4.0 fs.pull upload: explicit Content-Length, optional whole-file digest
 * headers on the final 256 KiB chunk, binary body. */
static int http_upload_chunk(const client_conn *conn, const char *path,
                             const char *data, size_t length,
                             const char *sha_hex, const char *crc_hex,
                             http_resp *response, int timeout_ms,
                             char *error, size_t error_size)
{
    sbuf headers;
    int result;
    char detail[256];

    error[0] = '\0';
    if (!sb_init(&headers, 256)) {
        str_copy(error, error_size, "内存不足");
        return 0;
    }
    if (sha_hex != NULL && sha_hex[0] != '\0') {
        sb_printf(&headers, "X-Content-SHA256: %s\r\n", sha_hex);
    }
    if (crc_hex != NULL && crc_hex[0] != '\0') {
        sb_printf(&headers, "X-Content-CRC32: %s\r\n", crc_hex);
    }
    result = http_request_full(conn, "POST", path, data, length, 1,
                               "application/octet-stream", headers.data, response,
                               timeout_ms, 1);
    sb_free(&headers);
    if (result != 0) {
        str_copy(error, error_size, "上传请求发送失败");
        return 0;
    }
    if (response->status != 200) {
        http_error_text(response, detail, sizeof(detail));
        str_format(error, error_size, "上传被拒绝（HTTP %d）：%s",
                   response->status, detail);
        return 0;
    }
    return 1;
}

static void http_error_text(const http_resp *response, char *error, size_t error_size)
{
    jpool pool;
    jval *root;
    const char *code;
    const char *message;

    if (error_size == 0) {
        return;
    }
    error[0] = '\0';
    ZeroMemory(&pool, sizeof(pool));
    root = NULL;
    if (response->body.data != NULL && response->body.len > 0 &&
        jparse(response->body.data, response->body.len, &pool, &root)) {
        code = jv_member_string(root, "error");
        message = jv_member_string(root, "message");
        if (code[0] != '\0') {
            if (message[0] != '\0') {
                str_format(error, error_size, "%s: %s", code, message);
            } else {
                str_copy(error, error_size, code);
            }
            error[error_size - 1] = '\0';
        }
        jpool_free(&pool);
    }
    if (error[0] == '\0') {
        str_format(error, error_size, "HTTP %d", response->status);
        error[error_size - 1] = '\0';
    }
}

/* ------------------------------------------------------------------ */
/* UDP auto discovery: DISCOVER_DSH98_HOST -> DSH98_HOST|ip:port      */
/* ------------------------------------------------------------------ */
static int discovery_probe(int udp_port, char *host_out, size_t host_size, int *port_out)
{
    SOCKET sock;
    BOOL broadcast;
    struct sockaddr_in target;
    struct sockaddr_in from;
    int from_length;
    char request[64];
    char reply[256];
    int received;
    int selected;
    int attempt;
    int found;
    fd_set read_set;
    struct timeval timeout;

    if (host_size == 0) {
        return 0;
    }
    host_out[0] = '\0';
    *port_out = 0;
    sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (sock == INVALID_SOCKET) {
        return 0;
    }
    broadcast = TRUE;
    setsockopt(sock, SOL_SOCKET, SO_BROADCAST, (const char *)&broadcast,
               (int)sizeof(broadcast));
    str_copy(request, sizeof(request), DSH98_DISCOVERY_REQUEST);
    found = 0;
    for (attempt = 0; attempt < 2 && !found; attempt++) {
        ZeroMemory(&target, sizeof(target));
        target.sin_family = AF_INET;
        target.sin_port = htons((u_short)udp_port);
        if (attempt == 0) {
            target.sin_addr.s_addr = htonl(INADDR_BROADCAST);
        } else {
            target.sin_addr.s_addr = inet_addr("127.0.0.1");
        }
        if (sendto(sock, request, (int)strlen(request), 0,
                   (struct sockaddr *)&target, (int)sizeof(target)) == SOCKET_ERROR) {
            continue;
        }
        FD_ZERO(&read_set);
        FD_SET(sock, &read_set);
        timeout.tv_sec = DSH98_DISCOVERY_WAIT_MS / 1000;
        timeout.tv_usec = (DSH98_DISCOVERY_WAIT_MS % 1000) * 1000;
        selected = select((int)sock + 1, &read_set, NULL, NULL, &timeout);
        if (selected <= 0) {
            continue;
        }
        from_length = (int)sizeof(from);
        received = recvfrom(sock, reply, (int)sizeof(reply) - 1, 0,
                            (struct sockaddr *)&from, &from_length);
        if (received <= 0) {
            continue;
        }
        reply[received] = '\0';
        if (str_starts_with(reply, DSH98_DISCOVERY_PREFIX)) {
            char *value;
            char *colon;
            char host_text[64];
            int port_text;

            value = reply + strlen(DSH98_DISCOVERY_PREFIX);
            colon = strrchr(value, ':');
            if (colon == NULL) {
                continue;
            }
            *colon = '\0';
            str_copy(host_text, sizeof(host_text), value);
            port_text = atoi(colon + 1);
            if (host_text[0] == '\0' || port_text <= 0 || port_text > 65535) {
                continue;
            }
            str_copy(host_out, host_size, host_text);
            *port_out = port_text;
            found = 1;
        }
    }
    closesocket(sock);
    return found;
}

/* Capabilities negotiated by this client (PROTO=1).  v1.4.0 adds the
 * controlled fs.pull path (device share\\ / inbox\\ -> host pulls dir) and,
 * for Milestone 2, screen.capture (minimise + GDI capture + controlled upload
 * to the host pulls dir), for a total of 10.  fs.push is still intentionally
 * not advertised: there is no free-form arbitrary-path upload surface. */
#define DSH98_CAPS_JSON \
    "[\"sys.info\",\"fs.list\",\"fs.read\",\"file.download\",\"chat\",\"diag.snapshot\"," \
    "\"proc.list\",\"diag.logs\",\"fs.pull\",\"screen.capture\"]"

static int client_json_call(const client_conn *conn, const char *path, const char *body,
                            size_t body_length, int authenticated, http_resp *response,
                            int timeout_ms, char *error, size_t error_size)
{
    int transport;

    transport = http_request(conn, "POST", path, body, body_length, authenticated, response,
                             timeout_ms);
    if (transport != 0) {
        str_copy(error, error_size, "无法连接主机");
        return DSH98_RESULT_ERROR;
    }
    if (response->status == 200) {
        return DSH98_RESULT_OK;
    }
    http_error_text(response, error, error_size);
    if (response->status == 401) {
        return DSH98_RESULT_AUTH;
    }
    if (response->status == 400 || response->status == 409 || response->status == 429) {
        return DSH98_RESULT_PAIR;
    }
    return DSH98_RESULT_ERROR;
}

/* ------------------------------------------------------------------ */
/* Pairing / registration / heartbeat / poll                          */
/* ------------------------------------------------------------------ */
static int client_pair(const client_conn *conn, const char *code, char *device_id,
                       size_t device_id_size, char *token, size_t token_size,
                       char *error, size_t error_size)
{
    sbuf body;
    http_resp response;
    jpool pool;
    jval *root;
    int result;
    int parsed;

    result = DSH98_RESULT_ERROR;
    error[0] = '\0';
    parsed = 0;
    root = NULL;
    ZeroMemory(&pool, sizeof(pool));
    if (!sb_init(&body, 512)) {
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    http_resp_init(&response);
    sb_puts(&body, "{\"code\":");
    sb_json_string(&body, code);
    sb_puts(&body, ",\"name\":");
    sb_json_string(&body, conn->device_name);
    sb_puts(&body, ",\"os\":");
    sb_json_string(&body, conn->os_name);
    sb_puts(&body, ",\"os_tier\":");
    sb_json_string(&body, g_os_tier);
    sb_printf(&body, ",\"proto\":%d,\"caps\":%s}", DSH98_PROTO_VERSION, DSH98_CAPS_JSON);

    result = client_json_call(conn, "/pair", body.data, body.len, 0, &response,
                              DSH98_HTTP_TIMEOUT_MS, error, error_size);
    if (result != DSH98_RESULT_OK) {
        if (error[0] == '\0') {
            str_copy(error, error_size, "配对失败");
        }
        goto cleanup;
    }
    if (!jparse(response.body.data, response.body.len, &pool, &root)) {
        str_copy(error, error_size, "配对响应不是有效 JSON");
        result = DSH98_RESULT_ERROR;
        goto cleanup;
    }
    parsed = 1;
    {
        const char *token_value;
        jval *device;
        const char *device_value;

        token_value = jv_member_string(root, "device_token");
        if (strlen(token_value) != 64) {
            str_copy(error, error_size, "配对响应缺少 64 位十六进制 device_token");
            result = DSH98_RESULT_ERROR;
            goto cleanup;
        }
        device = jv_member(root, "device");
        device_value = jv_member_string(device, "device_id");
        str_copy(token, token_size, token_value);
        str_copy(device_id, device_id_size, device_value);
        result = DSH98_RESULT_OK;
    }

cleanup:
    if (parsed) {
        jpool_free(&pool);
    }
    http_resp_free(&response);
    sb_free(&body);
    return result;
}

static int client_register(const client_conn *conn, char *error, size_t error_size)
{
    sbuf body;
    http_resp response;
    int result;

    error[0] = '\0';
    if (!sb_init(&body, 512)) {
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    http_resp_init(&response);
    sb_puts(&body, "{\"name\":");
    sb_json_string(&body, conn->device_name);
    sb_puts(&body, ",\"os\":");
    sb_json_string(&body, conn->os_name);
    sb_puts(&body, ",\"os_tier\":");
    sb_json_string(&body, g_os_tier);
    sb_puts(&body, ",\"runtime_mode\":");
    sb_json_string(&body, runtime_mode_text());
    sb_printf(&body, ",\"proto\":%d,\"caps\":%s}", DSH98_PROTO_VERSION, DSH98_CAPS_JSON);
    result = client_json_call(conn, "/register", body.data, body.len, 1, &response,
                              DSH98_HTTP_TIMEOUT_MS, error, error_size);
    http_resp_free(&response);
    sb_free(&body);
    return result;
}

static int client_heartbeat(const client_conn *conn, long *pending, char *error, size_t error_size)
{
    sbuf body;
    http_resp response;
    jpool pool;
    jval *root;
    int result;
    int parsed;

    error[0] = '\0';
    *pending = 0;
    parsed = 0;
    root = NULL;
    ZeroMemory(&pool, sizeof(pool));
    if (!sb_init(&body, 128)) {
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    http_resp_init(&response);
    sb_puts(&body, "{}");
    result = client_json_call(conn, "/heartbeat", body.data, body.len, 1, &response,
                              DSH98_HTTP_TIMEOUT_MS, error, error_size);
    if (result == DSH98_RESULT_OK &&
        jparse(response.body.data, response.body.len, &pool, &root)) {
        parsed = 1;
        *pending = jv_member_int(root, "pending");
    }
    if (parsed) {
        jpool_free(&pool);
    }
    http_resp_free(&response);
    sb_free(&body);
    return result;
}

static int client_ack(const client_conn *conn, const char *task_id, char *error, size_t error_size)
{
    sbuf body;
    http_resp response;
    int result;

    error[0] = '\0';
    if (!sb_init(&body, 256)) {
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    http_resp_init(&response);
    sb_puts(&body, "{\"task_id\":");
    sb_json_string(&body, task_id);
    sb_puts(&body, "}");
    result = client_json_call(conn, "/ack", body.data, body.len, 1, &response,
                              DSH98_HTTP_TIMEOUT_MS, error, error_size);
    http_resp_free(&response);
    sb_free(&body);
    return result;
}

static int client_report(const client_conn *conn, const char *task_id, const char *status,
                         const char *result_json, const char *error_text,
                         char *error, size_t error_size)
{
    sbuf body;
    http_resp response;
    int result;

    error[0] = '\0';
    if (!sb_init(&body, 512)) {
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    http_resp_init(&response);
    sb_puts(&body, "{\"task_id\":");
    sb_json_string(&body, task_id);
    sb_puts(&body, ",\"status\":");
    sb_json_string(&body, status);
    if (result_json != NULL) {
        sb_puts(&body, ",\"result\":");
        sb_puts(&body, result_json);
    }
    if (error_text != NULL && error_text[0] != '\0') {
        sb_puts(&body, ",\"error\":");
        sb_json_string(&body, error_text);
    }
    sb_puts(&body, "}");
    result = client_json_call(conn, "/result", body.data, body.len, 1, &response,
                              DSH98_HTTP_TIMEOUT_MS, error, error_size);
    http_resp_free(&response);
    sb_free(&body);
    return result;
}

static int client_poll(client_conn *conn, int *processed, char *error, size_t error_size)
{
    sbuf body;
    http_resp response;
    jpool pool;
    jval *root;
    jval *tasks;
    jval *task;
    int result;
    int parsed;

    error[0] = '\0';
    *processed = 0;
    parsed = 0;
    root = NULL;
    tasks = NULL;
    ZeroMemory(&pool, sizeof(pool));
    if (!sb_init(&body, 128)) {
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    http_resp_init(&response);
    sb_puts(&body, "{\"limit\":10}");
    result = client_json_call(conn, "/poll", body.data, body.len, 1, &response,
                              DSH98_HTTP_TIMEOUT_MS, error, error_size);
    if (result == DSH98_RESULT_OK &&
        jparse(response.body.data, response.body.len, &pool, &root)) {
        parsed = 1;
        tasks = jv_member(root, "tasks");
        if (tasks != NULL && tasks->type == JV_ARRAY) {
            jval *counted;
            long outstanding;

            outstanding = 0;
            counted = tasks->child;
            while (counted != NULL) {
                outstanding++;
                counted = counted->next;
            }
#ifndef DSH98_HEADLESS_TEST
            EnterCriticalSection(&g_state.lock);
            g_state.pending_tasks = outstanding;
            LeaveCriticalSection(&g_state.lock);
#else
            (void)outstanding;
#endif
            task = tasks->child;
            while (task != NULL) {
                int task_result;
                task_result = client_run_task(conn, task, error, error_size);
                (*processed)++;
                if (task_result == DSH98_RESULT_AUTH) {
                    result = DSH98_RESULT_AUTH;
                    break;
                }
                task = task->next;
            }
        }
    }
    if (parsed) {
        jpool_free(&pool);
    }
    http_resp_free(&response);
    sb_free(&body);
    return result;
}

/* ------------------------------------------------------------------ */
/* Task execution                                                     */
/* ------------------------------------------------------------------ */
static int task_sys_info(sbuf *result)
{
    char os_name[72];
    char version[32];
    char family[16];
    char computer[64];
    char user[80];
    char exe_dir[MAX_PATH];
    char drive[4];
    DWORD computer_size;
    DWORD user_size;
    MEMORYSTATUS memory;
    unsigned long memory_total_bytes;
    unsigned long memory_avail_bytes;
    long memory_total_mb;
    long memory_avail_mb;
    long free_mb;
    long total_mb;

    os_detect(os_name, sizeof(os_name), version, sizeof(version), family, sizeof(family));
    computer_size = (DWORD)sizeof(computer);
    computer[0] = '\0';
    GetComputerNameA(computer, &computer_size);
    user_size = (DWORD)sizeof(user);
    user[0] = '\0';
    GetUserNameA(user, &user_size);
    ZeroMemory(&memory, sizeof(memory));
    GlobalMemoryStatus(&memory);
    /* GlobalMemoryStatus returns physical memory in BYTES; bytes are the
     * stored unit and MB is derived only for reporting. */
    memory_total_bytes = (unsigned long)memory.dwTotalPhys;
    memory_avail_bytes = (unsigned long)memory.dwAvailPhys;
    memory_total_mb = bytes_to_mb(memory_total_bytes);
    memory_avail_mb = bytes_to_mb(memory_avail_bytes);
    path_exe_dir(exe_dir, sizeof(exe_dir));
    drive[0] = (exe_dir[0] == '\0') ? 'C' : exe_dir[0];
    drive[1] = ':';
    drive[2] = '\\';
    drive[3] = '\0';
    free_mb = 0;
    total_mb = 0;
    if (!disk_space_mb(drive, &free_mb, &total_mb)) {
        free_mb = 0;
        total_mb = 0;
    }

    if (!sb_puts(result, "{")) {
        return 0;
    }
    sb_puts(result, "\"os\":");
    sb_json_string(result, os_name);
    sb_puts(result, ",\"version\":");
    sb_json_string(result, version);
    sb_puts(result, ",\"family\":");
    sb_json_string(result, family);
    sb_puts(result, ",\"os_tier\":");
    sb_json_string(result, g_os_tier);
    sb_puts(result, ",\"runtime_mode\":");
    sb_json_string(result, runtime_mode_text());
    sb_puts(result, ",\"computer\":");
    sb_json_string(result, computer);
    sb_puts(result, ",\"user\":");
    sb_json_string(result, user);
    sb_printf(result, ",\"acp\":%d,\"oemcp\":%d", (int)GetACP(), (int)GetOEMCP());
    sb_printf(result, ",\"memory_total_bytes\":%lu,\"memory_avail_bytes\":%lu",
              memory_total_bytes, memory_avail_bytes);
    sb_printf(result, ",\"memory_total_mb\":%ld,\"memory_avail_mb\":%ld",
              memory_total_mb, memory_avail_mb);
    sb_printf(result, ",\"disk_free_mb\":%ld,\"disk_total_mb\":%ld", free_mb, total_mb);
    sb_printf(result, ",\"proto\":%d", DSH98_PROTO_VERSION);
    sb_puts(result, ",\"client\":");
    sb_json_string(result, "dsh98-client/" DSH98_CLIENT_VERSION);
    sb_puts(result, ",\"caps\":");
    sb_puts(result, DSH98_CAPS_JSON);
    sb_puts(result, "}");
    return 1;
}

static long count_dir_entries(const char *path)
{
    char pattern[MAX_PATH * 2];
    WIN32_FIND_DATAA entry;
    HANDLE find_handle;
    long count;

    if (strlen(path) + 4 > sizeof(pattern)) {
        return 0;
    }
    sprintf(pattern, "%s\\*", path);
    find_handle = FindFirstFileA(pattern, &entry);
    if (find_handle == INVALID_HANDLE_VALUE) {
        return 0;
    }
    count = 0;
    do {
        if (strcmp(entry.cFileName, ".") != 0 && strcmp(entry.cFileName, "..") != 0) {
            count++;
        }
    } while (FindNextFileA(find_handle, &entry));
    FindClose(find_handle);
    return count;
}

static int task_diag_snapshot(sbuf *result)
{
    char os_name[72];
    char version[32];
    char family[16];
    char exe_dir[MAX_PATH];
    char exe_path[MAX_PATH];
    char temp_dir[MAX_PATH];
    char inbox[MAX_PATH * 2];
    char share[MAX_PATH * 2];
    char ver_output[240];
    char exe_sha[65];
    char exe_crc[9];
    char drive[4];
    sbuf command_output;
    MEMORYSTATUS memory;
    unsigned long memory_total_bytes;
    unsigned long memory_avail_bytes;
    long memory_total_mb;
    long memory_avail_mb;
    long free_mb;
    long total_mb;
    int got_version;

    os_detect(os_name, sizeof(os_name), version, sizeof(version), family, sizeof(family));
    ZeroMemory(&memory, sizeof(memory));
    GlobalMemoryStatus(&memory);
    memory_total_bytes = (unsigned long)memory.dwTotalPhys;
    memory_avail_bytes = (unsigned long)memory.dwAvailPhys;
    memory_total_mb = bytes_to_mb(memory_total_bytes);
    memory_avail_mb = bytes_to_mb(memory_avail_bytes);
    temp_dir[0] = '\0';
    GetTempPathA((DWORD)sizeof(temp_dir), temp_dir);
    exe_path[0] = '\0';
    GetModuleFileNameA(NULL, exe_path, (DWORD)sizeof(exe_path));
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(inbox, sizeof(inbox), exe_dir, DSH98_INBOX_DIR);
    path_join(share, sizeof(share), exe_dir, DSH98_STAGING_DIR);
    drive[0] = (exe_dir[0] == '\0') ? 'C' : exe_dir[0];
    drive[1] = ':';
    drive[2] = '\\';
    drive[3] = '\0';
    free_mb = 0;
    total_mb = 0;
    if (!disk_space_mb(drive, &free_mb, &total_mb)) {
        free_mb = 0;
        total_mb = 0;
    }

    ver_output[0] = '\0';
    got_version = 0;
    if (!sb_init(&command_output, 256)) {
        return 0;
    }
    if (run_comspec_command("ver", &command_output, DSH98_PROCESS_WAIT_MS) &&
        command_output.len > 0) {
        size_t copy_length;
        copy_length = command_output.len;
        if (copy_length >= sizeof(ver_output)) {
            copy_length = sizeof(ver_output) - 1;
        }
        memcpy(ver_output, command_output.data, copy_length);
        ver_output[copy_length] = '\0';
        sanitize_line(ver_output);
        str_trim(ver_output);
        got_version = 1;
    }
    sb_free(&command_output);
    exe_sha[0] = '\0';
    exe_crc[0] = '\0';
    file_sha256_crc32(exe_path, exe_sha, exe_crc);

    if (!sb_puts(result, "{")) {
        return 0;
    }
    sb_puts(result, "\"os\":");
    sb_json_string(result, os_name);
    sb_puts(result, ",\"version\":");
    sb_json_string(result, version);
    sb_puts(result, ",\"family\":");
    sb_json_string(result, family);
    sb_puts(result, ",\"os_tier\":");
    sb_json_string(result, g_os_tier);
    sb_puts(result, ",\"runtime_mode\":");
    sb_json_string(result, runtime_mode_text());
    sb_printf(result, ",\"memory_load\":%ld", (long)memory.dwMemoryLoad);
    sb_printf(result, ",\"memory_total_bytes\":%lu,\"memory_avail_bytes\":%lu",
              memory_total_bytes, memory_avail_bytes);
    sb_printf(result, ",\"memory_total_mb\":%ld,\"memory_avail_mb\":%ld",
              memory_total_mb, memory_avail_mb);
    sb_printf(result, ",\"disk_free_mb\":%ld,\"disk_total_mb\":%ld", free_mb, total_mb);
    sb_puts(result, ",\"temp\":");
    sb_json_string(result, temp_dir);
    sb_puts(result, ",\"exe\":");
    sb_json_string(result, exe_path);
    sb_puts(result, ",\"inbox\":");
    sb_json_string(result, inbox);
    sb_printf(result, ",\"inbox_files\":%ld", count_dir_entries(inbox));
    sb_printf(result, ",\"share_files\":%ld", count_dir_entries(share));
    sb_printf(result, ",\"uptime_sec\":%ld", (long)(GetTickCount() / 1000UL));
    sb_puts(result, ",\"winsock\":");
    sb_json_string(result, "1.1");
    sb_printf(result, ",\"command_output_present\":%d", got_version ? 1 : 0);
    sb_puts(result, ",\"ver\":");
    sb_json_string(result, ver_output);
    sb_puts(result, ",\"exe_sha256\":");
    sb_json_string(result, exe_sha);
    sb_puts(result, ",\"exe_crc32\":");
    sb_json_string(result, exe_crc);
    sb_printf(result, ",\"tasks_done\":%ld,\"tasks_failed\":%ld",
              (long)g_state.tasks_completed, (long)g_state.tasks_failed);
    sb_puts(result, "}");
    return 1;
}

/* ------------------------------------------------------------------ */
/* proc.list (v1.3.0): ToolHelp32 snapshot + top-level window titles   */
/* ------------------------------------------------------------------ */
static void proc_row_attach_title(DWORD pid, const char *title)
{
    int index;
    char clean[160];
    size_t length;

    if (title == NULL || title[0] == '\0') {
        return;
    }
    for (index = 0; index < g_proc_row_count; index++) {
        if (g_proc_rows[index].pid != pid || g_proc_rows[index].title[0] != '\0') {
            continue;
        }
        str_copy(clean, sizeof(clean), title);
        sanitize_line(clean);
        str_trim(clean);
        if (clean[0] == '\0') {
            return;
        }
        length = strlen(clean);
        if (length > 64) {
            length = gbk_chunk_length(clean, length, 64);
            clean[length] = '\0';
        }
        str_copy(g_proc_rows[index].title, sizeof(g_proc_rows[index].title), clean);
        return;
    }
}

static BOOL CALLBACK proc_enum_window_cb(HWND hwnd, LPARAM lparam)
{
    char title[160];
    DWORD pid;
    int length;

    (void)lparam;
    if (IsWindowVisible(hwnd) == FALSE) {
        return TRUE;
    }
    length = GetWindowTextA(hwnd, title, (int)sizeof(title));
    if (length <= 0) {
        return TRUE;
    }
    title[sizeof(title) - 1] = '\0';
    pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != 0) {
        proc_row_attach_title(pid, title);
    }
    return TRUE;
}

static void proc_row_set_name(proc_row *row, const char *raw)
{
    const char *name;
    const char *cursor;
    size_t length;

    name = raw;
    cursor = raw;
    while (*cursor != '\0') {
        if (*cursor == '\\' || *cursor == '/') {
            name = cursor + 1;
        }
        cursor++;
    }
    length = strlen(name);
    if (length > sizeof(row->name) - 1) {
        length = gbk_chunk_length(name, length, sizeof(row->name) - 1);
    }
    memcpy(row->name, name, length);
    row->name[length] = '\0';
    if (row->name[0] == '\0') {
        str_copy(row->name, sizeof(row->name), "unknown");
    }
}

static int task_proc_list(sbuf *result, char *error, size_t error_size)
{
    HANDLE snapshot;
    PROCESSENTRY32 entry;
    int emitted;
    int truncated;
    size_t length;

    g_proc_row_count = 0;
    snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) {
        str_copy(error, error_size, "无法创建进程快照");
        return 0;
    }
    ZeroMemory(&entry, sizeof(entry));
    entry.dwSize = sizeof(entry);
    if (Process32First(snapshot, &entry)) {
        do {
            if (g_proc_row_count >= DSH98_PROC_MAX_ROWS) {
                break;
            }
            g_proc_rows[g_proc_row_count].pid = entry.th32ProcessID;
            entry.szExeFile[sizeof(entry.szExeFile) - 1] = '\0';
            proc_row_set_name(&g_proc_rows[g_proc_row_count], entry.szExeFile);
            g_proc_rows[g_proc_row_count].title[0] = '\0';
            g_proc_row_count++;
        } while (Process32Next(snapshot, &entry));
    }
    CloseHandle(snapshot);
    EnumWindows(proc_enum_window_cb, 0);

    truncated = 0;
    if (!sb_puts(result, "{\"os_tier\":")) {
        return 0;
    }
    sb_json_string(result, g_os_tier);
    sb_puts(result, ",\"runtime_mode\":");
    sb_json_string(result, runtime_mode_text());
    sb_printf(result, ",\"count\":%d,\"limit_bytes\":%ld,\"processes\":[",
              g_proc_row_count, (long)DSH98_PROC_LIST_MAX);
    emitted = 0;
    while (emitted < g_proc_row_count) {
        if (result->len >= (size_t)DSH98_PROC_LIST_MAX - 256) {
            truncated = 1;
            break;
        }
        if (emitted > 0) {
            sb_putc(result, ',');
        }
        sb_puts(result, "{\"name\":");
        sb_json_string(result, g_proc_rows[emitted].name);
        /* PID is emitted as a signed decimal, matching Task Manager/vmrun. */
        sb_printf(result, ",\"pid\":%ld,\"title\":", (long)g_proc_rows[emitted].pid);
        sb_json_string(result, g_proc_rows[emitted].title);
        sb_puts(result, "}");
        emitted++;
    }
    sb_printf(result, "],\"shown\":%d,\"truncated\":%d", emitted, truncated ? 1 : 0);
    length = result->len;
    sb_printf(result, ",\"bytes\":%ld}", (long)length);
    return 1;
}

/* ------------------------------------------------------------------ */
/* diag.logs (v1.3.0): read-only OS troubleshooting data               */
/* ------------------------------------------------------------------ */
typedef HANDLE (WINAPI *dsh98_open_event_log_fn)(LPCSTR, LPCSTR);
typedef BOOL (WINAPI *dsh98_read_event_log_fn)(HANDLE, DWORD, DWORD, LPVOID, DWORD,
                                               LPDWORD, LPDWORD);
typedef BOOL (WINAPI *dsh98_close_event_log_fn)(HANDLE);

static void diag_event_time(DWORD seconds, char *out, size_t size)
{
    time_t moment;
    struct tm *local;

    out[0] = '\0';
    moment = (time_t)seconds;
    local = localtime(&moment);
    if (local != NULL) {
        strftime(out, size, "%Y-%m-%d %H:%M:%S", local);
    }
}

static void diag_local_ip(sbuf *out)
{
    char host[128];
    struct hostent *entry;

    sb_puts(out, "本机 IP:");
    host[0] = '\0';
    if (gethostname(host, (int)sizeof(host)) != 0) {
        sb_puts(out, "未知");
        return;
    }
    entry = gethostbyname(host);
    if (entry == NULL || entry->h_addr_list == NULL || entry->h_length <= 0) {
        sb_puts(out, "未知");
        return;
    }
    {
        int index;
        struct in_addr address;
        int shown;
        shown = 0;
        index = 0;
        while (entry->h_addr_list[index] != NULL && index < 8) {
            memcpy(&address, entry->h_addr_list[index], sizeof(address));
            if (address.s_addr != 0UL && ((ntohl(address.s_addr) >> 24) & 0xFFUL) != 127UL) {
                if (shown > 0) {
                    sb_puts(out, ", ");
                }
                sb_puts(out, inet_ntoa(address));
                shown++;
            }
            index++;
        }
    }
}

static void diag_collect_network(sbuf *out)
{
    sbuf command_output;
    int ok;

    diag_local_ip(out);
    if (!runtime_is_nt5()) {
        /* Win9x has no ipconfig; launching COMSPEC here can surface a
         * WINOA386.MOD DOS box even with SW_HIDE.  The win9x branch only
         * reports the address obtained through pure Win32 gethostbyname()
         * plus the BOOTLOG/FAULTLOG data collected by the caller. */
        sb_puts(out, "\r\n(Win9x 仅报告本机 IP，不调用 ipconfig)");
        return;
    }
    if (!sb_init(&command_output, 512)) {
        return;
    }
    ok = run_comspec_command("ipconfig /all", &command_output, DSH98_PROCESS_WAIT_MS);
    if (ok && command_output.len > 0) {
        size_t copy_length;
        char clean[1024];
        copy_length = command_output.len;
        if (copy_length > 900) {
            copy_length = gbk_chunk_length(command_output.data, copy_length, 900);
        }
        if (copy_length > sizeof(clean) - 1) {
            copy_length = sizeof(clean) - 1;
        }
        memcpy(clean, command_output.data, copy_length);
        clean[copy_length] = '\0';
        sanitize_line(clean);
        str_trim(clean);
        if (strstr(clean, "Bad command") == NULL && strstr(clean, "不是内部") == NULL &&
            clean[0] != '\0') {
            sb_puts(out, "\r\n");
            sb_puts(out, clean);
        } else {
            sb_puts(out, "\r\n(无 ipconfig 命令，仅报告本机 IP)");
        }
    } else {
        sb_puts(out, "\r\n(网络配置命令不可用，仅报告本机 IP)");
    }
    sb_free(&command_output);
}

static void diag_append_event(sbuf *result, int index, const char *log_name,
                              const char *level, const char *source, unsigned long event_id,
                              const char *stamp, const char *summary)
{
    if (index > 0) {
        sb_putc(result, ',');
    }
    sb_puts(result, "{\"log\":");
    sb_json_string(result, log_name);
    sb_puts(result, ",\"level\":");
    sb_json_string(result, level);
    sb_puts(result, ",\"source\":");
    sb_json_string(result, source);
    sb_printf(result, ",\"event_id\":%lu,\"at\":", event_id);
    sb_json_string(result, stamp);
    sb_puts(result, ",\"summary\":");
    sb_json_string(result, summary);
    sb_puts(result, "}");
}

static size_t bounded_strlen(const char *text, size_t limit)
{
    size_t index;

    index = 0;
    while (index < limit && text[index] != '\0') {
        index++;
    }
    return index;
}

static int diag_read_nt5_events(sbuf *result, int *emitted)
{
    HMODULE module;
    dsh98_open_event_log_fn open_log;
    dsh98_read_event_log_fn read_log;
    dsh98_close_event_log_fn close_log;
    static const char *const logs[2] = {"Application", "System"};
    unsigned char buffer[16384];
    DWORD started;
    int log_index;
    int any;
    int read_calls;

    module = GetModuleHandleA("advapi32.dll");
    if (module == NULL) {
        module = LoadLibraryA("advapi32.dll");
    }
    if (module == NULL) {
        return 0;
    }
    /* Resolve the event-log imports at run time: Windows 98 advapi32 does not
     * export them, and a static import would stop the single binary from
     * loading on Win9x at all. */
    open_log = (dsh98_open_event_log_fn)(void *)GetProcAddress(module, "OpenEventLogA");
    read_log = (dsh98_read_event_log_fn)(void *)GetProcAddress(module, "ReadEventLogA");
    close_log = (dsh98_close_event_log_fn)(void *)GetProcAddress(module, "CloseEventLog");
    if (open_log == NULL || read_log == NULL || close_log == NULL) {
        return 0;
    }
    any = 0;
    read_calls = 0;
    started = GetTickCount();
    for (log_index = 0; log_index < 2; log_index++) {
        HANDLE handle;
        DWORD bytes_read;
        DWORD minimum;
        int per_log;

        handle = open_log(NULL, logs[log_index]);
        if (handle == NULL) {
            continue;
        }
        per_log = 0;
        for (;;) {
            DWORD offset;
            if (per_log >= 10 || read_calls >= 64 ||
                (GetTickCount() - started) >= 8000UL ||
                result->len >= (size_t)DSH98_DIAG_LOG_MAX_BYTES - 512) {
                break;
            }
            bytes_read = 0;
            minimum = 0;
            read_calls++;
            if (!read_log(handle, EVENTLOG_SEQUENTIAL_READ | EVENTLOG_BACKWARDS_READ, 0,
                          buffer, (DWORD)sizeof(buffer), &bytes_read, &minimum)) {
                break;
            }
            if (bytes_read == 0) {
                break;
            }
            offset = 0;
            while (offset + sizeof(EVENTLOGRECORD) <= bytes_read &&
                   per_log < 10 && read_calls <= 64 &&
                   (GetTickCount() - started) < 8000UL &&
                   result->len < (size_t)DSH98_DIAG_LOG_MAX_BYTES - 512) {
                EVENTLOGRECORD *record;
                char source_name[96];
                char summary[160];
                char stamp[40];
                const char *level;
                char *base;
                char *strings;
                size_t source_limit;
                size_t string_limit;
                size_t source_length;
                size_t record_length;

                record = (EVENTLOGRECORD *)(void *)(buffer + offset);
                record_length = (size_t)record->Length;
                if (record_length < sizeof(EVENTLOGRECORD) ||
                    offset + record_length > bytes_read) {
                    break;
                }
                if (record->EventType == EVENTLOG_ERROR_TYPE ||
                    record->EventType == EVENTLOG_WARNING_TYPE) {
                    base = (char *)record;
                    source_name[0] = '\0';
                    source_limit = record_length - sizeof(EVENTLOGRECORD);
                    source_length = bounded_strlen(base + sizeof(EVENTLOGRECORD),
                                                   source_limit);
                    if (source_length >= sizeof(source_name)) {
                        source_length = gbk_chunk_length(base + sizeof(EVENTLOGRECORD),
                                                         source_length,
                                                         sizeof(source_name) - 2);
                    }
                    memcpy(source_name, base + sizeof(EVENTLOGRECORD), source_length);
                    source_name[source_length] = '\0';
                    summary[0] = '\0';
                    string_limit = 0;
                    if (record->NumStrings > 0 &&
                        record->StringOffset >= sizeof(EVENTLOGRECORD) &&
                        record->StringOffset < record_length) {
                        strings = base + record->StringOffset;
                        string_limit = record_length - record->StringOffset;
                        source_length = bounded_strlen(strings, string_limit);
                        if (source_length > 140) {
                            source_length = gbk_chunk_length(strings, source_length, 140);
                        }
                        if (source_length >= sizeof(summary)) {
                            source_length = sizeof(summary) - 1;
                        }
                        memcpy(summary, strings, source_length);
                        summary[source_length] = '\0';
                        sanitize_line(summary);
                        str_trim(summary);
                    }
                    if (summary[0] == '\0') {
                        str_copy(summary, sizeof(summary), source_name);
                    }
                    sanitize_line(source_name);
                    diag_event_time(record->TimeGenerated, stamp, sizeof(stamp));
                    level = (record->EventType == EVENTLOG_ERROR_TYPE) ? "Error" : "Warning";
                    diag_append_event(result, *emitted, logs[log_index], level, source_name,
                                      (unsigned long)(record->EventID & 0xFFFFUL), stamp,
                                      summary);
                    (*emitted)++;
                    per_log++;
                    any++;
                }
                offset += record_length;
            }
        }
        close_log(handle);
    }
    return any;
}

static int diag_read_bootlog(sbuf *result, int *emitted)
{
    sbuf content;
    size_t offset;
    int truncated;
    int found;

    found = 0;
    if (!sb_init(&content, 4096)) {
        return 0;
    }
    truncated = 0;
    if (read_file_bytes("C:\\BOOTLOG.TXT", &content, 65536L, &truncated)) {
        offset = 0;
        while (offset < content.len && *emitted < 12 &&
               result->len < (size_t)DSH98_DIAG_LOG_MAX_BYTES - 2304) {
            size_t start;
            size_t end;
            char line[220];
            size_t length;

            start = offset;
            end = offset;
            while (end < content.len && content.data[end] != '\r' && content.data[end] != '\n') {
                end++;
            }
            length = end - start;
            if (length > sizeof(line) - 1) {
                length = sizeof(line) - 1;
            }
            memcpy(line, content.data + start, length);
            line[length] = '\0';
            sanitize_line(line);
            str_trim(line);
            if (strstr(line, "LoadFail") != NULL || strstr(line, "loadfail") != NULL) {
                diag_append_event(result, *emitted, "BOOTLOG.TXT", "LoadFail",
                                  "BOOTLOG.TXT", 0UL, "", line);
                (*emitted)++;
                found = 1;
            }
            offset = end;
            while (offset < content.len &&
                   (content.data[offset] == '\r' || content.data[offset] == '\n')) {
                offset++;
            }
        }
    }
    sb_free(&content);
    return found;
}

static int task_diag_logs(sbuf *result, char *error, size_t error_size)
{
    sbuf network;
    sbuf faultlog;
    int truncated;
    int emitted;
    int nt5;

    (void)error;
    (void)error_size;
    nt5 = runtime_is_nt5();
    if (!sb_init(&network, 1024)) {
        return 0;
    }
    if (!sb_init(&faultlog, 256)) {
        sb_free(&network);
        return 0;
    }
    diag_collect_network(&network);
    truncated = 0;
    if (!nt5) {
        read_file_bytes("C:\\FAULTLOG.TXT", &faultlog, 2048L, &truncated);
        if (faultlog.data != NULL) {
            sanitize_line(faultlog.data);
            if (faultlog.len > 1024) {
                faultlog.len = gbk_chunk_length(faultlog.data, faultlog.len, 1024);
                faultlog.data[faultlog.len] = '\0';
                truncated = 1;
            }
        }
    }
    if (!sb_puts(result, "{\"os_tier\":")) {
        sb_free(&network);
        sb_free(&faultlog);
        return 0;
    }
    sb_json_string(result, g_os_tier);
    sb_puts(result, ",\"runtime_mode\":");
    sb_json_string(result, runtime_mode_text());
    sb_printf(result, ",\"max_bytes\":%ld", (long)DSH98_DIAG_LOG_MAX_BYTES);
    sb_puts(result, ",\"network\":");
    sb_json_string_len(result, network.data != NULL ? network.data : "", network.len);
    sb_puts(result, ",\"events\":[");
    emitted = 0;
    if (nt5) {
        diag_read_nt5_events(result, &emitted);
    } else {
        diag_read_bootlog(result, &emitted);
    }
    sb_puts(result, "],\"faultlog\":");
    if (!nt5) {
        sb_json_string_len(result, faultlog.data != NULL ? faultlog.data : "", faultlog.len);
    } else {
        sb_json_string(result, "");
    }
    if (result->len >= (size_t)DSH98_DIAG_LOG_MAX_BYTES - 512) {
        truncated = 1;
    }
    sb_printf(result, ",\"event_count\":%d,\"truncated\":%d",
              emitted, truncated ? 1 : 0);
    sb_printf(result, ",\"bytes\":%ld}", (long)result->len);
    sb_free(&network);
    sb_free(&faultlog);
    return 1;
}

static int task_fs_list(jval *payload, sbuf *result, char *error, size_t error_size)
{
    char relative[260];
    char staging[MAX_PATH * 2];
    char target[MAX_PATH * 2];
    char pattern[MAX_PATH * 2];
    char exe_dir[MAX_PATH];
    WIN32_FIND_DATAA entry;
    HANDLE find_handle;
    DWORD attributes;
    long count;
    int emitted;
    const char *requested;

    requested = jv_member_string(payload, "path");
    if (!safe_rel_path(requested, relative, sizeof(relative), 1, 0)) {
        str_copy(error, error_size, "路径校验失败");
        return 0;
    }
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(staging, sizeof(staging), exe_dir, DSH98_STAGING_DIR);
    dir_ensure(staging);
    if (relative[0] == '\0') {
        str_copy(target, sizeof(target), staging);
    } else {
        char native[300];
        size_t index;
        str_copy(native, sizeof(native), relative);
        for (index = 0; native[index] != '\0'; index++) {
            if (native[index] == '/') {
                native[index] = '\\';
            }
        }
        path_join(target, sizeof(target), staging, native);
    }
    attributes = GetFileAttributesA(target);
    if (attributes == 0xFFFFFFFFUL || (attributes & FILE_ATTRIBUTE_DIRECTORY) == 0) {
        str_copy(error, error_size, "暂存目录不存在");
        return 0;
    }
    if (!sb_puts(result, "{\"path\":")) {
        return 0;
    }
    sb_json_string(result, relative);
    sb_puts(result, ",\"entries\":[");
    count = 0;
    emitted = 0;
    if (strlen(target) + 4 <= sizeof(pattern)) {
        sprintf(pattern, "%s\\*", target);
        find_handle = FindFirstFileA(pattern, &entry);
        if (find_handle != INVALID_HANDLE_VALUE) {
            do {
                if (strcmp(entry.cFileName, ".") == 0 || strcmp(entry.cFileName, "..") == 0) {
                    continue;
                }
                if (emitted > 0) {
                    sb_putc(result, ',');
                }
                sb_puts(result, "{\"name\":");
                sb_json_string(result, entry.cFileName);
                sb_printf(result, ",\"dir\":%d,\"size\":%ld}",
                          (entry.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ? 1 : 0,
                          (long)entry.nFileSizeLow);
                emitted++;
                count++;
            } while (FindNextFileA(find_handle, &entry));
            FindClose(find_handle);
        }
    }
    sb_printf(result, "],\"count\":%ld}", count);
    return 1;
}

static int task_fs_read(jval *payload, sbuf *result, char *error, size_t error_size)
{
    char relative[260];
    char staging[MAX_PATH * 2];
    char target[MAX_PATH * 2];
    char exe_dir[MAX_PATH];
    char native[300];
    sbuf content;
    size_t index;
    int truncated;
    int ok;

    if (!safe_rel_path(jv_member_string(payload, "path"), relative, sizeof(relative), 0, 1)) {
        str_copy(error, error_size, "路径校验失败");
        return 0;
    }
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(staging, sizeof(staging), exe_dir, DSH98_STAGING_DIR);
    str_copy(native, sizeof(native), relative);
    for (index = 0; native[index] != '\0'; index++) {
        if (native[index] == '/') {
            native[index] = '\\';
        }
    }
    path_join(target, sizeof(target), staging, native);
    if (!file_exists(target)) {
        str_copy(error, error_size, "暂存文件不存在");
        return 0;
    }
    if (!sb_init(&content, 4096)) {
        str_copy(error, error_size, "内存不足");
        return 0;
    }
    truncated = 0;
    ok = read_file_bytes(target, &content, (size_t)DSH98_MAX_TEXT_READ, &truncated);
    if (!ok) {
        sb_free(&content);
        str_copy(error, error_size, "暂存文件读取失败");
        return 0;
    }
    sb_puts(result, "{\"path\":");
    sb_json_string(result, relative);
    sb_printf(result, ",\"size\":%ld,\"truncated\":%d,\"content\":",
              (long)content.len, truncated ? 1 : 0);
    sb_json_string_len(result, content.data, content.len);
    sb_puts(result, "}");
    sb_free(&content);
    return 1;
}

/* v1.4.0 controlled device -> host file pull.  Only files under the local
 * share\ or inbox\ sandbox are eligible; the file is streamed in 8 KB blocks
 * into 256 KB upload chunks and the daemon re-verifies the whole-file digest
 * before it atomically publishes the copy under <data_dir>/pulls/. */
static int task_fs_pull(client_conn *conn, const char *task_id, jval *payload,
                        sbuf *result, char *error, size_t error_size)
{
    char relative[260];
    char native[300];
    char target[MAX_PATH * 2];
    char upload_path[512];
    char sha[65];
    char crc[9];
#ifndef DSH98_HEADLESS_TEST
    char status_text[200];
#endif
    unsigned char *chunk;
    FILE *in;
    sha256_ctx ctx;
    unsigned long crc_state;
    unsigned long limit;
    long size;
    long offset;
    int ok;
    size_t index;
    const char *display_name;
    http_resp response;

    error[0] = '\0';
    ok = 0;
    chunk = NULL;
    in = NULL;
    sha[0] = '\0';
    crc[0] = '\0';
    display_name = "";
    http_resp_init(&response);
    if (!safe_rel_path(jv_member_string(payload, "path"), relative, sizeof(relative), 0, 1)) {
        str_copy(error, error_size, "回传路径校验失败");
        goto cleanup;
    }
    if (!str_prefix_ieq(relative, "share/") && !str_prefix_ieq(relative, "inbox/")) {
        str_copy(error, error_size, "回传路径必须在 share 或 inbox 沙箱内");
        goto cleanup;
    }
    str_copy(native, sizeof(native), relative);
    for (index = 0; native[index] != '\0'; index++) {
        if (native[index] == '/') {
            native[index] = '\\';
        }
        if (native[index] == '\\') {
            display_name = native + index + 1;
        }
    }
    if (!path_join_checked(target, sizeof(target), conn->base_dir, native)) {
        str_copy(error, error_size, "回传目标路径过长");
        goto cleanup;
    }
    limit = runtime_is_nt5() ? DSH98_PUSH_LIMIT_NT5 : DSH98_PUSH_LIMIT_WIN9X;
    in = fopen(target, "rb");
    if (in == NULL) {
        str_copy(error, error_size, "回传源文件不存在或无法读取");
        goto cleanup;
    }
    if (fseek(in, 0, SEEK_END) != 0) {
        str_copy(error, error_size, "无法读取回传文件大小");
        goto cleanup;
    }
    size = ftell(in);
    if (size < 0) {
        str_copy(error, error_size, "无法读取回传文件大小");
        goto cleanup;
    }
    if ((unsigned long)size > limit) {
        str_format(error, error_size, "回传文件超过当前设备上限（%lu 字节）", limit);
        goto cleanup;
    }
    if (fseek(in, 0, SEEK_SET) != 0) {
        str_copy(error, error_size, "无法重新定位回传文件");
        goto cleanup;
    }
    chunk = (unsigned char *)malloc((size_t)DSH98_UPLOAD_CHUNK);
    if (chunk == NULL) {
        str_copy(error, error_size, "内存不足");
        goto cleanup;
    }
    sha256_init(&ctx);
    crc_state = 0xFFFFFFFFUL;
    offset = 0;
    if (size == 0) {
        unsigned char digest[32];

        sha256_final(&ctx, digest);
        hex_encode(digest, 32, sha);
        sprintf(crc, "%08lx", crc32_finish(crc_state));
        sb_reset(&response.body);
        sprintf(upload_path, "/upload?task_id=%s&offset=0&total=0", task_id);
        if (!http_upload_chunk(conn, upload_path, (const char *)chunk, 0,
                               sha, crc, &response, DSH98_DOWNLOAD_TIMEOUT_MS,
                               error, error_size)) {
            goto cleanup;
        }
        ok = 1;
    }
    while (offset < size) {
        long want;
        long got;
        int final_chunk;

        want = size - offset;
        if (want > DSH98_UPLOAD_CHUNK) {
            want = DSH98_UPLOAD_CHUNK;
        }
        got = 0;
        while (got < want) {
            size_t want_read;
            size_t n;

            want_read = (size_t)(want - got);
            if (want_read > DSH98_UPLOAD_BUF) {
                want_read = DSH98_UPLOAD_BUF;
            }
            n = fread(chunk + got, 1, want_read, in);
            if (n == 0) {
                break;
            }
            sha256_update(&ctx, chunk + got, n);
            crc_state = crc32_update(crc_state, chunk + got, n);
            got += (long)n;
        }
        if (got != want) {
            str_copy(error, error_size, "读取回传文件失败");
            goto cleanup;
        }
        final_chunk = (offset + got >= size) ? 1 : 0;
        if (final_chunk) {
            unsigned char digest[32];

            sha256_final(&ctx, digest);
            hex_encode(digest, 32, sha);
            sprintf(crc, "%08lx", crc32_finish(crc_state));
        }
        sb_reset(&response.body);
        sprintf(upload_path, "/upload?task_id=%s&offset=%ld&total=%ld",
                task_id, offset, size);
        if (!http_upload_chunk(conn, upload_path, (const char *)chunk, (size_t)got,
                               final_chunk ? sha : NULL, final_chunk ? crc : NULL,
                               &response, DSH98_DOWNLOAD_TIMEOUT_MS,
                               error, error_size)) {
            goto cleanup;
        }
        offset += got;
#ifndef DSH98_HEADLESS_TEST
        {
            unsigned long sent_tenths;
            unsigned long total_tenths;
            unsigned long sent_kb;
            unsigned long total_kb;
            unsigned long percent;

            sent_tenths = ((unsigned long)offset * 10UL) / 1048576UL;
            total_tenths = ((unsigned long)size * 10UL) / 1048576UL;
            sent_kb = (unsigned long)offset / 1024UL;
            total_kb = (unsigned long)size / 1024UL;
            if (total_kb == 0UL) {
                total_kb = 1UL;
            }
            percent = (sent_kb * 100UL) / total_kb;
            if (percent > 100UL) {
                percent = 100UL;
            }
            str_format(status_text, sizeof(status_text),
                       "正在发送: %s (%lu.%lu/%lu.%lu MB - %lu%%)",
                       display_name, sent_tenths / 10UL, sent_tenths % 10UL,
                       total_tenths / 10UL, total_tenths % 10UL, percent);
            state_set_status(status_text);
        }
#endif
    }
    sb_puts(result, "{\"path\":");
    sb_json_string(result, relative);
    sb_printf(result, ",\"size\":%ld,\"sha256\":", size);
    sb_json_string(result, sha);
    sb_puts(result, ",\"crc32\":");
    sb_json_string(result, crc);
    sb_puts(result, ",\"verified\":true}");
    ok = 1;

cleanup:
    if (in != NULL) {
        fclose(in);
    }
    if (chunk != NULL) {
        free(chunk);
    }
    http_resp_free(&response);
    return ok;
}

/* ------------------------------------------------------------------ */
/* v1.4.0 Milestone 2: direct chunk upload (toolbox outbox/screenshot) */
/*                                                                    */
/* The host /upload endpoint accepts ?name=<safe name> for uploads    */
/* initiated by the device itself (no host queued task) and keeps the */
/* same 256 KiB chunk, SHA-256/CRC32 and atomic rename contract.      */
/* ------------------------------------------------------------------ */
static int client_upload_direct(const client_conn *conn, const char *local_path,
                                const char *upload_name,
                                long *size_out, char *sha_out, char *crc_out,
                                char *saved_name_out, size_t saved_name_size,
                                char *saved_path_out, size_t saved_path_size,
                                char *error, size_t error_size)
{
    char encoded_name[480];
    char upload_path[1024];
    char sha[65];
    char crc[9];
#ifndef DSH98_HEADLESS_TEST
    char status_text[200];
#endif
    unsigned char *chunk;
    FILE *in;
    sha256_ctx ctx;
    unsigned long crc_state;
    unsigned long limit;
    long size;
    long offset;
    int ok;
    int parsed;
    jpool pool;
    jval *root;
    http_resp response;

    error[0] = '\0';
    *size_out = 0;
    sha_out[0] = '\0';
    crc_out[0] = '\0';
    saved_name_out[0] = '\0';
    saved_path_out[0] = '\0';
    ok = 0;
    parsed = 0;
    root = NULL;
    chunk = NULL;
    in = NULL;
    sha[0] = '\0';
    crc[0] = '\0';
    ZeroMemory(&pool, sizeof(pool));
    http_resp_init(&response);
    if (upload_name == NULL || !safe_inbox_name(upload_name)) {
        str_copy(error, error_size, "上传文件名不合法");
        goto cleanup;
    }
    if (!url_encode_path(upload_name, encoded_name, sizeof(encoded_name))) {
        str_copy(error, error_size, "上传文件名 URL 编码失败");
        goto cleanup;
    }
    limit = runtime_is_nt5() ? DSH98_PUSH_LIMIT_NT5 : DSH98_PUSH_LIMIT_WIN9X;
    in = fopen(local_path, "rb");
    if (in == NULL) {
        str_copy(error, error_size, "上传源文件不存在或无法读取");
        goto cleanup;
    }
    if (fseek(in, 0, SEEK_END) != 0) {
        str_copy(error, error_size, "无法读取上传文件大小");
        goto cleanup;
    }
    size = ftell(in);
    if (size < 0) {
        str_copy(error, error_size, "无法读取上传文件大小");
        goto cleanup;
    }
    if ((unsigned long)size > limit) {
        str_format(error, error_size, "上传文件超过当前设备上限（%lu 字节）", limit);
        goto cleanup;
    }
    if (fseek(in, 0, SEEK_SET) != 0) {
        str_copy(error, error_size, "无法重新定位上传文件");
        goto cleanup;
    }
    chunk = (unsigned char *)malloc((size_t)DSH98_UPLOAD_CHUNK);
    if (chunk == NULL) {
        str_copy(error, error_size, "内存不足");
        goto cleanup;
    }
    sha256_init(&ctx);
    crc_state = 0xFFFFFFFFUL;
    offset = 0;
    if (size == 0) {
        unsigned char digest[32];

        sha256_final(&ctx, digest);
        hex_encode(digest, 32, sha);
        sprintf(crc, "%08lx", crc32_finish(crc_state));
        sb_reset(&response.body);
        sprintf(upload_path, "/upload?name=%s&offset=0&total=0", encoded_name);
        if (!http_upload_chunk(conn, upload_path, (const char *)chunk, 0,
                               sha, crc, &response, DSH98_DOWNLOAD_TIMEOUT_MS,
                               error, error_size)) {
            goto cleanup;
        }
        parsed = jparse(response.body.data, response.body.len, &pool, &root);
        if (!parsed) {
            str_copy(error, error_size, "上传响应不是有效 JSON");
            goto cleanup;
        }
    }
    while (offset < size) {
        long want;
        long got;
        int final_chunk;

        want = size - offset;
        if (want > DSH98_UPLOAD_CHUNK) {
            want = DSH98_UPLOAD_CHUNK;
        }
        got = 0;
        while (got < want) {
            size_t want_read;
            size_t n;

            want_read = (size_t)(want - got);
            if (want_read > DSH98_UPLOAD_BUF) {
                want_read = DSH98_UPLOAD_BUF;
            }
            n = fread(chunk + got, 1, want_read, in);
            if (n == 0) {
                break;
            }
            sha256_update(&ctx, chunk + got, n);
            crc_state = crc32_update(crc_state, chunk + got, n);
            got += (long)n;
        }
        if (got != want) {
            str_copy(error, error_size, "读取上传文件失败");
            goto cleanup;
        }
        final_chunk = (offset + got >= size) ? 1 : 0;
        if (final_chunk) {
            unsigned char digest[32];

            sha256_final(&ctx, digest);
            hex_encode(digest, 32, sha);
            sprintf(crc, "%08lx", crc32_finish(crc_state));
        }
        sb_reset(&response.body);
        sprintf(upload_path, "/upload?name=%s&offset=%ld&total=%ld",
                encoded_name, offset, size);
        if (!http_upload_chunk(conn, upload_path, (const char *)chunk, (size_t)got,
                               final_chunk ? sha : NULL, final_chunk ? crc : NULL,
                               &response, DSH98_DOWNLOAD_TIMEOUT_MS,
                               error, error_size)) {
            goto cleanup;
        }
        if (final_chunk) {
            parsed = jparse(response.body.data, response.body.len, &pool, &root);
            if (!parsed) {
                str_copy(error, error_size, "上传响应不是有效 JSON");
                goto cleanup;
            }
        }
        offset += got;
#ifndef DSH98_HEADLESS_TEST
        {
            unsigned long sent_tenths;
            unsigned long total_tenths;
            unsigned long sent_kb;
            unsigned long total_kb;
            unsigned long percent;

            sent_tenths = ((unsigned long)offset * 10UL) / 1048576UL;
            total_tenths = ((unsigned long)size * 10UL) / 1048576UL;
            sent_kb = (unsigned long)offset / 1024UL;
            total_kb = (unsigned long)size / 1024UL;
            if (total_kb == 0UL) {
                total_kb = 1UL;
            }
            percent = (sent_kb * 100UL) / total_kb;
            if (percent > 100UL) {
                percent = 100UL;
            }
            str_format(status_text, sizeof(status_text),
                       "正在上传: %s (%lu.%lu/%lu.%lu MB - %lu%%)",
                       upload_name, sent_tenths / 10UL, sent_tenths % 10UL,
                       total_tenths / 10UL, total_tenths % 10UL, percent);
            state_set_status(status_text);
        }
#endif
    }
    {
        const char *saved_name;
        const char *saved_path;
        const char *server_sha;
        const char *server_crc;

        saved_name = jv_member_string(root, "name");
        saved_path = jv_member_string(root, "path");
        server_sha = jv_member_string(root, "sha256");
        server_crc = jv_member_string(root, "crc32");
        if (saved_name[0] == '\0' || saved_path[0] == '\0') {
            str_copy(error, error_size, "上传响应缺少宿主机保存路径");
            goto cleanup;
        }
        if (server_sha[0] != '\0' && !str_ieq(server_sha, sha)) {
            str_copy(error, error_size, "宿主机校验的 SHA-256 与本地不一致");
            goto cleanup;
        }
        if (server_crc[0] != '\0' && !str_ieq(server_crc, crc)) {
            str_copy(error, error_size, "宿主机校验的 CRC32 与本地不一致");
            goto cleanup;
        }
        str_copy(saved_name_out, saved_name_size, saved_name);
        str_copy(saved_path_out, saved_path_size, saved_path);
    }
    *size_out = size;
    str_copy(sha_out, 65, sha);
    str_copy(crc_out, 9, crc);
    ok = 1;

cleanup:
    if (parsed) {
        jpool_free(&pool);
    }
    if (in != NULL) {
        fclose(in);
    }
    if (chunk != NULL) {
        free(chunk);
    }
    http_resp_free(&response);
    return ok;
}

/* ------------------------------------------------------------------ */
/* v1.4.0 Milestone 2: full-screen GDI capture to a standard BMP      */
/* ------------------------------------------------------------------ */
typedef struct screen_shot {
    char name[DSH98_SHOT_NAME_MAX];
    char device_path[160];
    char full_path[MAX_PATH * 2];
    long size;
    int width;
    int height;
    int bpp;
} screen_shot;

static void bmp_put_u16(unsigned char *target, unsigned long value)
{
    target[0] = (unsigned char)(value & 0xFFUL);
    target[1] = (unsigned char)((value >> 8) & 0xFFUL);
}

static void bmp_put_u32(unsigned char *target, unsigned long value)
{
    target[0] = (unsigned char)(value & 0xFFUL);
    target[1] = (unsigned char)((value >> 8) & 0xFFUL);
    target[2] = (unsigned char)((value >> 16) & 0xFFUL);
    target[3] = (unsigned char)((value >> 24) & 0xFFUL);
}

static int screen_save_bmp(const char *inbox_dir, screen_shot *shot,
                           char *error, size_t error_size)
{
    char part_path[MAX_PATH * 2 + 8];
    char target_path[MAX_PATH * 2];
    char base_name[DSH98_SHOT_NAME_MAX];
    unsigned char header[54];
    unsigned char palette[1024];
    unsigned char *row_buffer;
    unsigned char *source;
    BITMAPINFO *info;
    HDC screen_dc;
    HDC memory_dc;
    HBITMAP bitmap;
    HGDIOBJ old_bitmap;
    FILE *out;
    SYSTEMTIME stamp;
    int width;
    int height;
    unsigned long pixel_bytes;
    unsigned long row_bytes;
    unsigned long file_size;
    int bpp;
    int out_width;
    int out_height;
    int scale;
    int x;
    int y;
    int suffix;
    int found_name;
    int ok;

    error[0] = '\0';
    ok = 0;
    screen_dc = NULL;
    memory_dc = NULL;
    bitmap = NULL;
    old_bitmap = NULL;
    info = NULL;
    source = NULL;
    row_buffer = NULL;
    out = NULL;
    width = GetSystemMetrics(SM_CXSCREEN);
    height = GetSystemMetrics(SM_CYSCREEN);
    if (width <= 0 || height <= 0 || width > 16384 || height > 16384) {
        str_copy(error, error_size, "无法获取有效的屏幕尺寸");
        return 0;
    }
    pixel_bytes = (unsigned long)width * (unsigned long)height * 4UL;
    if (pixel_bytes > 64UL * 1024UL * 1024UL) {
        str_copy(error, error_size, "屏幕尺寸过大，无法在内存中抓取");
        return 0;
    }
    source = (unsigned char *)malloc((size_t)pixel_bytes);
    info = (BITMAPINFO *)malloc(sizeof(BITMAPINFOHEADER) + sizeof(RGBQUAD) * 2);
    if (source == NULL || info == NULL) {
        str_copy(error, error_size, "内存不足，无法抓取屏幕");
        goto cleanup;
    }
    ZeroMemory(source, (size_t)pixel_bytes);
    ZeroMemory(info, sizeof(BITMAPINFOHEADER) + sizeof(RGBQUAD) * 2);
    info->bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    info->bmiHeader.biWidth = width;
    info->bmiHeader.biHeight = height;
    info->bmiHeader.biPlanes = 1;
    info->bmiHeader.biBitCount = 32;
    info->bmiHeader.biCompression = BI_RGB;

    screen_dc = GetDC(NULL);
    if (screen_dc == NULL) {
        str_copy(error, error_size, "无法获取屏幕设备上下文");
        goto cleanup;
    }
    memory_dc = CreateCompatibleDC(screen_dc);
    if (memory_dc == NULL) {
        str_copy(error, error_size, "无法创建内存设备上下文");
        goto cleanup;
    }
    bitmap = CreateCompatibleBitmap(screen_dc, width, height);
    if (bitmap == NULL) {
        str_copy(error, error_size, "无法创建屏幕位图");
        goto cleanup;
    }
    old_bitmap = SelectObject(memory_dc, bitmap);
    if (!BitBlt(memory_dc, 0, 0, width, height, screen_dc, 0, 0, SRCCOPY)) {
        str_copy(error, error_size, "屏幕抓取 BitBlt 失败");
        goto cleanup;
    }
    /* GetDIBits requires hbm NOT to be selected into any DC.  Restore the
     * previous bitmap before reading pixels so Win98/XP GDI behaviour is
     * defined (otherwise the capture can fail, return black or corrupt). */
    if (old_bitmap != NULL) {
        SelectObject(memory_dc, old_bitmap);
        old_bitmap = NULL;
    }
    if (GetDIBits(memory_dc, bitmap, 0, (UINT)height, source, info, DIB_RGB_COLORS) == 0) {
        str_copy(error, error_size, "屏幕像素读取 GetDIBits 失败");
        goto cleanup;
    }

    /* Win98 stays below the 2 MiB pull ceiling: 24-bit first, then 16-bit
     * (RGB555) and finally a 216-colour 8-bit palette.  If even the 8-bit
     * image is too large, shrink by integer nearest-neighbour steps. */
    bpp = 24;
    out_width = width;
    out_height = height;
    scale = 1;
    if (!runtime_is_nt5()) {
        row_bytes = (((unsigned long)width * 3UL) + 3UL) & ~3UL;
        file_size = 54UL + row_bytes * (unsigned long)height;
        if (file_size > DSH98_BMP_SOFT_LIMIT) {
            bpp = 16;
            row_bytes = (((unsigned long)width * 2UL) + 3UL) & ~3UL;
            file_size = 54UL + row_bytes * (unsigned long)height;
            if (file_size > DSH98_BMP_WIN9X_LIMIT) {
                bpp = 8;
            }
        }
    }
    if (bpp == 8) {
        for (;;) {
            row_bytes = (((unsigned long)out_width) + 3UL) & ~3UL;
            file_size = 14UL + 40UL + 1024UL + row_bytes * (unsigned long)out_height;
            if (file_size <= DSH98_BMP_WIN9X_LIMIT) {
                break;
            }
            if (out_width <= 32 || out_height <= 32 || scale >= 8) {
                str_copy(error, error_size, "截图体积超过 Win98 2 MiB 限制");
                goto cleanup;
            }
            scale *= 2;
            out_width = (width + scale - 1) / scale;
            out_height = (height + scale - 1) / scale;
        }
    } else {
        out_width = width;
        out_height = height;
    }
    if (bpp == 24) {
        row_bytes = (((unsigned long)out_width * 3UL) + 3UL) & ~3UL;
        file_size = 54UL + row_bytes * (unsigned long)out_height;
    } else if (bpp == 16) {
        row_bytes = (((unsigned long)out_width * 2UL) + 3UL) & ~3UL;
        file_size = 54UL + row_bytes * (unsigned long)out_height;
    } else {
        row_bytes = (((unsigned long)out_width) + 3UL) & ~3UL;
        file_size = 14UL + 40UL + 1024UL + row_bytes * (unsigned long)out_height;
    }
    row_buffer = (unsigned char *)malloc((size_t)row_bytes);
    if (row_buffer == NULL) {
        str_copy(error, error_size, "内存不足，无法构造 BMP 行");
        goto cleanup;
    }

    GetLocalTime(&stamp);
    found_name = 0;
    for (suffix = 1; suffix <= 99 && !found_name; suffix++) {
        if (suffix == 1) {
            sprintf(base_name, "shot_%04d%02d%02d_%02d%02d%02d.bmp",
                    (int)stamp.wYear, (int)stamp.wMonth, (int)stamp.wDay,
                    (int)stamp.wHour, (int)stamp.wMinute, (int)stamp.wSecond);
        } else {
            sprintf(base_name, "shot_%04d%02d%02d_%02d%02d%02d_%d.bmp",
                    (int)stamp.wYear, (int)stamp.wMonth, (int)stamp.wDay,
                    (int)stamp.wHour, (int)stamp.wMinute, (int)stamp.wSecond,
                    suffix);
        }
        if (!path_join_checked(target_path, sizeof(target_path), inbox_dir, base_name)) {
            str_copy(error, error_size, "截图目标路径过长");
            goto cleanup;
        }
        if (!file_exists(target_path)) {
            found_name = 1;
        }
    }
    if (!found_name) {
        str_copy(error, error_size, "无法为截图分配唯一文件名");
        goto cleanup;
    }
    sprintf(part_path, "%s.part", target_path);
    ZeroMemory(header, sizeof(header));
    header[0] = 'B';
    header[1] = 'M';
    bmp_put_u32(header + 2, file_size);
    bmp_put_u32(header + 10, (bpp == 8) ? 1078UL : 54UL);
    bmp_put_u32(header + 14, 40UL);
    bmp_put_u32(header + 18, (unsigned long)out_width);
    bmp_put_u32(header + 22, (unsigned long)out_height);
    bmp_put_u16(header + 26, 1UL);
    bmp_put_u16(header + 28, (unsigned long)bpp);
    bmp_put_u32(header + 30, 0UL);
    bmp_put_u32(header + 34, row_bytes * (unsigned long)out_height);
    if (bpp == 8) {
        int r_index;
        int g_index;
        int b_index;
        int pal_index;

        ZeroMemory(palette, sizeof(palette));
        pal_index = 0;
        for (r_index = 0; r_index < 6; r_index++) {
            for (g_index = 0; g_index < 6; g_index++) {
                for (b_index = 0; b_index < 6; b_index++) {
                    palette[pal_index * 4 + 0] = (unsigned char)(b_index * 51);
                    palette[pal_index * 4 + 1] = (unsigned char)(g_index * 51);
                    palette[pal_index * 4 + 2] = (unsigned char)(r_index * 51);
                    palette[pal_index * 4 + 3] = 0;
                    pal_index++;
                }
            }
        }
        for (pal_index = 216; pal_index < 256; pal_index++) {
            unsigned char grey;

            grey = (unsigned char)(((pal_index - 216) * 255) / 39);
            palette[pal_index * 4 + 0] = grey;
            palette[pal_index * 4 + 1] = grey;
            palette[pal_index * 4 + 2] = grey;
            palette[pal_index * 4 + 3] = 0;
        }
        bmp_put_u32(header + 46, 256UL);
    }
    out = fopen(part_path, "wb");
    if (out == NULL) {
        str_copy(error, error_size, "无法创建截图临时文件");
        goto cleanup;
    }
    if (fwrite(header, 1, 54, out) != 54) {
        str_copy(error, error_size, "写入 BMP 头失败");
        goto cleanup;
    }
    if (bpp == 8) {
        if (fwrite(palette, 1, sizeof(palette), out) != sizeof(palette)) {
            str_copy(error, error_size, "写入 BMP 调色板失败");
            goto cleanup;
        }
    }
    for (y = 0; y < out_height; y++) {
        unsigned char *source_row;
        int source_y;

        ZeroMemory(row_buffer, (size_t)row_bytes);
        source_y = y * scale;
        if (source_y >= height) {
            source_y = height - 1;
        }
        source_row = source + (size_t)source_y * (size_t)width * 4U;
        for (x = 0; x < out_width; x++) {
            int source_x;
            unsigned char blue;
            unsigned char green;
            unsigned char red;

            source_x = x * scale;
            if (source_x >= width) {
                source_x = width - 1;
            }
            blue = source_row[source_x * 4 + 0];
            green = source_row[source_x * 4 + 1];
            red = source_row[source_x * 4 + 2];
            if (bpp == 24) {
                row_buffer[x * 3 + 0] = blue;
                row_buffer[x * 3 + 1] = green;
                row_buffer[x * 3 + 2] = red;
            } else if (bpp == 16) {
                unsigned long value;

                value = (((unsigned long)(red >> 3)) << 10) |
                        (((unsigned long)(green >> 3)) << 5) |
                        ((unsigned long)(blue >> 3));
                row_buffer[x * 2 + 0] = (unsigned char)(value & 0xFFUL);
                row_buffer[x * 2 + 1] = (unsigned char)((value >> 8) & 0xFFUL);
            } else {
                int r6;
                int g6;
                int b6;
                int index;

                r6 = (int)(((unsigned long)red * 5UL) / 255UL);
                g6 = (int)(((unsigned long)green * 5UL) / 255UL);
                b6 = (int)(((unsigned long)blue * 5UL) / 255UL);
                index = r6 * 36 + g6 * 6 + b6;
                row_buffer[x] = (unsigned char)index;
            }
        }
        if (fwrite(row_buffer, 1, (size_t)row_bytes, out) != (size_t)row_bytes) {
            str_copy(error, error_size, "写入 BMP 像素失败");
            goto cleanup;
        }
    }
    fflush(out);
    fclose(out);
    out = NULL;
    if (!MoveFileA(part_path, target_path)) {
        DeleteFileA(part_path);
        str_copy(error, error_size, "写入截图文件失败（改名失败）");
        goto cleanup;
    }
    str_copy(shot->name, sizeof(shot->name), base_name);
    str_format(shot->device_path, sizeof(shot->device_path), "inbox/%s", base_name);
    str_copy(shot->full_path, sizeof(shot->full_path), target_path);
    shot->size = (long)file_size;
    shot->width = out_width;
    shot->height = out_height;
    shot->bpp = bpp;
    ok = 1;

cleanup:
    if (out != NULL) {
        fclose(out);
        DeleteFileA(part_path);
    }
    if (row_buffer != NULL) {
        free(row_buffer);
    }
    if (source != NULL) {
        free(source);
    }
    if (info != NULL) {
        free(info);
    }
    if (memory_dc != NULL) {
        if (old_bitmap != NULL) {
            SelectObject(memory_dc, old_bitmap);
        }
        DeleteDC(memory_dc);
    }
    if (bitmap != NULL) {
        DeleteObject(bitmap);
    }
    if (screen_dc != NULL) {
        ReleaseDC(NULL, screen_dc);
    }
    if (!ok && error[0] == '\0') {
        str_copy(error, error_size, "屏幕截图失败");
    }
    return ok;
}

/* Ask the UI thread (which owns the window and its message queue) to perform
 * a minimize/restore.  The worker never calls ShowWindow/SetForegroundWindow
 * directly; it waits on an event with a bounded timeout so a non-pumping UI
 * thread can never deadlock the capture task. */
static int ui_request_window_action(HWND hwnd, int action, int timeout_ms)
{
    DWORD started;

    if (hwnd == NULL || !IsWindow(hwnd) || g_ui_action_event == NULL) {
        return 0;
    }
    ResetEvent(g_ui_action_event);
    if (!PostMessageA(hwnd, DSH98_WM_UI_ACTION, (WPARAM)action, 0)) {
        return 0;
    }
    started = GetTickCount();
    for (;;) {
        if (!IsWindow(hwnd)) {
            return 0;
        }
        if (WaitForSingleObject(g_ui_action_event, 25) == WAIT_OBJECT_0) {
            return 1;
        }
        if ((GetTickCount() - started) >= (DWORD)timeout_ms) {
            return 0;
        }
    }
}

/* Minimise the client window, let the desktop repaint, capture the full
 * screen to inbox\shot_*.bmp, restore the window, then push the BMP to the
 * host pulls directory through the 256 KiB chunk channel. */
static int client_capture_screen_upload(client_conn *conn, screen_shot *shot,
                                        char *host_path, size_t host_path_size,
                                        char *host_name, size_t host_name_size,
                                        char *sha, size_t sha_size,
                                        char *crc, size_t crc_size,
                                        long *uploaded_size,
                                        char *error, size_t error_size)
{
    char inbox[MAX_PATH * 2];
    int ok;
    int minimized;

    error[0] = '\0';
    ok = 0;
    minimized = 0;
    (void)sha_size;
    (void)crc_size;
    host_path[0] = '\0';
    host_name[0] = '\0';
    sha[0] = '\0';
    crc[0] = '\0';
    *uploaded_size = 0;
    path_join(inbox, sizeof(inbox), conn->base_dir, DSH98_INBOX_DIR);
    if (!dir_ensure(inbox)) {
        str_copy(error, error_size, "无法创建 inbox 目录");
        return 0;
    }
    if (g_main_hwnd != NULL && IsWindow(g_main_hwnd)) {
        if (ui_request_window_action(g_main_hwnd, DSH98_UI_ACTION_MINIMIZE, 2000)) {
            minimized = 1;
            state_logf("已最小化客户端窗口，等待桌面重绘后抓取全屏");
            Sleep(300);
        } else {
            state_logf("界面线程未确认最小化请求，跳过最小化直接抓取全屏");
        }
    }
    if (!screen_save_bmp(inbox, shot, error, error_size)) {
        goto cleanup;
    }
    if (minimized) {
        minimized = 0;
        if (ui_request_window_action(g_main_hwnd, DSH98_UI_ACTION_RESTORE, 2000)) {
            state_logf("屏幕抓取完成，已恢复客户端窗口");
        } else {
            state_logf("恢复客户端窗口请求超时");
        }
    }
    if (!client_upload_direct(conn, shot->full_path, shot->name,
                              uploaded_size, sha, crc,
                              host_name, host_name_size,
                              host_path, host_path_size,
                              error, error_size)) {
        goto cleanup;
    }
    ok = 1;

cleanup:
    if (minimized && g_main_hwnd != NULL && IsWindow(g_main_hwnd)) {
        ui_request_window_action(g_main_hwnd, DSH98_UI_ACTION_RESTORE, 2000);
        minimized = 0;
    }
    return ok;
}

static int task_screen_capture(client_conn *conn, sbuf *result,
                               char *error, size_t error_size)
{
    screen_shot shot;
    char host_path[MAX_PATH * 2];
    char host_name[DSH98_SHOT_NAME_MAX + 16];
    char sha[65];
    char crc[9];
    long uploaded_size;

    ZeroMemory(&shot, sizeof(shot));
    if (!client_capture_screen_upload(conn, &shot,
                                      host_path, sizeof(host_path),
                                      host_name, sizeof(host_name),
                                      sha, sizeof(sha), crc, sizeof(crc),
                                      &uploaded_size, error, error_size)) {
        return 0;
    }
    sb_puts(result, "{\"name\":");
    sb_json_string(result, host_name);
    sb_puts(result, ",\"device_path\":");
    sb_json_string(result, shot.device_path);
    sb_puts(result, ",\"path\":");
    sb_json_string(result, host_path);
    sb_puts(result, ",\"saved_path\":");
    sb_json_string(result, host_path);
    sb_printf(result, ",\"size\":%ld,\"width\":%d,\"height\":%d,\"bpp\":%d",
              uploaded_size, shot.width, shot.height, shot.bpp);
    sb_puts(result, ",\"sha256\":");
    sb_json_string(result, sha);
    sb_puts(result, ",\"crc32\":");
    sb_json_string(result, crc);
    sb_puts(result, ",\"verified\":true}");
    return 1;
}

static int task_file_download(client_conn *conn, const char *task_id, jval *payload,
                              sbuf *result, char *error, size_t error_size)
{
    char name[140];
    char declared[300];
    char expected[300];
    char url_path[2048];
    char sha[65];
    char crc[9];
    long size;
    int overwrite;
    int ok;

    str_copy(name, sizeof(name), jv_member_string(payload, "name"));
    url_path[0] = '\0';
    if (!safe_inbox_name(name)) {
        str_copy(error, error_size, "inbox 文件名校验失败");
        return 0;
    }
    if (jv_member_string(payload, "path")[0] == '\0') {
        sprintf(declared, "inbox/%s", name);
    } else if (!safe_rel_path(jv_member_string(payload, "path"), declared, sizeof(declared), 0, 1)) {
        str_copy(error, error_size, "下载目标路径不在 inbox 沙箱内");
        return 0;
    }
    sprintf(expected, "inbox/%s", name);
    if (!str_ieq(declared, expected)) {
        str_copy(error, error_size, "下载目标路径不在 inbox 沙箱内");
        return 0;
    }
    overwrite = jv_bool(jv_member(payload, "overwrite"));
    if (jv_member_string(payload, "url")[0] != '\0') {
        str_copy(url_path, sizeof(url_path), jv_member_string(payload, "url"));
        if (url_path[0] != '/' || strstr(url_path, "..") != NULL) {
            str_copy(error, error_size, "下载 URL 不在 /dl 共享内");
            return 0;
        }
    }
    ok = client_download_file(conn, name, url_path[0] != '\0' ? url_path : NULL, task_id,
                              overwrite,
                              jv_member_string(payload, "sha256"),
                              jv_member_string(payload, "crc32"),
                              &size, sha, crc, error, error_size);
    if (!ok) {
        return 0;
    }
    sb_puts(result, "{\"name\":");
    sb_json_string(result, name);
    sb_puts(result, ",\"path\":");
    sb_json_string(result, declared);
    sb_printf(result, ",\"size\":%ld", size);
    sb_puts(result, ",\"sha256\":");
    sb_json_string(result, sha);
    sb_puts(result, ",\"crc32\":");
    sb_json_string(result, crc);
    sb_puts(result, ",\"verified\":true}");
    return 1;
}

static int client_run_task(client_conn *conn, jval *task, char *error, size_t error_size)
{
    const char *task_id;
    const char *kind;
    const char *status;
    jval *payload;
    sbuf result;
    char report_error[256];
    char detail[DSH98_TASK_DETAIL_LINE];
    int ok;
    int report_result;
    int finished;

    task_id = jv_member_string(task, "task_id");
    kind = jv_member_string(task, "kind");
    status = jv_member_string(task, "status");
    payload = jv_member(task, "payload");
    error[0] = '\0';
    report_error[0] = '\0';
    if (task_id[0] == '\0' || kind[0] == '\0') {
        str_copy(error, error_size, "任务缺少 task_id 或 kind");
        return DSH98_RESULT_ERROR;
    }
    state_task_row("任务 %s [%s] %s", task_id, kind, status[0] ? status : "?");
    task_build_detail(task_id, kind, payload, NULL, NULL, detail, sizeof(detail));
    state_task_detail_latest(detail);
    if (strcmp(status, "CANCEL_REQUESTED") == 0) {
        report_result = client_report(conn, task_id, "CANCELLED", NULL, "宿主已取消",
                                      report_error, sizeof(report_error));
        state_task_row("任务 %s 已取消", task_id);
        task_build_detail(task_id, kind, payload, NULL, "宿主已取消", detail, sizeof(detail));
        state_task_detail_latest(detail);
        return report_result == DSH98_RESULT_AUTH ? DSH98_RESULT_AUTH : DSH98_RESULT_OK;
    }
    report_result = client_ack(conn, task_id, error, error_size);
    if (report_result == DSH98_RESULT_AUTH) {
        return DSH98_RESULT_AUTH;
    }
    if (report_result != DSH98_RESULT_OK) {
        state_logf("任务 %s 确认失败：%s", task_id, error);
        return DSH98_RESULT_ERROR;
    }
    report_result = client_report(conn, task_id, "RUNNING", NULL, NULL, error, error_size);
    if (report_result == DSH98_RESULT_AUTH) {
        return DSH98_RESULT_AUTH;
    }
    if (!sb_init(&result, 512)) {
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    ok = 0;
    finished = 0;
    if (strcmp(kind, "sys.info") == 0) {
        ok = task_sys_info(&result);
        finished = 1;
    } else if (strcmp(kind, "diag.snapshot") == 0) {
        ok = task_diag_snapshot(&result);
        finished = 1;
    } else if (strcmp(kind, "proc.list") == 0) {
        ok = task_proc_list(&result, error, error_size);
        finished = 1;
    } else if (strcmp(kind, "diag.logs") == 0) {
        ok = task_diag_logs(&result, error, error_size);
        finished = 1;
    } else if (strcmp(kind, "fs.list") == 0) {
        ok = task_fs_list(payload, &result, error, error_size);
        finished = 1;
    } else if (strcmp(kind, "fs.read") == 0) {
        ok = task_fs_read(payload, &result, error, error_size);
        finished = 1;
    } else if (strcmp(kind, "fs.pull") == 0) {
        ok = task_fs_pull(conn, task_id, payload, &result, error, error_size);
        finished = 1;
    } else if (strcmp(kind, "file.download") == 0) {
        ok = task_file_download(conn, task_id, payload, &result, error, error_size);
        finished = 1;
    } else if (strcmp(kind, "screen.capture") == 0) {
        ok = task_screen_capture(conn, &result, error, error_size);
        finished = 1;
    } else if (strcmp(kind, "chat") == 0) {
        sbuf reply;
        const char *chat_input;
        char record_session[64];
        char record_title[72];
        char record_error[256];

        chat_input = jv_member_string(payload, "text");
        record_session[0] = '\0';
        record_title[0] = '\0';
        record_error[0] = '\0';
        if (sb_init(&reply, 512)) {
            ok = client_chat(conn, chat_input, &reply,
                             record_session, sizeof(record_session),
                             record_title, sizeof(record_title),
                             error, error_size) == DSH98_RESULT_OK;
            if (ok) {
                sb_puts(&result, "{\"reply\":");
                sb_json_string_len(&result, reply.data, reply.len);
                sb_puts(&result, ",\"kind\":\"chat\"}");
                /* Show queued chat replies on the device too; the long-text
                 * path keeps multi-KB answers complete and GBK-safe. */
                client_log_chat_reply("DSH：", reply.data);
                /* A /poll chat task belongs to the same conversation as the
                 * main input; record the turn exactly once here as well. */
                if (!client_record_turn(record_session, record_title, chat_input,
                                        reply.data, record_error,
                                        sizeof(record_error)) &&
                    record_error[0] != '\0') {
                    state_logf("保存会话记录失败：%s", record_error);
                }
            }
            sb_free(&reply);
        } else {
            str_copy(error, error_size, "内存不足");
        }
        finished = 1;
    } else {
        str_copy(error, error_size, "客户端不支持该任务类型");
    }
    if (!ok && error[0] == '\0') {
        str_copy(error, error_size, finished ? "任务执行失败" : "不支持的任务类型");
    }
    if (ok) {
        report_result = client_report(conn, task_id, "COMPLETED", result.data, NULL,
                                      report_error, sizeof(report_error));
    } else {
        report_result = client_report(conn, task_id, "FAILED", NULL, error,
                                      report_error, sizeof(report_error));
    }
    if (ok) {
        EnterCriticalSection(&g_state.lock);
        g_state.tasks_completed++;
#ifndef DSH98_HEADLESS_TEST
        if (g_state.pending_tasks > 0) {
            g_state.pending_tasks--;
        }
#endif
        LeaveCriticalSection(&g_state.lock);
        state_task_row("任务 %s %s 完成", task_id, kind);
        task_build_detail(task_id, kind, payload, result.data, NULL, detail,
                          sizeof(detail));
        state_task_detail_latest(detail);
    } else {
        EnterCriticalSection(&g_state.lock);
        g_state.tasks_failed++;
#ifndef DSH98_HEADLESS_TEST
        if (g_state.pending_tasks > 0) {
            g_state.pending_tasks--;
        }
#endif
        LeaveCriticalSection(&g_state.lock);
        state_task_row("任务 %s %s 失败：%s", task_id, kind, error);
        task_build_detail(task_id, kind, payload, NULL, error, detail, sizeof(detail));
        state_task_detail_latest(detail);
    }
#ifndef DSH98_HEADLESS_TEST
    /* Update the top status bar immediately; the next /poll heartbeat is up
     * to 15 s away and the pending count must not lag behind the task. */
    client_status_refresh();
#endif
    sb_free(&result);
    return report_result == DSH98_RESULT_AUTH ? DSH98_RESULT_AUTH : DSH98_RESULT_OK;
}

/* ------------------------------------------------------------------ */
/* Chat                                                               */
/* ------------------------------------------------------------------ */
static int client_chat_full(const client_conn *conn, const char *text,
                            const char *attachments_json, int screenshot_flag,
                            sbuf *reply,
                            char *session_id_out, size_t session_id_size,
                            char *title_out, size_t title_size,
                            char *error, size_t error_size)
{
    sbuf body;
    sbuf snapshot;
    http_resp response;
    jpool pool;
    jval *root;
    const char *session_value;
    const char *title_value;
    int result;
    int parsed;
    int has_snapshot;

    error[0] = '\0';
    if (session_id_out != NULL && session_id_size > 0) {
        session_id_out[0] = '\0';
    }
    if (title_out != NULL && title_size > 0) {
        title_out[0] = '\0';
    }
    parsed = 0;
    has_snapshot = 0;
    root = NULL;
    ZeroMemory(&pool, sizeof(pool));
    if (text == NULL || text[0] == '\0') {
        str_copy(error, error_size, "聊天内容为空");
        return DSH98_RESULT_ERROR;
    }
    if (!sb_init(&body, 512)) {
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    if (!sb_init(&snapshot, 512)) {
        sb_free(&body);
        str_copy(error, error_size, "内存不足");
        return DSH98_RESULT_ERROR;
    }
    /* The device is blocked waiting for this reply, so it cannot poll a
     * sys.info task while the assistant is answering.  Attach a fresh
     * snapshot so the desktop-side agent can answer system questions from
     * the chat request itself. */
    has_snapshot = task_sys_info(&snapshot);
    http_resp_init(&response);
    sb_puts(&body, "{\"text\":");
    sb_json_string(&body, text);
    if (has_snapshot && snapshot.data != NULL) {
        sb_puts(&body, ",\"device_snapshot\":");
        sb_puts(&body, snapshot.data);
    }
    if (attachments_json != NULL && attachments_json[0] != '\0') {
        sb_puts(&body, ",\"attachments\":[");
        sb_puts(&body, attachments_json);
        sb_puts(&body, "]");
    }
    if (screenshot_flag != 0) {
        sb_puts(&body, ",\"screenshot\":true");
    }
    sb_puts(&body, "}");
    result = client_json_call(conn, "/chat", body.data, body.len, 1, &response,
                              DSH98_CHAT_TIMEOUT_MS, error, error_size);
    if (result == DSH98_RESULT_OK &&
        jparse(response.body.data, response.body.len, &pool, &root)) {
        parsed = 1;
        sb_reset(reply);
        sb_puts(reply, jv_member_string(root, "reply"));
        session_value = jv_member_string(root, "session_id");
        if (session_value[0] != '\0' && session_id_valid(session_value) &&
            session_id_out != NULL && session_id_size > 0) {
            str_copy(session_id_out, session_id_size, session_value);
        }
        title_value = jv_member_string(root, "title");
        if (title_value[0] != '\0' && title_out != NULL && title_size > 0) {
            str_copy(title_out, title_size, title_value);
        }
        EnterCriticalSection(&g_state.lock);
        g_state.chat_replies++;
        LeaveCriticalSection(&g_state.lock);
    } else if (result == DSH98_RESULT_OK) {
        str_copy(error, error_size, "聊天响应不是有效 JSON");
        result = DSH98_RESULT_ERROR;
    }
    if (parsed) {
        jpool_free(&pool);
    }
    http_resp_free(&response);
    sb_free(&snapshot);
    sb_free(&body);
    return result;
}

static int client_chat(const client_conn *conn, const char *text, sbuf *reply,
                       char *session_id_out, size_t session_id_size,
                       char *title_out, size_t title_size,
                       char *error, size_t error_size)
{
    return client_chat_full(conn, text, NULL, 0, reply, session_id_out,
                            session_id_size, title_out, title_size,
                            error, error_size);
}

/* ------------------------------------------------------------------ */
/* Download with SHA-256 / CRC32 verification + inbox sandbox         */
/* ------------------------------------------------------------------ */
/* ------------------------------------------------------------------ */
/* v1.3.0 streaming / ranged download                                  */
/*                                                                     */
/* The old path buffered the whole file in RAM (Content-Length ->       */
/* malloc), which can exhaust a 32-64 MB Win98 machine.  The new path  */
/* receives fixed 8 KB blocks with recv() and writes them straight to  */
/* inbox\<name>.part, updating CRC32 and SHA-256 incrementally.  Large  */
/* files are pulled in 256 KB ranges from the daemon's /dl endpoint so  */
/* a flaky link only retries one chunk.                                */
/* ------------------------------------------------------------------ */
typedef struct dl_meta {
    int status;
    long content_length;
    long total_size;      /* X-Content-Size, -1 when the daemon omits it */
    long chunk_offset;    /* X-Chunk-Offset, -1 when this is a full body */
    long chunk_bytes;     /* bytes written for this response */
    int resume_accepted;  /* X-Resume-Accepted: 1 / HTTP 206 */
    char chunk_crc[9];    /* X-Chunk-CRC32 (advertised) */
    char chunk_crc_actual[9]; /* locally computed CRC32 of this response body */
    char full_sha[65];    /* X-Content-SHA256 (whole file) */
    char full_crc[9];     /* X-Content-CRC32 (whole file) */
} dl_meta;

static void dl_meta_init(dl_meta *meta)
{
    meta->status = 0;
    meta->content_length = -1;
    meta->total_size = -1;
    meta->chunk_offset = -1;
    meta->chunk_bytes = 0;
    meta->resume_accepted = 0;
    meta->chunk_crc[0] = '\0';
    meta->chunk_crc_actual[0] = '\0';
    meta->full_sha[0] = '\0';
    meta->full_crc[0] = '\0';
}

static int dl_build_path(const char *base, long offset, long length,
                         long resume_offset, const char *resume_crc,
                         char *out, size_t out_size)
{
    size_t base_length;
    size_t extra_length;
    int needed;

    if (base == NULL || base[0] != '/' || strstr(base, "..") != NULL) {
        return 0;
    }
    base_length = strlen(base);
    extra_length = 96;
    if (resume_offset > 0 && resume_crc != NULL) {
        extra_length += strlen(resume_crc) + 32;
    }
    if (base_length + extra_length >= out_size) {
        return 0;
    }
    if (strchr(base, '?') != NULL) {
        needed = sprintf(out, "%s&offset=%ld&len=%ld", base, offset, length);
    } else {
        needed = sprintf(out, "%s?offset=%ld&len=%ld", base, offset, length);
    }
    if (needed <= 0 || (size_t)needed >= out_size) {
        return 0;
    }
    if (resume_offset > 0 && resume_crc != NULL && resume_crc[0] != '\0') {
        int appended;
        appended = sprintf(out + needed, "&resume_offset=%ld&resume_crc32=%s",
                           resume_offset, resume_crc);
        if (appended <= 0 || (size_t)(needed + appended) >= out_size) {
            return 0;
        }
    }
    return 1;
}

static void dl_parse_headers(const char *headers, dl_meta *meta)
{
    char text[32];

    text[0] = '\0';
    if (header_value(headers, "Content-Length", text, sizeof(text))) {
        meta->content_length = strtol(text, NULL, 10);
    }
    text[0] = '\0';
    if (header_value(headers, "X-Content-Size", text, sizeof(text))) {
        meta->total_size = strtol(text, NULL, 10);
    }
    text[0] = '\0';
    if (header_value(headers, "X-Chunk-Offset", text, sizeof(text))) {
        meta->chunk_offset = strtol(text, NULL, 10);
    }
    header_value(headers, "X-Chunk-CRC32", meta->chunk_crc, sizeof(meta->chunk_crc));
    header_value(headers, "X-Content-SHA256", meta->full_sha, sizeof(meta->full_sha));
    header_value(headers, "X-Content-CRC32", meta->full_crc, sizeof(meta->full_crc));
    str_lower(meta->chunk_crc);
    str_lower(meta->full_sha);
    str_lower(meta->full_crc);
    text[0] = '\0';
    if (header_value(headers, "X-Resume-Accepted", text, sizeof(text))) {
        meta->resume_accepted = (atoi(text) != 0) ? 1 : 0;
    }
    if (str_prefix_ieq(headers, "HTTP/")) {
        const char *space;
        space = strchr(headers, ' ');
        if (space != NULL) {
            meta->status = (int)strtol(space + 1, NULL, 10);
        }
    }
}

/* Append one body segment to the .part file while updating the per-chunk and
 * whole-file digests.  Used for both the header-coalesced bytes and the rest
 * of the current recv buffer. */
static int dl_consume_body(FILE *out, const unsigned char *data, size_t length,
                           unsigned long *file_crc, sha256_ctx *file_sha,
                           unsigned long *chunk_crc, long *chunk_bytes, long *written,
                           char *error, size_t error_size)
{
    if (length == 0) {
        return 1;
    }
    if (fwrite(data, 1, length, out) != length) {
        str_copy(error, error_size, "写入 .part 文件失败");
        return 0;
    }
    *file_crc = crc32_update(*file_crc, data, length);
    sha256_update(file_sha, data, length);
    *chunk_crc = crc32_update(*chunk_crc, data, length);
    *chunk_bytes += (long)length;
    *written += (long)length;
    return 1;
}

/* One HTTP/1.0 GET whose body is streamed into an already-open file.  The
 * caller owns the SHA-256/CRC32 accumulators so they span all ranged chunks. */
static int dl_stream_request(const client_conn *conn, const char *path, FILE *out,
                             dl_meta *meta, unsigned long *file_crc, sha256_ctx *file_sha,
                             long *written, char *error, size_t error_size)
{
    SOCKET sock;
    sbuf request;
    unsigned char *buffer;
    char *headers;
    DWORD start;
    size_t header_length;
    size_t header_end;
    int header_done;
    int ok;
    unsigned long chunk_crc;
    long chunk_bytes;
    long body_seen;
    int accept_body;

    error[0] = '\0';
    meta->status = 0;
    meta->content_length = -1;
    meta->total_size = -1;
    meta->chunk_offset = -1;
    meta->chunk_bytes = 0;
    meta->resume_accepted = 0;
    meta->chunk_crc[0] = '\0';
    meta->chunk_crc_actual[0] = '\0';
    meta->full_sha[0] = '\0';
    meta->full_crc[0] = '\0';
    sock = INVALID_SOCKET;
    buffer = NULL;
    headers = NULL;
    ok = 0;
    header_length = 0;
    header_end = (size_t)-1;
    header_done = 0;
    chunk_crc = 0xFFFFFFFFUL;
    chunk_bytes = 0;
    body_seen = 0;
    accept_body = 1;
    if (!sb_init(&request, 512)) {
        str_copy(error, error_size, "内存不足");
        return 0;
    }
    if (!sb_printf(&request, "GET %s HTTP/1.0\r\n", path) ||
        !sb_printf(&request, "Host: %s:%d\r\n", conn->host, conn->port) ||
        !sb_puts(&request, "Connection: close\r\n") ||
        !sb_printf(&request, "User-Agent: DSH98-Client/%s\r\n", DSH98_CLIENT_VERSION) ||
        !sb_puts(&request, "\r\n")) {
        sb_free(&request);
        str_copy(error, error_size, "下载请求构造失败");
        return 0;
    }
    sock = net_connect(conn->host, conn->port, DSH98_CONNECT_TIMEOUT_MS);
    if (sock == INVALID_SOCKET) {
        sb_free(&request);
        str_copy(error, error_size, "下载请求失败：无法连接主机");
        return 0;
    }
    if (!net_send_all(sock, request.data, request.len, DSH98_DOWNLOAD_TIMEOUT_MS)) {
        closesocket(sock);
        sb_free(&request);
        str_copy(error, error_size, "下载请求发送失败");
        return 0;
    }
    sb_free(&request);

    /* Keep the 2 x 8 KB receive/header buffers off the watcom worker stack.
     * Windows XP creates the network thread with the executable's 64 KB
     * initial stack commit, and Watcom does not emit stack probes for large
     * frames.  Adding the v1.4.0 resume probe buffer to the existing call
     * chain pushed the old stack layout past that guard page and killed the
     * GUI process on the first download.  Heap buffers keep the stack fixed
     * and bounded for every file size. */
    buffer = (unsigned char *)malloc(DSH98_DOWNLOAD_BUF);
    headers = (char *)malloc(DSH98_DOWNLOAD_BUF);
    if (buffer == NULL || headers == NULL) {
        if (buffer != NULL) {
            free(buffer);
        }
        if (headers != NULL) {
            free(headers);
        }
        closesocket(sock);
        str_copy(error, error_size, "内存不足");
        return 0;
    }
    headers[0] = '\0';

    start = GetTickCount();
    for (;;) {
        int remaining;
        fd_set read_set;
        struct timeval timeout;
        int received;
        size_t consumed;

        remaining = DSH98_DOWNLOAD_TIMEOUT_MS - (int)(GetTickCount() - start);
        if (remaining <= 0) {
            str_copy(error, error_size, "下载等待超时");
            break;
        }
        FD_ZERO(&read_set);
        FD_SET(sock, &read_set);
        timeout.tv_sec = remaining / 1000;
        timeout.tv_usec = (remaining % 1000) * 1000;
        received = select((int)sock + 1, &read_set, NULL, NULL, &timeout);
        if (received <= 0) {
            str_copy(error, error_size, "下载等待超时");
            break;
        }
        received = recv(sock, (char *)buffer, (int)DSH98_DOWNLOAD_BUF, 0);
        if (received == SOCKET_ERROR) {
            int socket_error;
            socket_error = WSAGetLastError();
            if (socket_error == WSAEWOULDBLOCK) {
                continue;
            }
            str_copy(error, error_size, "下载接收失败");
            break;
        }
        if (received == 0) {
            if (!header_done) {
                str_copy(error, error_size, "下载响应不完整");
                break;
            }
            ok = 1;
            break;
        }
        consumed = 0;
        if (!header_done) {
            size_t space;
            size_t copy_length;
            size_t body_in_headers;
            char saved;

            /* Locate CRLFCRLF without assuming it ends the packet.  A single
             * recv() can carry the 400-600 byte response header plus the first
             * body bytes; those bytes must go to the .part file, not be
             * mistaken for an oversized header. */
            space = (size_t)DSH98_DOWNLOAD_BUF - 1 - header_length;
            copy_length = (size_t)received;
            if (copy_length > space) {
                copy_length = space;
            }
            memcpy(headers + header_length, buffer, copy_length);
            header_length += copy_length;
            headers[header_length] = '\0';
            consumed = copy_length;
            header_end = find_header_end(headers, header_length);
            if (header_end == (size_t)-1) {
                if (copy_length < (size_t)received) {
                    str_copy(error, error_size, "下载响应头过大");
                    break;
                }
                continue;
            }
            /* Parse only the header block; body bytes may contain arbitrary
             * CRLF data and must never be interpreted as header lines. */
            saved = headers[header_end + 4];
            headers[header_end + 4] = '\0';
            dl_parse_headers(headers, meta);
            headers[header_end + 4] = saved;
            header_done = 1;
            /* Error responses (409/416/404) carry a JSON body that must never
             * be appended to the .part file; only 200/206 are file bytes. */
            accept_body = (meta->status == 200 || meta->status == 206) ? 1 : 0;
            body_in_headers = header_length - (header_end + 4);
            if (body_in_headers > 0) {
                body_seen += (long)body_in_headers;
                if (accept_body &&
                    !dl_consume_body(out, (const unsigned char *)(headers + header_end + 4),
                                     body_in_headers, file_crc, file_sha, &chunk_crc,
                                     &chunk_bytes, written, error, error_size)) {
                    break;
                }
            }
        }
        if ((size_t)received > consumed) {
            size_t body_length;

            body_length = (size_t)received - consumed;
            body_seen += (long)body_length;
            if (accept_body &&
                !dl_consume_body(out, buffer + consumed, body_length, file_crc, file_sha,
                                 &chunk_crc, &chunk_bytes, written, error, error_size)) {
                break;
            }
        }
        if (header_done && meta->content_length >= 0 &&
            body_seen >= meta->content_length) {
            ok = 1;
            break;
        }
        if (header_done && meta->content_length < 0 && received > 0) {
            /* No Content-Length: keep reading until the peer closes. */
            continue;
        }
    }
    if (buffer != NULL) {
        free(buffer);
    }
    if (headers != NULL) {
        free(headers);
    }
    closesocket(sock);
    meta->chunk_bytes = chunk_bytes;
    sprintf(meta->chunk_crc_actual, "%08lx", crc32_finish(chunk_crc));
    if (ok && (meta->status == 200 || meta->status == 206) &&
        meta->content_length >= 0 && body_seen != meta->content_length) {
        ok = 0;
        str_copy(error, error_size, "下载分块长度不一致");
    }
    if (!ok && error[0] == '\0') {
        str_copy(error, error_size, "下载接收失败");
    }
    return ok;
}

static int client_download_file(const client_conn *conn, const char *name, const char *url_path,
                                const char *task_id, int overwrite,
                                const char *expect_sha, const char *expect_crc,
                                long *size_out, char *sha_out, char *crc_out,
                                char *error, size_t error_size)
{
    char encoded[2048];
    char base_path[2200];
    char request_path[2400];
    char inbox[MAX_PATH * 2];
    char target[MAX_PATH * 2];
    char part[MAX_PATH * 2];
    char actual_sha[65];
    char actual_crc[9];
    char resume_crc_text[9];
#ifndef DSH98_HEADLESS_TEST
    char status_text[200];
#endif
    dl_meta meta;
    FILE *out;
    HANDLE probe_handle;
    sha256_ctx file_sha;
    unsigned long file_crc;
    long written;
    long existing;
    long total;
    int ranged;
    int ok;
    int request_count;
    int resume_pending;

    error[0] = '\0';
    *size_out = 0;
    sha_out[0] = '\0';
    crc_out[0] = '\0';
    if (!safe_inbox_name(name)) {
        str_copy(error, error_size, "inbox 文件名校验失败");
        return 0;
    }
    path_join(inbox, sizeof(inbox), conn->base_dir, DSH98_INBOX_DIR);
    if (!dir_ensure(inbox)) {
        str_copy(error, error_size, "无法创建 inbox 目录");
        return 0;
    }
    if (!path_join_checked(target, sizeof(target), inbox, name)) {
        str_copy(error, error_size, "inbox 目标路径过长");
        return 0;
    }
    if (!overwrite && file_exists(target)) {
        str_copy(error, error_size, "inbox 目标已存在且未允许覆盖");
        return 0;
    }
    /* Prefer an explicit /dl URL; otherwise address the staged file through
     * its task id so the daemon can resolve the share name itself. */
    if (url_path != NULL && url_path[0] != '\0') {
        if (url_path[0] != '/' || strlen(url_path) >= sizeof(base_path)) {
            str_copy(error, error_size, "下载 URL 不在 /dl 共享内");
            return 0;
        }
        str_copy(base_path, sizeof(base_path), url_path);
    } else if (task_id != NULL && task_id[0] != '\0') {
        if (strlen(task_id) >= 120) {
            str_copy(error, error_size, "下载任务 ID 非法");
            return 0;
        }
        sprintf(base_path, "/dl?task_id=%s", task_id);
    } else {
        if (!url_encode_path(name, encoded, sizeof(encoded))) {
            str_copy(error, error_size, "非 ASCII 文件名需要 UTF-8 代码页（Windows XP）支持");
            return 0;
        }
        sprintf(base_path, "/dl/%s", encoded);
    }
    str_format(part, sizeof(part), "%s.part", target);
    /* v1.4.0 resume: inspect an interrupted .part in 8 KB blocks (never load
     * the whole file), seeding the CRC32/SHA-256 accumulators with the bytes
     * already on disk.  The daemon must confirm the matching prefix CRC32 via
     * HTTP 206 / X-Resume-Accepted before more data is appended. */
    existing = 0;
    resume_pending = 0;
    resume_crc_text[0] = '\0';
    sha256_init(&file_sha);
    file_crc = 0xFFFFFFFFUL;
    /* OPEN_ALWAYS + SetFilePointer(FILE_END) gives Win98 the same append
     * semantics as fopen "ab" while still letting us stream the existing
     * prefix through the 8 KB buffer for the CRC32/SHA-256 seed. */
    probe_handle = CreateFileA(part, GENERIC_READ | GENERIC_WRITE,
                               FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                               OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (probe_handle != INVALID_HANDLE_VALUE) {
        unsigned char *probe_buf;

        /* The old 8 KB stack array pushed the XP worker past its initial
         * 64 KB stack commit; scan the .part prefix from the heap instead. */
        probe_buf = (unsigned char *)malloc(DSH98_DOWNLOAD_BUF);
        if (probe_buf == NULL) {
            CloseHandle(probe_handle);
            str_copy(error, error_size, "内存不足");
            return 0;
        }
        if (SetFilePointer(probe_handle, 0, NULL, FILE_END) != INVALID_SET_FILE_POINTER) {
            DWORD probe_size;

            probe_size = GetFileSize(probe_handle, NULL);
            if (probe_size != INVALID_FILE_SIZE) {
                existing = (long)probe_size;
            }
            if (SetFilePointer(probe_handle, 0, NULL, FILE_BEGIN) !=
                INVALID_SET_FILE_POINTER) {
                for (;;) {
                    DWORD got;

                    got = 0;
                    if (!ReadFile(probe_handle, probe_buf, (DWORD)DSH98_DOWNLOAD_BUF,
                                  &got, NULL) || got == 0) {
                        break;
                    }
                    sha256_update(&file_sha, probe_buf, (size_t)got);
                    file_crc = crc32_update(file_crc, probe_buf, (size_t)got);
                }
            }
        }
        SetFilePointer(probe_handle, 0, NULL, FILE_END);
        free(probe_buf);
        CloseHandle(probe_handle);
        if (existing > 0) {
            resume_pending = 1;
            sprintf(resume_crc_text, "%08lx", crc32_finish(file_crc));
        }
    }
    if (!resume_pending) {
        DeleteFileA(part);
        sha256_init(&file_sha);
        file_crc = 0xFFFFFFFFUL;
        existing = 0;
    }
    if (resume_pending) {
        out = fopen(part, "ab");
    } else {
        out = fopen(part, "wb");
    }
    if (out == NULL) {
        str_copy(error, error_size, "无法创建 .part 临时文件");
        return 0;
    }
    dl_meta_init(&meta);
    written = existing;
    total = -1;
    ranged = 0;
    ok = 0;
    request_count = 0;
    while (request_count < 4096) {
        long offset;
        long chunk_length;
        long resume_arg;

        request_count++;
        offset = written;
        chunk_length = DSH98_DOWNLOAD_CHUNK;
        resume_arg = (resume_pending && request_count == 1) ? existing : 0;
        if (!dl_build_path(base_path, offset, chunk_length, resume_arg,
                           resume_arg > 0 ? resume_crc_text : NULL, request_path,
                           sizeof(request_path))) {
            str_copy(error, error_size, "下载 URL 拼接失败");
            break;
        }
        if (!dl_stream_request(conn, request_path, out, &meta, &file_crc, &file_sha,
                               &written, error, error_size)) {
            break;
        }
        if (resume_arg > 0) {
            int resume_ok;

            resume_ok = (meta.status == 206 || meta.resume_accepted) ? 1 : 0;
            if (resume_ok && expect_sha != NULL && expect_sha[0] != '\0' &&
                (meta.full_sha[0] == '\0' || !str_ieq(meta.full_sha, expect_sha))) {
                /* Missing header or source changed since the task was queued:
                 * never append unless the server proves the whole-file SHA. */
                resume_ok = 0;
            }
            if (!resume_ok) {
                /* Server returned 409/416 or the digest changed: truncate the
                 * .part from zero and restart, never appending mismatched bytes. */
                fflush(out);
                fclose(out);
                out = NULL;
                DeleteFileA(part);
                out = fopen(part, "wb");
                if (out == NULL) {
                    str_copy(error, error_size, "无法重新创建 .part 临时文件");
                    goto cleanup;
                }
                dl_meta_init(&meta);
                sha256_init(&file_sha);
                file_crc = 0xFFFFFFFFUL;
                written = 0;
                total = -1;
                existing = 0;
                resume_pending = 0;
                resume_crc_text[0] = '\0';
                state_logf("续传校验未通过，已截断 .part 并从头重新下载");
                continue;
            }
            resume_pending = 0;
            state_logf("续传已确认，从 %ld 字节继续接收 %s", existing, name);
        }
        if (meta.status != 200 && meta.status != 206) {
            str_format(error, error_size, "下载请求被拒绝（HTTP %d）", meta.status);
            break;
        }
        if (meta.total_size < 0) {
            /* Old daemon: no range metadata, this response was the whole file. */
            total = (meta.content_length >= 0) ? meta.content_length : written;
            ok = 1;
            break;
        }
        total = meta.total_size;
        ranged = 1;
        if (meta.chunk_offset >= 0 && meta.chunk_offset != offset) {
            str_copy(error, error_size, "下载分块偏移不一致");
            break;
        }
        if (meta.chunk_crc[0] != '\0' && meta.chunk_crc_actual[0] != '\0' &&
            !str_ieq(meta.chunk_crc, meta.chunk_crc_actual)) {
            str_copy(error, error_size, "下载分块 CRC32 校验失败");
            break;
        }
#ifndef DSH98_HEADLESS_TEST
        if (total > 0) {
            unsigned long written_tenths;
            unsigned long total_tenths;
            unsigned long written_kb;
            unsigned long total_kb;
            unsigned long percent;
            written_tenths = ((unsigned long)written * 10UL) / 1048576UL;
            total_tenths = ((unsigned long)total * 10UL) / 1048576UL;
            /* Divide before multiplying: written * 100 overflows 32-bit signed
             * long for files above 21.47 MiB (22-25 MiB is a supported tier). */
            written_kb = (unsigned long)written / 1024UL;
            total_kb = (unsigned long)total / 1024UL;
            if (total_kb == 0UL) {
                total_kb = 1UL;
            }
            percent = (written_kb * 100UL) / total_kb;
            if (percent > 100UL) {
                percent = 100UL;
            }
            str_format(status_text, sizeof(status_text),
                       "正在接收: %s (%lu.%lu/%lu.%lu MB - %lu%%)",
                       name, written_tenths / 10UL, written_tenths % 10UL,
                       total_tenths / 10UL, total_tenths % 10UL, percent);
            state_set_status(status_text);
        }
#endif
        if (written >= total) {
            ok = 1;
            break;
        }
    }
    if (out != NULL) {
        fflush(out);
        fclose(out);
        out = NULL;
    }
    if (!ok) {
        /* Keep a partially received .part for the next poll so an interrupted
         * transfer can resume; only empty leftovers are removed. */
        if (written == 0) {
            DeleteFileA(part);
        }
        return 0;
    }
    if (total >= 0 && written != total) {
        DeleteFileA(part);
        str_copy(error, error_size, "下载大小与声明不一致");
        return 0;
    }
    {
        unsigned char digest[32];
        sha256_final(&file_sha, digest);
        hex_encode(digest, 32, actual_sha);
    }
    sprintf(actual_crc, "%08lx", crc32_finish(file_crc));
    if (meta.full_sha[0] != '\0' && !str_ieq(meta.full_sha, actual_sha)) {
        DeleteFileA(part);
        str_copy(error, error_size, "下载内容 SHA-256 校验失败");
        return 0;
    }
    if (meta.full_crc[0] != '\0' && !str_ieq(meta.full_crc, actual_crc)) {
        DeleteFileA(part);
        str_copy(error, error_size, "下载内容 CRC32 校验失败");
        return 0;
    }
    if (expect_sha != NULL && expect_sha[0] != '\0' && !str_ieq(expect_sha, actual_sha)) {
        DeleteFileA(part);
        str_copy(error, error_size, "任务声明的 SHA-256 与内容不一致");
        return 0;
    }
    if (expect_crc != NULL && expect_crc[0] != '\0' && !str_ieq(expect_crc, actual_crc)) {
        DeleteFileA(part);
        str_copy(error, error_size, "任务声明的 CRC32 与内容不一致");
        return 0;
    }
    if (file_exists(target)) {
        if (!overwrite) {
            DeleteFileA(part);
            str_copy(error, error_size, "inbox 目标已存在且未允许覆盖");
            return 0;
        }
        if (!DeleteFileA(target)) {
            DeleteFileA(part);
            str_copy(error, error_size, "无法覆盖既有 inbox 文件");
            return 0;
        }
    }
    if (!MoveFileA(part, target)) {
        DeleteFileA(part);
        str_copy(error, error_size, "写入 inbox 文件失败（改名失败）");
        return 0;
    }
    *size_out = written;
    str_copy(sha_out, 65, actual_sha);
    str_copy(crc_out, 9, actual_crc);
    (void)ranged;
    return 1;

cleanup:
    if (out != NULL) {
        fflush(out);
        fclose(out);
        out = NULL;
    }
    if (!ok && written == 0) {
        DeleteFileA(part);
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* Connection context (worker-thread private copy of shared state)     */
/* ------------------------------------------------------------------ */
static void conn_reset(client_conn *conn)
{
    ZeroMemory(conn, sizeof(client_conn));
    conn->port = DSH98_DEFAULT_PORT;
}

static void conn_sync_from_state(client_conn *conn)
{
    char base[MAX_PATH];

    EnterCriticalSection(&g_state.lock);
    str_copy(conn->host, sizeof(conn->host), g_state.host);
    conn->port = g_state.port;
    str_copy(conn->token, sizeof(conn->token), g_state.token);
    str_copy(conn->device_id, sizeof(conn->device_id), g_state.device_id);
    str_copy(conn->device_name, sizeof(conn->device_name), g_state.device_name);
    str_copy(conn->os_name, sizeof(conn->os_name), g_state.os_name);
    LeaveCriticalSection(&g_state.lock);
    path_exe_dir(base, sizeof(base));
    str_copy(conn->base_dir, sizeof(conn->base_dir), base);
}

#ifndef DSH98_HEADLESS_TEST
/* One registration / heartbeat / poll cycle. */
static void client_serve_tick(client_conn *conn)
{
    char error[256];
    long pending;
    int result;
    int processed;
    DWORD now;

    error[0] = '\0';
    pending = 0;
    if (conn->token[0] == '\0' || conn->host[0] == '\0') {
        return;
    }
    if (!conn->registered) {
        result = client_register(conn, error, sizeof(error));
        if (result == DSH98_RESULT_OK) {
            conn->registered = 1;
            conn->last_heartbeat = GetTickCount();
            EnterCriticalSection(&g_state.lock);
            g_state.registered = 1;
            g_state.paired = 1;
            g_state.connected = 1;
            g_state.ui_state = DSH98_UI_CONNECTED;
            g_state.pending_tasks = 0;
            LeaveCriticalSection(&g_state.lock);
            client_status_refresh();
            state_logf("已注册到主机 %s:%d，设备 ID %s", conn->host, conn->port,
                       conn->device_id);
            config_save();
            return;
        }
        if (result == DSH98_RESULT_AUTH) {
            state_logf("设备令牌被拒绝：%s", error);
            state_clear_token();
            conn->token[0] = '\0';
            conn->registered = 0;
            return;
        }
        state_set_status("连接失败，正在重试");
        state_logf("注册失败：%s", error);
        return;
    }
    now = GetTickCount();
    if (conn->last_heartbeat == 0 || now - conn->last_heartbeat >= 15000UL) {
        result = client_heartbeat(conn, &pending, error, sizeof(error));
        conn->last_heartbeat = now;
        if (result == DSH98_RESULT_AUTH) {
            state_logf("心跳被拒绝：%s", error);
            state_clear_token();
            conn->token[0] = '\0';
            conn->registered = 0;
            return;
        }
        if (result == DSH98_RESULT_OK) {
            EnterCriticalSection(&g_state.lock);
            g_state.pending_tasks = pending;
            LeaveCriticalSection(&g_state.lock);
            client_status_refresh();
        } else {
            state_set_status("心跳失败，正在重试");
            state_logf("心跳失败：%s", error);
        }
    }
    error[0] = '\0';
    result = client_poll(conn, &processed, error, sizeof(error));
    if (result == DSH98_RESULT_AUTH) {
        state_logf("拉取任务被拒绝：%s", error);
        state_clear_token();
        conn->token[0] = '\0';
        conn->registered = 0;
        return;
    }
    if (result != DSH98_RESULT_OK && error[0] != '\0') {
        state_logf("拉取任务失败：%s", error);
    }
}
#endif /* DSH98_HEADLESS_TEST */

#ifndef DSH98_HEADLESS_TEST

/* ------------------------------------------------------------------ */
/* v1.4.0 Milestone 2: local toolbox collectors (read-only)            */
/* ------------------------------------------------------------------ */
typedef void *dsh98_hdevinfo;
typedef dsh98_hdevinfo (WINAPI *dsh98_setupdi_get_class_devs_fn)(const GUID *,
                                                                 LPCSTR, HWND, DWORD);
typedef BOOL (WINAPI *dsh98_setupdi_enum_device_info_fn)(dsh98_hdevinfo, DWORD,
                                                         void *);
typedef BOOL (WINAPI *dsh98_setupdi_get_device_registry_property_fn)(
    dsh98_hdevinfo, void *, DWORD, DWORD *, unsigned char *, DWORD, DWORD *);
typedef BOOL (WINAPI *dsh98_setupdi_destroy_device_info_list_fn)(dsh98_hdevinfo);
typedef ULONG (WINAPI *dsh98_cm_get_devnode_status_fn)(ULONG *, ULONG *, DWORD,
                                                       ULONG);

typedef struct dsh98_sp_devinfo_data {
    DWORD cbSize;
    GUID ClassGuid;
    DWORD DevInst;
    DWORD Reserved;
} dsh98_sp_devinfo_data;

#define DSH98_DIGCF_PRESENT     0x00000002UL
#define DSH98_DIGCF_ALLCLASSES  0x00000004UL
#define DSH98_SPDRP_DEVICEDESC  0x00000000UL
#define DSH98_SPDRP_HARDWAREID  0x00000001UL
#define DSH98_SPDRP_FRIENDLYNAME 0x0000000CUL
#define DSH98_DN_STARTED        0x00000008UL

static const char *toolbox_find_ci(const char *haystack, const char *needle)
{
    size_t needle_length;
    const char *cursor;
    size_t match;

    if (haystack == NULL || needle == NULL) {
        return NULL;
    }
    needle_length = strlen(needle);
    if (needle_length == 0 || needle_length > strlen(haystack)) {
        return NULL;
    }
    cursor = haystack;
    while (*cursor != '\0') {
        match = 0;
        while (match < needle_length && cursor[match] != '\0' &&
               str_lower_char(cursor[match]) == str_lower_char(needle[match])) {
            match++;
        }
        if (match == needle_length) {
            return cursor;
        }
        cursor++;
    }
    return NULL;
}

static int toolbox_line_matches(const char *line, const char *const *needles,
                                int needle_count)
{
    int index;

    if (line == NULL) {
        return 0;
    }
    for (index = 0; index < needle_count; index++) {
        if (needles[index] != NULL && toolbox_find_ci(line, needles[index]) != NULL) {
            return 1;
        }
    }
    return 0;
}

static void toolbox_trim_report(sbuf *out, size_t limit)
{
    size_t cut;
    const char *suffix;

    suffix = "\r\n...(已截断)";
    if (out == NULL || out->data == NULL || out->len <= limit) {
        return;
    }
    if (limit <= strlen(suffix) + 16) {
        cut = gbk_chunk_length(out->data, out->len, limit);
        out->len = cut;
        out->data[cut] = '\0';
        return;
    }
    cut = gbk_chunk_length(out->data, out->len, limit - strlen(suffix));
    out->len = cut;
    out->data[cut] = '\0';
    sb_puts(out, suffix);
}

static int toolbox_append_needle_lines(sbuf *out, const char *path,
                                       const char *const *needles, int needle_count,
                                       int max_lines, const char *label,
                                       size_t limit, unsigned long max_file)
{
    sbuf content;
    size_t offset;
    int truncated;
    int found;

    found = 0;
    if (!sb_init(&content, 2048)) {
        return 0;
    }
    truncated = 0;
    if (read_file_bytes(path, &content, max_file, &truncated)) {
        offset = 0;
        while (offset < content.len && found < max_lines &&
               out->len < (limit > 240 ? limit - 240 : limit)) {
            size_t start;
            size_t end;
            size_t length;
            char line[240];

            start = offset;
            end = offset;
            while (end < content.len && content.data[end] != '\r' &&
                   content.data[end] != '\n') {
                end++;
            }
            length = end - start;
            if (length > sizeof(line) - 1) {
                length = gbk_chunk_length(content.data + start, length,
                                          sizeof(line) - 1);
            }
            memcpy(line, content.data + start, length);
            line[length] = '\0';
            sanitize_line(line);
            str_trim(line);
            if (line[0] != '\0' &&
                toolbox_line_matches(line, needles, needle_count)) {
                sb_printf(out, "%s: %s\r\n", label, line);
                found++;
            }
            offset = end;
            while (offset < content.len &&
                   (content.data[offset] == '\r' || content.data[offset] == '\n')) {
                offset++;
            }
        }
    }
    sb_free(&content);
    return found;
}

static int toolbox_device_property(dsh98_setupdi_get_device_registry_property_fn get_prop,
                                   dsh98_hdevinfo info, dsh98_sp_devinfo_data *data,
                                   DWORD property, char *out, size_t out_size)
{
    char buffer[512];
    DWORD property_type;
    DWORD required;
    size_t length;

    out[0] = '\0';
    property_type = 0;
    required = 0;
    ZeroMemory(buffer, sizeof(buffer));
    if (get_prop == NULL || info == NULL || data == NULL) {
        return 0;
    }
    if (!get_prop(info, data, property, &property_type,
                  (unsigned char *)buffer, (DWORD)(sizeof(buffer) - 1), &required)) {
        return 0;
    }
    buffer[sizeof(buffer) - 1] = '\0';
    sanitize_line(buffer);
    str_trim(buffer);
    length = strlen(buffer);
    if (length >= out_size) {
        length = gbk_chunk_length(buffer, length, out_size - 1);
    }
    memcpy(out, buffer, length);
    out[length] = '\0';
    return out[0] != '\0';
}

static int toolbox_extract_hwid(dsh98_setupdi_get_device_registry_property_fn get_prop,
                                dsh98_hdevinfo info, dsh98_sp_devinfo_data *data,
                                char *out, size_t out_size)
{
    char buffer[512];
    DWORD property_type;
    DWORD required;
    const char *cursor;

    out[0] = '\0';
    property_type = 0;
    required = 0;
    ZeroMemory(buffer, sizeof(buffer));
    if (get_prop == NULL || info == NULL || data == NULL) {
        return 0;
    }
    if (!get_prop(info, data, DSH98_SPDRP_HARDWAREID, &property_type,
                  (unsigned char *)buffer, (DWORD)(sizeof(buffer) - 1), &required)) {
        return 0;
    }
    buffer[sizeof(buffer) - 1] = '\0';
    cursor = buffer;
    while (cursor < buffer + sizeof(buffer) && *cursor != '\0') {
        const char *end;
        size_t length;

        end = cursor + strlen(cursor);
        if (toolbox_find_ci(cursor, "VEN_") != NULL &&
            toolbox_find_ci(cursor, "DEV_") != NULL) {
            length = strlen(cursor);
            if (length >= out_size) {
                length = gbk_chunk_length(cursor, length, out_size - 1);
            }
            memcpy(out, cursor, length);
            out[length] = '\0';
            sanitize_line(out);
            str_trim(out);
            return out[0] != '\0';
        }
        cursor = end + 1;
    }
    return 0;
}

static int toolbox_collect_drivers(sbuf *out)
{
    HMODULE setup_module;
    HMODULE config_module;
    dsh98_setupdi_get_class_devs_fn get_class_devs;
    dsh98_setupdi_enum_device_info_fn enum_device_info;
    dsh98_setupdi_get_device_registry_property_fn get_prop;
    dsh98_setupdi_destroy_device_info_list_fn destroy_list;
    dsh98_cm_get_devnode_status_fn cm_get_status;
    dsh98_hdevinfo info;
    dsh98_sp_devinfo_data data;
    ULONG status;
    ULONG problem;
    DWORD index;
    int count;
    int bootlog_count;
    int ok;
    char name[128];
    char hardware[160];
    char error_text[80];
    static const char *const boot_needles[] = {"LoadFail", "InitFail"};

    ok = 0;
    get_class_devs = NULL;
    enum_device_info = NULL;
    get_prop = NULL;
    destroy_list = NULL;
    cm_get_status = NULL;
    info = NULL;
    setup_module = LoadLibraryA("setupapi.dll");
    config_module = LoadLibraryA("cfgmgr32.dll");
    sb_puts(out, "驱动程序检查（只读：PnP 异常设备 + 启动驱动加载记录）\r\n");
    sb_puts(out, "运行模式: ");
    sb_puts(out, runtime_mode_text());
    sb_puts(out, " (os_tier=");
    sb_puts(out, g_os_tier);
    sb_puts(out, ")\r\n");
    if (setup_module == NULL || config_module == NULL) {
        sb_puts(out, "无法加载 setupapi.dll 或 cfgmgr32.dll，PnP 设备枚举不可用。\r\n");
    } else {
        get_class_devs = (dsh98_setupdi_get_class_devs_fn)(void *)GetProcAddress(
            setup_module, "SetupDiGetClassDevsA");
        enum_device_info = (dsh98_setupdi_enum_device_info_fn)(void *)GetProcAddress(
            setup_module, "SetupDiEnumDeviceInfo");
        get_prop = (dsh98_setupdi_get_device_registry_property_fn)(void *)GetProcAddress(
            setup_module, "SetupDiGetDeviceRegistryPropertyA");
        destroy_list = (dsh98_setupdi_destroy_device_info_list_fn)(void *)GetProcAddress(
            setup_module, "SetupDiDestroyDeviceInfoList");
        cm_get_status = (dsh98_cm_get_devnode_status_fn)(void *)GetProcAddress(
            config_module, "CM_Get_DevNode_Status");
        if (get_class_devs == NULL || enum_device_info == NULL || get_prop == NULL ||
            destroy_list == NULL || cm_get_status == NULL) {
            sb_puts(out, "setupapi/cfgmgr32 缺少所需导出，PnP 设备枚举不可用。\r\n");
        } else {
            info = get_class_devs(NULL, NULL, NULL,
                                  DSH98_DIGCF_PRESENT | DSH98_DIGCF_ALLCLASSES);
            if (info == NULL || info == INVALID_HANDLE_VALUE) {
                sb_puts(out, "无法打开 PnP 设备集合。\r\n");
                info = NULL;
            } else {
                index = 0;
                count = 0;
                while (index < 512U && count < 32 &&
                       out->len < (size_t)DSH98_TOOLBOX_REPORT_MAX - 1800) {
                    ZeroMemory(&data, sizeof(data));
                    data.cbSize = (DWORD)sizeof(data);
                    if (!enum_device_info(info, index, &data)) {
                        break;
                    }
                    index++;
                    status = 0;
                    problem = 0;
                    if (cm_get_status(&status, &problem, data.DevInst, 0UL) != 0UL) {
                        continue;
                    }
                    if (!pnp_problem_is_anomaly(status, problem)) {
                        continue;
                    }
                    name[0] = '\0';
                    if (!toolbox_device_property(get_prop, info, &data,
                                                 DSH98_SPDRP_FRIENDLYNAME,
                                                 name, sizeof(name))) {
                        if (!toolbox_device_property(get_prop, info, &data,
                                                     DSH98_SPDRP_DEVICEDESC,
                                                     name, sizeof(name))) {
                            str_copy(name, sizeof(name), "未知设备");
                        }
                    }
                    hardware[0] = '\0';
                    toolbox_extract_hwid(get_prop, info, &data, hardware,
                                         sizeof(hardware));
                    if (problem == 10UL) {
                        str_copy(error_text, sizeof(error_text),
                                 "Code 10（设备无法启动）");
                    } else if (problem == 12UL) {
                        str_copy(error_text, sizeof(error_text),
                                 "Code 12（资源不足）");
                    } else if (problem == 28UL) {
                        str_copy(error_text, sizeof(error_text),
                                 "Code 28（未安装驱动）");
                    } else {
                        sprintf(error_text, "Code %lu", problem);
                    }
                    sb_printf(out, "设备: %s\r\n  硬件ID: %s\r\n"
                                   "  错误码: %s (problem=%lu, status=0x%lx)\r\n",
                              name, hardware[0] != '\0' ? hardware : "(未提供)",
                              error_text, problem, (unsigned long)status);
                    count++;
                }
                destroy_list(info);
                info = NULL;
                if (count == 0) {
                    sb_puts(out, "未发现异常 PnP 设备（Problem=0）。\r\n");
                } else {
                    sb_printf(out, "异常 PnP 设备数量: %d\r\n", count);
                }
            }
        }
    }
    bootlog_count = 0;
    if (!runtime_is_nt5()) {
        sb_puts(out, "Win9x 启动日志异常记录（BOOTLOG.TXT LoadFailed/InitFailure）:\r\n");
        bootlog_count = toolbox_append_needle_lines(out, "C:\\BOOTLOG.TXT",
                                                    boot_needles, 2, 10,
                                                    "BOOTLOG", DSH98_TOOLBOX_REPORT_MAX,
                                                    65536UL);
        if (bootlog_count == 0) {
            sb_puts(out, "(BOOTLOG.TXT 中未找到 LoadFailed/InitFailure 行)\r\n");
        }
    }
    toolbox_trim_report(out, (size_t)DSH98_TOOLBOX_REPORT_MAX);
    if (setup_module != NULL) {
        FreeLibrary(setup_module);
    }
    if (config_module != NULL) {
        FreeLibrary(config_module);
    }
    ok = 1;
    return ok;
}

static void toolbox_append_minidump(sbuf *out)
{
    char windows_dir[MAX_PATH];
    char minidump_dir[MAX_PATH * 2];
    char pattern[MAX_PATH * 2];
    char best_name[MAX_PATH];
    WIN32_FIND_DATAA entry;
    WIN32_FIND_DATAA best_entry;
    HANDLE find_handle;
    FILETIME local_time;
    SYSTEMTIME stamp;
    int found;
    char time_text[64];
    char size_text[64];
    int has_size;

    windows_dir[0] = '\0';
    GetWindowsDirectoryA(windows_dir, (DWORD)sizeof(windows_dir));
    if (windows_dir[0] == '\0') {
        str_copy(windows_dir, sizeof(windows_dir), "C:\\WINDOWS");
    }
    if (!path_join_checked(minidump_dir, sizeof(minidump_dir), windows_dir,
                           "Minidump")) {
        sb_puts(out, "Minidump 目录路径过长。\r\n");
        return;
    }
    if (!path_join_checked(pattern, sizeof(pattern), minidump_dir, "*.dmp")) {
        sb_puts(out, "Minidump 匹配路径过长。\r\n");
        return;
    }
    found = 0;
    ZeroMemory(&best_entry, sizeof(best_entry));
    best_name[0] = '\0';
    find_handle = FindFirstFileA(pattern, &entry);
    if (find_handle != INVALID_HANDLE_VALUE) {
        do {
            if (entry.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
                continue;
            }
            if (!found ||
                CompareFileTime(&entry.ftLastWriteTime,
                                &best_entry.ftLastWriteTime) > 0) {
                found = 1;
                best_entry = entry;
                str_copy(best_name, sizeof(best_name), entry.cFileName);
            }
        } while (FindNextFileA(find_handle, &entry));
        FindClose(find_handle);
    }
    if (!found) {
        sb_printf(out, "Minidump: %s\\*.dmp 未发现文件。\r\n", minidump_dir);
        return;
    }
    time_text[0] = '\0';
    if (FileTimeToLocalFileTime(&best_entry.ftLastWriteTime, &local_time) &&
        FileTimeToSystemTime(&local_time, &stamp)) {
        sprintf(time_text, "%04d-%02d-%02d %02d:%02d:%02d",
                (int)stamp.wYear, (int)stamp.wMonth, (int)stamp.wDay,
                (int)stamp.wHour, (int)stamp.wMinute, (int)stamp.wSecond);
    }
    has_size = (best_entry.nFileSizeHigh != 0UL);
    if (has_size) {
        sprintf(size_text, "%.1f MB (高32位=%lu 低32位=%lu)",
                dsh98_uint64_mb(best_entry.nFileSizeLow, best_entry.nFileSizeHigh),
                best_entry.nFileSizeHigh, best_entry.nFileSizeLow);
    } else {
        sprintf(size_text, "%ld MB (%lu 字节)",
                bytes_to_mb(best_entry.nFileSizeLow), best_entry.nFileSizeLow);
    }
    sb_printf(out, "最新 Minidump: %s\r\n  时间: %s\r\n  大小: %s\r\n",
              best_name, time_text[0] != '\0' ? time_text : "(未知)", size_text);
}

static void toolbox_collect_bsod_nt5(sbuf *out)
{
    HMODULE module;
    dsh98_open_event_log_fn open_log;
    dsh98_read_event_log_fn read_log;
    dsh98_close_event_log_fn close_log;
    unsigned char buffer[16384];
    DWORD started;
    DWORD read_calls;
    int emitted;
    int generic_emitted;
    int ok;

    ok = 0;
    module = GetModuleHandleA("advapi32.dll");
    if (module == NULL) {
        module = LoadLibraryA("advapi32.dll");
    }
    open_log = NULL;
    read_log = NULL;
    close_log = NULL;
    if (module != NULL) {
        open_log = (dsh98_open_event_log_fn)(void *)GetProcAddress(module, "OpenEventLogA");
        read_log = (dsh98_read_event_log_fn)(void *)GetProcAddress(module, "ReadEventLogA");
        close_log = (dsh98_close_event_log_fn)(void *)GetProcAddress(module, "CloseEventLog");
    }
    sb_puts(out, "蓝屏筛查（NT5 系统事件日志 + Minidump）\r\n");
    sb_puts(out, "运行模式: ");
    sb_puts(out, runtime_mode_text());
    sb_puts(out, "\r\n");
    emitted = 0;
    generic_emitted = 0;
    read_calls = 0;
    started = GetTickCount();
    if (open_log == NULL || read_log == NULL || close_log == NULL) {
        sb_puts(out, "事件日志 API 不可用（advapi32 缺少导出）。\r\n");
    } else {
        HANDLE handle;
        DWORD bytes_read;
        DWORD minimum;

        handle = open_log(NULL, "System");
        if (handle == NULL) {
            sb_puts(out, "无法打开 System 事件日志。\r\n");
        } else {
            for (;;) {
                DWORD offset;

                if (read_calls >= 64 || emitted >= 10 ||
                    (GetTickCount() - started) >= 8000UL ||
                    out->len >= (size_t)DSH98_TOOLBOX_REPORT_MAX - 2200) {
                    break;
                }
                bytes_read = 0;
                minimum = 0;
                read_calls++;
                if (!read_log(handle, EVENTLOG_SEQUENTIAL_READ | EVENTLOG_BACKWARDS_READ,
                              0, buffer, (DWORD)sizeof(buffer), &bytes_read, &minimum)) {
                    break;
                }
                if (bytes_read == 0) {
                    break;
                }
                offset = 0;
                while (offset + sizeof(EVENTLOGRECORD) <= bytes_read &&
                       emitted < 10 &&
                       (GetTickCount() - started) < 8000UL &&
                       out->len < (size_t)DSH98_TOOLBOX_REPORT_MAX - 2200) {
                    EVENTLOGRECORD *record;
                    size_t record_length;
                    DWORD event_id;
                    int special;
                    char source_name[96];
                    char summary[200];
                    char stamp[48];
                    char data_text[160];
                    const char *base;
                    size_t source_limit;
                    size_t source_length;
                    DWORD word_index;
                    DWORD word_count;

                    record = (EVENTLOGRECORD *)(void *)(buffer + offset);
                    record_length = (size_t)record->Length;
                    if (record_length < sizeof(EVENTLOGRECORD) ||
                        offset + record_length > bytes_read) {
                        break;
                    }
                    event_id = (DWORD)(record->EventID & 0xFFFFUL);
                    special = (event_id == 1001UL || event_id == 1003UL);
                    if (!special && record->EventType != EVENTLOG_ERROR_TYPE) {
                        offset += record_length;
                        continue;
                    }
                    if (!special && generic_emitted >= 4) {
                        offset += record_length;
                        continue;
                    }
                    base = (const char *)record;
                    source_name[0] = '\0';
                    source_limit = record_length - sizeof(EVENTLOGRECORD);
                    source_length = bounded_strlen(base + sizeof(EVENTLOGRECORD),
                                                   source_limit);
                    if (source_length >= sizeof(source_name)) {
                        source_length = gbk_chunk_length(base + sizeof(EVENTLOGRECORD),
                                                         source_length,
                                                         sizeof(source_name) - 2);
                    }
                    memcpy(source_name, base + sizeof(EVENTLOGRECORD), source_length);
                    source_name[source_length] = '\0';
                    sanitize_line(source_name);
                    summary[0] = '\0';
                    if (record->NumStrings > 0 &&
                        record->StringOffset >= sizeof(EVENTLOGRECORD) &&
                        record->StringOffset < record_length) {
                        const char *strings;
                        size_t string_limit;

                        strings = base + record->StringOffset;
                        string_limit = record_length - record->StringOffset;
                        source_length = bounded_strlen(strings, string_limit);
                        if (source_length > 180) {
                            source_length = gbk_chunk_length(strings, source_length, 180);
                        }
                        if (source_length >= sizeof(summary)) {
                            source_length = sizeof(summary) - 1;
                        }
                        memcpy(summary, strings, source_length);
                        summary[source_length] = '\0';
                        sanitize_line(summary);
                        str_trim(summary);
                    }
                    if (summary[0] == '\0') {
                        str_copy(summary, sizeof(summary), source_name);
                    }
                    diag_event_time(record->TimeGenerated, stamp, sizeof(stamp));
                    data_text[0] = '\0';
                    if (record->DataLength >= 4 &&
                        record->DataOffset >= sizeof(EVENTLOGRECORD) &&
                        record->DataOffset + record->DataLength <= record_length) {
                        word_count = record->DataLength / 4;
                        if (word_count > 8) {
                            word_count = 8;
                        }
                        for (word_index = 0; word_index < word_count; word_index++) {
                            DWORD word;
                            char word_text[16];

                            memcpy(&word, base + record->DataOffset +
                                          word_index * 4, sizeof(word));
                            sprintf(word_text, "%s%08lx",
                                    word_index == 0 ? "" : " ",
                                    (unsigned long)word);
                            if (strlen(data_text) + strlen(word_text) + 1 <
                                sizeof(data_text)) {
                                strcat(data_text, word_text);
                            }
                        }
                    }
                    if (data_text[0] != '\0') {
                        sb_printf(out, "[%s] System/%s 事件 %lu%s\r\n"
                                       "  摘要: %s\r\n  数据(停机码/参数): %s\r\n",
                                  stamp, special ? "蓝屏相关" : "Error", event_id,
                                  special ? " (Save Dump/System Error)" : "",
                                  summary, data_text);
                    } else {
                        sb_printf(out, "[%s] System/%s 事件 %lu%s\r\n  摘要: %s\r\n",
                                  stamp, special ? "蓝屏相关" : "Error", event_id,
                                  special ? " (Save Dump/System Error)" : "",
                                  summary);
                    }
                    emitted++;
                    if (!special) {
                        generic_emitted++;
                    }
                    offset += record_length;
                }
            }
            close_log(handle);
        }
    }
    if (emitted == 0) {
        sb_puts(out, "未发现系统错误事件或 EventID 1001/1003 记录。\r\n");
    } else {
        sb_printf(out, "已提取系统事件记录: %d 条。\r\n", emitted);
    }
    toolbox_append_minidump(out);
    toolbox_trim_report(out, (size_t)DSH98_TOOLBOX_REPORT_MAX);
    ok = 1;
    (void)ok;
}

static void toolbox_collect_bsod_win9x(sbuf *out)
{
    static const char *const fault_needles[] = {
        "Exception", "Fault", "Fatal", "Error", "Stop", "Crash"
    };
    static const char *const boot_needles[] = {
        "InitFail", "LoadFail", "Fail", "Abort", "Stopped", "Error"
    };
    int count;

    sb_puts(out, "蓝屏/崩溃筛查（Win9x FAULTLOG.TXT + BOOTLOG.TXT）\r\n");
    sb_puts(out, "运行模式: ");
    sb_puts(out, runtime_mode_text());
    sb_puts(out, "\r\n");
    sb_puts(out, "FAULTLOG.TXT 最近崩溃异常记录:\r\n");
    count = toolbox_append_needle_lines(out, "C:\\FAULTLOG.TXT",
                                        fault_needles, 6, 10, "FAULTLOG",
                                        DSH98_TOOLBOX_REPORT_MAX, 32768UL);
    if (count == 0) {
        sb_puts(out, "(未在 FAULTLOG.TXT 中找到异常关键字)\r\n");
    }
    sb_puts(out, "BOOTLOG.TXT 异常中断点:\r\n");
    count = toolbox_append_needle_lines(out, "C:\\BOOTLOG.TXT",
                                        boot_needles, 6, 10, "BOOTLOG",
                                        DSH98_TOOLBOX_REPORT_MAX, 65536UL);
    if (count == 0) {
        sb_puts(out, "(未在 BOOTLOG.TXT 中找到异常行)\r\n");
    }
    toolbox_trim_report(out, (size_t)DSH98_TOOLBOX_REPORT_MAX);
}

static unsigned long toolbox_add_size(unsigned long left, unsigned long right)
{
    if (left > 0xFFFFFFFFUL - right) {
        return 0xFFFFFFFFUL;
    }
    return left + right;
}

static unsigned long toolbox_dir_bytes(const char *path, int depth,
                                       long *budget, int *hit)
{
    char pattern[MAX_PATH * 2];
    char child[MAX_PATH * 2];
    WIN32_FIND_DATAA entry;
    HANDLE find_handle;
    unsigned long total;

    total = 0;
    if (depth > DSH98_OUTBOX_MAX_DEPTH || *budget <= 0) {
        *hit = 1;
        return 0;
    }
    if (strlen(path) + 4 > sizeof(pattern)) {
        *hit = 1;
        return 0;
    }
    sprintf(pattern, "%s\\*", path);
    find_handle = FindFirstFileA(pattern, &entry);
    if (find_handle == INVALID_HANDLE_VALUE) {
        return 0;
    }
    do {
        if (strcmp(entry.cFileName, ".") == 0 || strcmp(entry.cFileName, "..") == 0) {
            continue;
        }
        if (*budget <= 0) {
            *hit = 1;
            break;
        }
        (*budget)--;
        if (entry.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
            if ((entry.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) == 0 &&
                path_join_checked(child, sizeof(child), path, entry.cFileName)) {
                total = toolbox_add_size(total,
                                         toolbox_dir_bytes(child, depth + 1, budget, hit));
            }
        } else {
            if (entry.nFileSizeHigh != 0UL) {
                total = 0xFFFFFFFFUL;
                *hit = 1;
            } else {
                total = toolbox_add_size(total, entry.nFileSizeLow);
            }
        }
        if (total == 0xFFFFFFFFUL) {
            *hit = 1;
            break;
        }
    } while (FindNextFileA(find_handle, &entry));
    FindClose(find_handle);
    return total;
}

static void toolbox_size_text(char *out, size_t size,
                              unsigned long low, unsigned long high)
{
    if (high != 0UL) {
        sprintf(out, "%.1f MB (高32位=%lu 低32位=%lu)",
                dsh98_uint64_mb(low, high), high, low);
    } else {
        sprintf(out, "%ld MB (%lu 字节)", bytes_to_mb(low), low);
    }
    (void)size;
}

static void toolbox_add_disk_path(sbuf *out, const char *label, const char *path,
                                  long *budget, char (*seen)[MAX_PATH * 2],
                                  int *seen_count, unsigned long *total)
{
    DWORD attributes;
    char canonical[MAX_PATH * 2];
    char size_text[96];
    unsigned long bytes;
    int hit;
    int index;
    int duplicate;

    if (path == NULL || path[0] == '\0') {
        return;
    }
    path_canonical_existing(path, canonical, sizeof(canonical));
    attributes = GetFileAttributesA(canonical);
    if (attributes == 0xFFFFFFFFUL ||
        (attributes & FILE_ATTRIBUTE_DIRECTORY) == 0) {
        return;
    }
    duplicate = 0;
    for (index = 0; index < *seen_count; index++) {
        if (str_ieq(seen[index], canonical)) {
            duplicate = 1;
            break;
        }
    }
    if (duplicate || *seen_count >= 16) {
        return;
    }
    str_copy(seen[*seen_count], MAX_PATH * 2, canonical);
    (*seen_count)++;
    hit = 0;
    bytes = toolbox_dir_bytes(canonical, 0, budget, &hit);
    *total = toolbox_add_size(*total, bytes);
    toolbox_size_text(size_text, sizeof(size_text), bytes, 0UL);
    sb_printf(out, "%s: %s\r\n  占用: %s%s\r\n", label, canonical, size_text,
              hit ? "（已达扫描上限）" : "");
}

typedef struct toolbox_bigfile {
    char name[80];
    unsigned long low;
    unsigned long high;
} toolbox_bigfile;

static void toolbox_collect_disk(sbuf *out)
{
    char seen[16][MAX_PATH * 2];
    char windows_dir[MAX_PATH];
    char temp_dir[MAX_PATH];
    char userprofile[260];
    char appdata[260];
    char localappdata[260];
    char path[MAX_PATH * 2];
    char pattern[MAX_PATH * 2];
    char root[4];
    char size_text[96];
    char label[80];
    WIN32_FIND_DATAA entry;
    HANDLE find_handle;
    long budget;
    int seen_count;
    int index;
    int big_count;
    int slot;
    unsigned long total;
    toolbox_bigfile big[8];

    seen_count = 0;
    budget = 20000L;
    total = 0;
    big_count = 0;
    windows_dir[0] = '\0';
    temp_dir[0] = '\0';
    userprofile[0] = '\0';
    appdata[0] = '\0';
    localappdata[0] = '\0';
    GetWindowsDirectoryA(windows_dir, (DWORD)sizeof(windows_dir));
    if (windows_dir[0] == '\0') {
        str_copy(windows_dir, sizeof(windows_dir), "C:\\WINDOWS");
    }
    GetTempPathA((DWORD)sizeof(temp_dir), temp_dir);
    GetEnvironmentVariableA("USERPROFILE", userprofile, (DWORD)sizeof(userprofile));
    GetEnvironmentVariableA("APPDATA", appdata, (DWORD)sizeof(appdata));
    GetEnvironmentVariableA("LOCALAPPDATA", localappdata, (DWORD)sizeof(localappdata));
    if (windows_dir[0] != '\0' && windows_dir[1] == ':') {
        root[0] = windows_dir[0];
        root[1] = ':';
        root[2] = '\\';
        root[3] = '\0';
    } else {
        str_copy(root, sizeof(root), "C:\\");
    }
    sb_puts(out, "系统盘空间清理建议（只读扫描，未执行任何删除）\r\n");
    sb_puts(out, "运行模式: ");
    sb_puts(out, runtime_mode_text());
    sb_puts(out, "\r\n系统盘: ");
    sb_puts(out, root);
    sb_puts(out, "\r\n");
    toolbox_add_disk_path(out, "临时目录 TEMP", temp_dir, &budget, seen,
                          &seen_count, &total);
    path_join(path, sizeof(path), windows_dir, "Temp");
    toolbox_add_disk_path(out, "系统临时目录", path, &budget, seen,
                          &seen_count, &total);
    path_join(path, sizeof(path), windows_dir, "Temporary Internet Files");
    toolbox_add_disk_path(out, "IE 缓存", path, &budget, seen, &seen_count, &total);
    path_join(path, sizeof(path), windows_dir, "Cookies");
    toolbox_add_disk_path(out, "IE Cookie", path, &budget, seen, &seen_count, &total);
    path_join(path, sizeof(path), root, "RECYCLED");
    toolbox_add_disk_path(out, "回收站", path, &budget, seen, &seen_count, &total);
    path_join(path, sizeof(path), root, "RECYCLER");
    toolbox_add_disk_path(out, "回收站", path, &budget, seen, &seen_count, &total);
    if (userprofile[0] != '\0') {
        path_join(path, sizeof(path), userprofile,
                  "Local Settings\\Temporary Internet Files");
        toolbox_add_disk_path(out, "用户 IE 缓存", path, &budget, seen,
                              &seen_count, &total);
        path_join(path, sizeof(path), userprofile, "Local Settings\\Temp");
        toolbox_add_disk_path(out, "用户临时目录", path, &budget, seen,
                              &seen_count, &total);
    }
    if (appdata[0] != '\0') {
        path_join(path, sizeof(path), appdata, "Mozilla\\Firefox\\Profiles");
        toolbox_add_disk_path(out, "Firefox 配置/缓存", path, &budget, seen,
                              &seen_count, &total);
    }
    if (localappdata[0] != '\0') {
        path_join(path, sizeof(path), localappdata,
                  "Google\\Chrome\\User Data\\Default\\Cache");
        toolbox_add_disk_path(out, "Chrome 缓存", path, &budget, seen,
                              &seen_count, &total);
        path_join(path, sizeof(path), localappdata,
                  "Microsoft\\Windows\\INetCache");
        toolbox_add_disk_path(out, "Windows IE 缓存", path, &budget, seen,
                              &seen_count, &total);
    }
    if (runtime_is_nt5()) {
        sprintf(pattern, "%s\\$NtUninstall*", windows_dir);
        find_handle = FindFirstFileA(pattern, &entry);
        if (find_handle != INVALID_HANDLE_VALUE) {
            do {
                if ((entry.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0 &&
                    strcmp(entry.cFileName, ".") != 0 &&
                    strcmp(entry.cFileName, "..") != 0) {
                    str_copy(label, sizeof(label), "XP 补丁备份");
                    if (path_join_checked(path, sizeof(path), windows_dir,
                                          entry.cFileName)) {
                        toolbox_add_disk_path(out, label, path, &budget, seen,
                                              &seen_count, &total);
                    }
                }
            } while (FindNextFileA(find_handle, &entry) && seen_count < 16);
            FindClose(find_handle);
        }
    }
    if (seen_count == 0) {
        sb_puts(out, "未发现常见冗余目录（TEMP/回收站/浏览器缓存/$NtUninstall*）。\r\n");
    }
    toolbox_size_text(size_text, sizeof(size_text), total, 0UL);
    sb_printf(out, "已扫描冗余目录合计: %s\r\n", size_text);
    sb_puts(out, "系统盘根目录超大文件（>=10 MB）:\r\n");
    sprintf(pattern, "%s*", root);
    find_handle = FindFirstFileA(pattern, &entry);
    if (find_handle != INVALID_HANDLE_VALUE) {
        do {
            if (entry.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
                continue;
            }
            if (strcmp(entry.cFileName, ".") == 0 ||
                strcmp(entry.cFileName, "..") == 0) {
                continue;
            }
            if (entry.nFileSizeHigh == 0UL &&
                entry.nFileSizeLow < 10UL * 1024UL * 1024UL) {
                continue;
            }
            if (big_count < 8) {
                slot = big_count;
                big_count++;
            } else {
                if (entry.nFileSizeHigh < big[7].high ||
                    (entry.nFileSizeHigh == big[7].high &&
                     entry.nFileSizeLow <= big[7].low)) {
                    continue;
                }
                slot = 7;
            }
            while (slot > 0 &&
                   (big[slot - 1].high < entry.nFileSizeHigh ||
                    (big[slot - 1].high == entry.nFileSizeHigh &&
                     big[slot - 1].low < entry.nFileSizeLow))) {
                big[slot] = big[slot - 1];
                slot--;
            }
            str_copy(big[slot].name, sizeof(big[slot].name), entry.cFileName);
            big[slot].low = entry.nFileSizeLow;
            big[slot].high = entry.nFileSizeHigh;
        } while (FindNextFileA(find_handle, &entry));
        FindClose(find_handle);
    }
    if (big_count == 0) {
        sb_puts(out, "(未发现 >=10 MB 的根目录文件)\r\n");
    } else {
        for (index = 0; index < big_count; index++) {
            toolbox_size_text(size_text, sizeof(size_text), big[index].low,
                              big[index].high);
            sb_printf(out, "  %s: %s\r\n", big[index].name, size_text);
        }
    }
    sb_puts(out, "说明: 以上仅为只读统计，请结合系统版本评估可清理项。\r\n");
    toolbox_trim_report(out, (size_t)DSH98_TOOLBOX_REPORT_MAX);
}

/* ------------------------------------------------------------------ */
/* v1.4.0 Milestone 2: outbox uploads and toolbox pipelines            */
/* ------------------------------------------------------------------ */
static void outbox_scan_dir(const char *dir, const char *prefix, int depth)
{
    char pattern[MAX_PATH * 2];
    char child[MAX_PATH * 2];
    char relative[260];
    WIN32_FIND_DATAA entry;
    HANDLE find_handle;

    if (depth > DSH98_OUTBOX_MAX_DEPTH || g_outbox_count >= DSH98_OUTBOX_MAX_FILES) {
        return;
    }
    if (strlen(dir) + 4 > sizeof(pattern)) {
        return;
    }
    sprintf(pattern, "%s\\*", dir);
    find_handle = FindFirstFileA(pattern, &entry);
    if (find_handle == INVALID_HANDLE_VALUE) {
        return;
    }
    do {
        if (strcmp(entry.cFileName, ".") == 0 || strcmp(entry.cFileName, "..") == 0) {
            continue;
        }
        if (g_outbox_count >= DSH98_OUTBOX_MAX_FILES) {
            break;
        }
        if (prefix[0] != '\0') {
            if (strlen(prefix) + 1 + strlen(entry.cFileName) >= sizeof(relative)) {
                continue;
            }
            sprintf(relative, "%s\\%s", prefix, entry.cFileName);
        } else {
            if (strlen(entry.cFileName) >= sizeof(relative)) {
                continue;
            }
            str_copy(relative, sizeof(relative), entry.cFileName);
        }
        if (!path_join_checked(child, sizeof(child), dir, entry.cFileName)) {
            continue;
        }
        if (entry.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
            if ((entry.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) == 0) {
                outbox_scan_dir(child, relative, depth + 1);
            }
        } else {
            str_copy(g_outbox_entries[g_outbox_count].relative, 260, relative);
            str_copy(g_outbox_entries[g_outbox_count].full, MAX_PATH * 2, child);
            g_outbox_entries[g_outbox_count].size = entry.nFileSizeLow;
            g_outbox_entries[g_outbox_count].size_high = entry.nFileSizeHigh;
            g_outbox_count++;
        }
    } while (FindNextFileA(find_handle, &entry));
    FindClose(find_handle);
}

static void toolbox_ascii_name(char *out, size_t size, const char *text)
{
    size_t index;
    size_t used;
    unsigned char value;

    used = 0;
    index = 0;
    while (text[index] != '\0' && used + 1 < size) {
        value = (unsigned char)text[index];
        if ((value >= (unsigned char)'A' && value <= (unsigned char)'Z') ||
            (value >= (unsigned char)'a' && value <= (unsigned char)'z') ||
            (value >= (unsigned char)'0' && value <= (unsigned char)'9') ||
            value == (unsigned char)'.' || value == (unsigned char)'_' ||
            value == (unsigned char)'-') {
            out[used] = (char)value;
        } else {
            out[used] = '_';
        }
        used++;
        index++;
    }
    out[used] = '\0';
    if (used == 0) {
        str_copy(out, size, "file");
    }
}

static void toolbox_build_upload_name(char *out, size_t size, int sequence,
                                      const char *relative)
{
    const char *base;
    const char *cursor;
    char clean[72];
    SYSTEMTIME stamp;
    size_t length;

    base = relative;
    cursor = relative;
    while (*cursor != '\0') {
        if (*cursor == '\\' || *cursor == '/') {
            base = cursor + 1;
        }
        cursor++;
    }
    toolbox_ascii_name(clean, sizeof(clean), base);
    length = strlen(clean);
    if (length > 48) {
        clean[48] = '\0';
    }
    length = strlen(clean);
    while (length > 0 && (clean[length - 1] == '.' || clean[length - 1] == ' ')) {
        clean[length - 1] = '\0';
        length--;
    }
    if (clean[0] == '\0') {
        str_copy(clean, sizeof(clean), "file");
    }
    GetLocalTime(&stamp);
    sprintf(out, "up_%04d%02d%02d_%02d%02d%02d_%02d_%s",
            (int)stamp.wYear, (int)stamp.wMonth, (int)stamp.wDay,
            (int)stamp.wHour, (int)stamp.wMinute, (int)stamp.wSecond,
            sequence, clean);
    if (strlen(out) >= size) {
        out[size - 1] = '\0';
    }
}

static void toolbox_attach_json_add(sbuf *array, int *count, const char *path,
                                    const char *name, long size, const char *sha)
{
    if (*count > 0) {
        sb_putc(array, ',');
    }
    sb_puts(array, "{\"path\":");
    sb_json_string(array, path);
    sb_puts(array, ",\"name\":");
    sb_json_string(array, name);
    sb_printf(array, ",\"size\":%ld", size);
    sb_puts(array, ",\"sha256\":");
    sb_json_string(array, sha);
    sb_puts(array, "}");
    (*count)++;
}

static void toolbox_log_menu(void)
{
    state_logf("===== 本地工具箱（本地执行，不发送网络请求） =====");
    state_logf("[1] 检查驱动");
    state_logf("[2] 蓝屏筛查");
    state_logf("[3] 空间清理建议");
    state_logf("[4] 系统信息");
    state_logf("[5] 上传文件");
    state_logf("[6] 上传文件并分析");
    state_logf("[7] 截图");
    state_logf("[8] 截图并分析");
    state_logf("[0] 取消工具箱模式");
    state_logf("请在输入框输入 1-8 后点击发送；输入 0 取消。");
}

static int toolbox_chat(client_conn *conn, const char *label, const char *prompt,
                        const char *attachments_json, int screenshot_flag)
{
    sbuf reply;
    char error[256];
    char session_id[64];
    char title[72];
    char record_error[256];
    int result;
    int ok;

    ok = 0;
    error[0] = '\0';
    session_id[0] = '\0';
    title[0] = '\0';
    record_error[0] = '\0';
    state_logf("我：%s", label);
    if (!sb_init(&reply, 512)) {
        state_logf("工具箱对话失败：内存不足");
        return 0;
    }
    result = client_chat_full(conn, prompt, attachments_json, screenshot_flag,
                              &reply, session_id, sizeof(session_id),
                              title, sizeof(title), error, sizeof(error));
    if (result == DSH98_RESULT_OK) {
        client_log_chat_reply("DSH：", reply.data);
        if (!client_record_turn(session_id, title, label, reply.data,
                                record_error, sizeof(record_error)) &&
            record_error[0] != '\0') {
            state_logf("保存会话记录失败：%s", record_error);
        }
        ok = 1;
    } else if (result == DSH98_RESULT_AUTH) {
        state_logf("工具箱对话被拒绝：%s", error);
        state_clear_token();
        conn->registered = 0;
    } else {
        state_logf("工具箱对话失败：%s", error);
    }
    sb_free(&reply);
    return ok;
}

static void toolbox_run_analysis(client_conn *conn, int choice, int connected)
{
    sbuf report;
    sbuf sys_info;
    sbuf diag_snapshot;
    sbuf prompt;
    char label[80];
    char instruction[512];
    int have_report;
    int have_sys;
    int have_diag;
    int have_prompt;

    have_report = 0;
    have_sys = 0;
    have_diag = 0;
    have_prompt = 0;
    label[0] = '\0';
    instruction[0] = '\0';
    if (!sb_init(&report, 1024)) {
        state_logf("工具箱采集失败：内存不足");
        return;
    }
    have_report = 1;
    if (choice == 1) {
        str_copy(label, sizeof(label), "工具箱[1] 检查驱动");
        toolbox_collect_drivers(&report);
        str_copy(instruction, sizeof(instruction),
                 "请分析以上异常设备与启动驱动加载失败记录，按可能性给出修复建议；"
                 "Win98/XP 环境下请避免建议删除系统文件，优先给出设备管理器/驱动重装与配置检查步骤。");
    } else if (choice == 2) {
        str_copy(label, sizeof(label), "工具箱[2] 蓝屏筛查");
        if (runtime_is_nt5()) {
            toolbox_collect_bsod_nt5(&report);
        } else {
            toolbox_collect_bsod_win9x(&report);
        }
        str_copy(instruction, sizeof(instruction),
                 "请根据以上事件日志/崩溃日志与 Minidump 信息分析蓝屏根因（如停机码、驱动冲突、内存或磁盘问题），"
                 "并给出按优先级排序的排查步骤。");
    } else if (choice == 3) {
        str_copy(label, sizeof(label), "工具箱[3] 空间清理建议");
        toolbox_collect_disk(&report);
        str_copy(instruction, sizeof(instruction),
                 "以上为只读扫描结果，客户端没有执行任何删除。请结合 Win98/XP 的系统安全边界，"
                 "指出哪些目录/文件可以安全清理、哪些不能删除，并估算大约可释放空间。");
    } else {
        str_copy(label, sizeof(label), "工具箱[4] 系统信息");
        if (sb_init(&sys_info, 1024)) {
            have_sys = 1;
            if (task_sys_info(&sys_info)) {
                sb_puts(&report, "sys.info:\r\n");
                sb_puts(&report, sys_info.data);
                sb_puts(&report, "\r\n\r\n");
            }
        }
        if (sb_init(&diag_snapshot, 1024)) {
            have_diag = 1;
            if (task_diag_snapshot(&diag_snapshot)) {
                sb_puts(&report, "diag.snapshot:\r\n");
                sb_puts(&report, diag_snapshot.data);
                sb_puts(&report, "\r\n");
            }
        }
        toolbox_trim_report(&report, (size_t)DSH98_TOOLBOX_REPORT_MAX);
        str_copy(instruction, sizeof(instruction),
                 "请根据以上完整系统信息与诊断快照生成设备健康与配置评估报告，"
                 "关注内存/磁盘余量、系统版本、运行模式与潜在风险，并给出可操作的改进建议。");
    }
    state_logf("本地采集完成：%s（%lu 字节）", label, (unsigned long)report.len);
    if (!connected) {
        state_logf("尚未连接主机，无法发送给大模型分析");
    } else if (sb_init(&prompt, 2048)) {
        have_prompt = 1;
        sb_puts(&prompt, "【本地工具箱采集结果】\r\n");
        sb_puts(&prompt, label);
        sb_puts(&prompt, "\r\n");
        sb_puts(&prompt, report.data != NULL ? report.data : "");
        sb_puts(&prompt, "\r\n");
        sb_puts(&prompt, instruction);
        if (strlen(prompt.data) > 32000) {
            toolbox_trim_report(&prompt, 32000);
        }
        toolbox_chat(conn, label, prompt.data, NULL, 0);
    }
    if (have_prompt) {
        sb_free(&prompt);
    }
    if (have_sys) {
        sb_free(&sys_info);
    }
    if (have_diag) {
        sb_free(&diag_snapshot);
    }
    if (have_report) {
        sb_free(&report);
    }
}

static void toolbox_run_upload(client_conn *conn, int also_chat)
{
    sbuf prompt;
    sbuf attachments;
    char outbox[MAX_PATH * 2];
    char upload_name[140];
    char host_path[MAX_PATH * 2];
    char host_name[160];
    char sha[65];
    char crc[9];
    char error[256];
    char size_text[96];
    long uploaded_size;
    unsigned long limit;
    int uploaded;
    int failed;
    int attachment_count;
    int index;
    int have_prompt;
    int have_attachments;
    int ok;

    have_prompt = 0;
    have_attachments = 0;
    uploaded = 0;
    failed = 0;
    attachment_count = 0;
    ok = 0;
    path_join(outbox, sizeof(outbox), conn->base_dir, DSH98_OUTBOX_DIR);
    if (!dir_ensure(outbox)) {
        state_logf("无法创建 outbox 目录");
        return;
    }
    g_outbox_count = 0;
    outbox_scan_dir(outbox, "", 0);
    if (g_outbox_count == 0) {
        state_logf("outbox 目录为空：请先将文件或文件夹放入 outbox\\ 目录后再选择上传");
        return;
    }
    if (!sb_init(&prompt, 2048) || !sb_init(&attachments, 512)) {
        state_logf("上传准备失败：内存不足");
        if (prompt.data != NULL) {
            sb_free(&prompt);
        }
        return;
    }
    have_prompt = 1;
    have_attachments = 1;
    sb_puts(&prompt,
            "我通过 DSH-98 客户端本地工具箱上传了 outbox 目录中的文件到宿主机 pulls 目录，"
            "请只读分析这些文件。\r\n");
    limit = runtime_is_nt5() ? DSH98_PUSH_LIMIT_NT5 : DSH98_PUSH_LIMIT_WIN9X;
    for (index = 0; index < g_outbox_count; index++) {
        if (g_outbox_entries[index].size_high != 0UL ||
            g_outbox_entries[index].size > limit) {
            state_logf("跳过超过当前设备上限的文件：%s（%lu 字节）",
                       g_outbox_entries[index].relative,
                       g_outbox_entries[index].size);
            failed++;
            continue;
        }
        toolbox_build_upload_name(upload_name, sizeof(upload_name), index + 1,
                                  g_outbox_entries[index].relative);
        error[0] = '\0';
        if (!client_upload_direct(conn, g_outbox_entries[index].full, upload_name,
                                  &uploaded_size, sha, crc,
                                  host_name, sizeof(host_name),
                                  host_path, sizeof(host_path),
                                  error, sizeof(error))) {
            state_logf("上传失败：%s（%s）", g_outbox_entries[index].relative, error);
            failed++;
            continue;
        }
        uploaded++;
        if (attachment_count < DSH98_TOOLBOX_MAX_ATTACHMENTS) {
            toolbox_attach_json_add(&attachments, &attachment_count, host_path,
                                    g_outbox_entries[index].relative, uploaded_size, sha);
        } else if (also_chat) {
            /* [5] is upload-only and never calls the model, so an attachment
             * limit notice there would be misleading.  Only [6] analyses. */
            state_logf("已上传但未附带到本次分析（超过 %d 个附件上限）：%s",
                       DSH98_TOOLBOX_MAX_ATTACHMENTS,
                       g_outbox_entries[index].relative);
        }
        sb_puts(&prompt, "文件: ");
        sb_puts(&prompt, g_outbox_entries[index].relative);
        sb_puts(&prompt, "\r\n宿主机保存路径: ");
        sb_puts(&prompt, host_path);
        sb_puts(&prompt, "\r\n大小: ");
        sprintf(size_text, "%ld", uploaded_size);
        sb_puts(&prompt, size_text);
        sb_puts(&prompt, " 字节\r\nSHA-256: ");
        sb_puts(&prompt, sha);
        sb_puts(&prompt, "\r\n");
        state_logf("已上传到宿主机：%s -> %s（%ld 字节）",
                   g_outbox_entries[index].relative, host_name, uploaded_size);
    }
    if (uploaded == 0) {
        state_logf("outbox 中没有文件上传成功（失败 %d 个）", failed);
    } else if (!also_chat) {
        state_logf("上传完成，共 %d 个文件（失败 %d 个），未调用大模型",
                   uploaded, failed);
    } else {
        if (prompt.len > 28000) {
            toolbox_trim_report(&prompt, 28000);
        }
        if (uploaded > attachment_count) {
            sb_printf(&prompt,
                      "\r\n注意：共上传 %d 个文件，本次分析仅附带前 %d 个附件，"
                      "其余 %d 个未附带；请分批重新放入 outbox 后再使用 [6]。",
                      uploaded, attachment_count, uploaded - attachment_count);
        }
        sb_puts(&prompt,
                "\r\n请读取以上宿主机 pulls 路径中的文件并分析其内容；"
                "如为二进制文件请说明文件类型与可见线索，最后用简洁中文给出结论。");
        if (prompt.len > 32000) {
            toolbox_trim_report(&prompt, 32000);
        }
        toolbox_chat(conn, "工具箱[6] 上传文件并分析", prompt.data,
                     attachments.data, 0);
        ok = 1;
    }
    if (have_attachments) {
        sb_free(&attachments);
    }
    if (have_prompt) {
        sb_free(&prompt);
    }
    (void)ok;
}

static void toolbox_run_screenshot(client_conn *conn, int also_chat)
{
    screen_shot shot;
    char host_path[MAX_PATH * 2];
    char host_name[DSH98_SHOT_NAME_MAX + 16];
    char sha[65];
    char crc[9];
    char error[256];
    char size_text[96];
    long uploaded_size;
    sbuf prompt;
    sbuf attachments;
    int attachment_count;
    int have_prompt;
    int have_attachments;

    have_prompt = 0;
    have_attachments = 0;
    attachment_count = 0;
    error[0] = '\0';
    ZeroMemory(&shot, sizeof(shot));
    if (!client_capture_screen_upload(conn, &shot,
                                      host_path, sizeof(host_path),
                                      host_name, sizeof(host_name),
                                      sha, sizeof(sha), crc, sizeof(crc),
                                      &uploaded_size, error, sizeof(error))) {
        state_logf("截图失败：%s", error);
        return;
    }
    state_logf("截图已保存并上传：%s（%dx%d，%d 位，%ld 字节）",
               shot.name, shot.width, shot.height, shot.bpp, uploaded_size);
    if (!also_chat) {
        state_logf("截图推送完成（未调用大模型）");
        return;
    }
    if (!sb_init(&prompt, 1024) || !sb_init(&attachments, 256)) {
        state_logf("截图分析准备失败：内存不足");
        if (prompt.data != NULL) {
            sb_free(&prompt);
        }
        return;
    }
    have_prompt = 1;
    have_attachments = 1;
    toolbox_attach_json_add(&attachments, &attachment_count, host_path,
                            shot.name, uploaded_size, sha);
    sb_puts(&prompt,
            "【本地工具箱-截图并分析】\r\n"
            "已最小化客户端窗口并抓取完整桌面，截图文件已推送到宿主机 pulls 目录。\r\n"
            "文件名: ");
    sb_puts(&prompt, shot.name);
    sb_puts(&prompt, "\r\n宿主机保存路径: ");
    sb_puts(&prompt, host_path);
    sb_puts(&prompt, "\r\n大小: ");
    sprintf(size_text, "%ld", uploaded_size);
    sb_puts(&prompt, size_text);
    sb_puts(&prompt, " 字节\r\n屏幕尺寸: ");
    sprintf(size_text, "%dx%d", shot.width, shot.height);
    sb_puts(&prompt, size_text);
    sb_puts(&prompt, "\r\n位深: ");
    sprintf(size_text, "%d", shot.bpp);
    sb_puts(&prompt, size_text);
    sb_puts(&prompt, "\r\nSHA-256: ");
    sb_puts(&prompt, sha);
    sb_puts(&prompt,
            "\r\n请直接查看该截图图片，描述画面内容，识别任何弹窗、报错文本或异常，"
            "并给出下一步排查建议。");
    toolbox_chat(conn, "工具箱[8] 截图并分析", prompt.data, attachments.data, 1);
    if (have_attachments) {
        sb_free(&attachments);
    }
    if (have_prompt) {
        sb_free(&prompt);
    }
}

static void toolbox_dispatch(client_conn *conn, int choice, int connected)
{
    if (choice >= 1 && choice <= 4) {
        toolbox_run_analysis(conn, choice, connected);
    } else if (choice == 5 || choice == 6) {
        if (!connected) {
            state_logf("尚未连接主机，无法上传 outbox 文件");
        } else {
            toolbox_run_upload(conn, choice == 6 ? 1 : 0);
        }
    } else if (choice == 7 || choice == 8) {
        if (!connected) {
            state_logf("尚未连接主机，无法上传截图");
        } else {
            toolbox_run_screenshot(conn, choice == 8 ? 1 : 0);
        }
    }
    if (connected) {
        client_status_refresh();
    } else {
        state_set_status("本地工具箱任务结束（未连接主机）");
    }
}

/* ------------------------------------------------------------------ */
/* Win32 GUI (pure GUI subsystem; no console code page handling)       */
/* ------------------------------------------------------------------ */
#define DSH98_WINDOW_CLASS   "DSH98ClientWnd"
#define DSH98_TIMER_ID       1
#define DSH98_TIMER_MS       350

/* Worker -> UI thread notifications processed by client_window_proc. */
#define DSH98_WM_ARCHIVE_LIST  (WM_APP + 1)
#define DSH98_WM_ARCHIVE_OPEN  (WM_APP + 2)

#define IDC_LABEL_HOST       1001
#define IDC_HOST             1002
#define IDC_LABEL_PORT       1003
#define IDC_PORT             1004
#define IDC_DISCOVER         1005
#define IDC_CONNECT          1006
#define IDC_DISCONNECT       1007
#define IDC_LABEL_CODE       1008
#define IDC_CODE             1009
#define IDC_PAIR             1010
#define IDC_HINT             1011
#define IDC_STATUS           1012
#define IDC_LABEL_TASKS      1013
#define IDC_TASKS            1014
#define IDC_LABEL_LOG        1015
#define IDC_LOG              1016
#define IDC_CHAT             1017
#define IDC_SEND             1018
#define IDC_VIEW             1019
#define IDC_NEWCHAT          1020
#define IDC_ARCHIVE          1021
#define IDC_HIDE             1022
#define IDC_TOOLBOX          1023

typedef struct gui_view {
    HWND hwnd;
    HWND label_host;
    HWND host;
    HWND label_port;
    HWND port;
    HWND discover;
    HWND connect;
    HWND disconnect;
    HWND label_code;
    HWND code;
    HWND pair;
    HWND hint;
    HWND status;
    HWND label_tasks;
    HWND tasks;
    HWND label_log;
    HWND log;
    HWND chat;
    HWND send;
    HWND view;
    HWND newchat;
    HWND archive;
    HWND hide;
    HWND toolbox;
    HFONT font;
    unsigned long seen_log;
    unsigned long seen_task;
    unsigned long seen_endpoint;
} gui_view;

static gui_view g_view;
static HINSTANCE g_instance;
static HANDLE g_worker = NULL;

static HWND gui_create_control(HWND parent, const char *class_name, const char *text,
                               DWORD style, int control_id)
{
    HWND control;

    control = CreateWindowExA(0, class_name, text, style, 0, 0, 10, 10, parent,
                              (HMENU)(unsigned int)control_id, g_instance, NULL);
    if (control != NULL && g_view.font != NULL) {
        SendMessageA(control, WM_SETFONT, (WPARAM)g_view.font, (LPARAM)1);
    }
    return control;
}

/* The "run log" is a read-only multiline EDIT: without ES_AUTOHSCROLL every
 * paragraph wraps at the window width, so model replies are never clipped at
 * the right edge.  The ring holds the last DSH98_LOG_MAX entries; the control
 * is rebuilt from it once it passes the Win9x-safe size, keeping live output
 * far below the 64 KB EDIT text window and the 32 KB default limit. */
#define DSH98_LOG_COMPACT_AT   56000

static char g_log_buffer[DSH98_LOG_MAX * (DSH98_LOG_LINE + 2) + 2];

static size_t gui_log_buffer_append(size_t used, const char *text, size_t length)
{
    size_t room;
    size_t take;

    if (text == NULL || length == 0) {
        return used;
    }
    if (used + 1 >= sizeof(g_log_buffer)) {
        return sizeof(g_log_buffer) - 1;
    }
    room = sizeof(g_log_buffer) - 1 - used;
    take = (length < room) ? length : room;
    memcpy(g_log_buffer + used, text, take);
    used += take;
    g_log_buffer[used] = '\0';
    return used;
}

/* Rebuild the log from the ring.  Ring entries are raw segments: segments of
 * one logical line (log_eol = 0) are concatenated first, then the whole line
 * is redacted when demo mode is on, so rules can match across chunk borders
 * and the EDIT only ever receives complete GBK characters. */
static void gui_log_rebuild(unsigned long log_seq)
{
    unsigned long start;
    unsigned long index;
    size_t used;
    int end_of_line;
    sbuf logical;
    sbuf redacted;

    start = (log_seq > DSH98_LOG_MAX) ? (log_seq - DSH98_LOG_MAX) : 0;
    used = 0;
    g_log_buffer[0] = '\0';
    ZeroMemory(&logical, sizeof(logical));
    ZeroMemory(&redacted, sizeof(redacted));
    if (!sb_init(&logical, 1024)) {
        return;
    }
    if (!sb_init(&redacted, 1024)) {
        sb_free(&logical);
        return;
    }
    for (index = start; index < log_seq; index++) {
        char segment[DSH98_LOG_LINE];

        EnterCriticalSection(&g_state.lock);
        str_copy(segment, sizeof(segment), g_state.log_ring[index % DSH98_LOG_MAX]);
        end_of_line = (int)g_state.log_eol[index % DSH98_LOG_MAX];
        LeaveCriticalSection(&g_state.lock);
        sb_puts(&logical, segment);
        if (!end_of_line) {
            continue;
        }
        sb_reset(&redacted);
        redact_sensitive_to_sbuf(logical.data, &redacted);
        used = gui_log_buffer_append(used, redacted.data, redacted.len);
        used = gui_log_buffer_append(used, "\r\n", 2);
        sb_reset(&logical);
    }
    if (logical.len > 0) {
        sb_reset(&redacted);
        redact_sensitive_to_sbuf(logical.data, &redacted);
        used = gui_log_buffer_append(used, redacted.data, redacted.len);
    }
    sb_free(&logical);
    sb_free(&redacted);
    SetWindowTextA(g_view.log, g_log_buffer);
    SendMessageA(g_view.log, EM_SETSEL, (WPARAM)used, (LPARAM)used);
    SendMessageA(g_view.log, EM_SCROLLCARET, 0, 0);
}

static void gui_log_append(const char *line, int end_of_line)
{
    int length;

    length = GetWindowTextLengthA(g_view.log);
    SendMessageA(g_view.log, EM_SETSEL, (WPARAM)length, (LPARAM)length);
    SendMessageA(g_view.log, EM_REPLACESEL, (WPARAM)FALSE, (LPARAM)line);
    if (end_of_line) {
        SendMessageA(g_view.log, EM_REPLACESEL, (WPARAM)FALSE, (LPARAM)"\r\n");
    }
    SendMessageA(g_view.log, EM_SCROLLCARET, 0, 0);
}

/* Desktop work area (screen minus taskbar).  Windows 95/98 expose it through
 * SystemParametersInfo, so a 640x480 desktop gets a window that actually fits
 * instead of one whose bottom row lives below the screen edge. */
static void gui_work_area(RECT *work)
{
    int screen_width;
    int screen_height;

    screen_width = GetSystemMetrics(SM_CXSCREEN);
    screen_height = GetSystemMetrics(SM_CYSCREEN);
    work->left = 0;
    work->top = 0;
    work->right = screen_width;
    work->bottom = screen_height;
    if (SystemParametersInfoA(SPI_GETWORKAREA, 0, work, 0) == FALSE) {
        work->left = 0;
        work->top = 0;
        work->right = screen_width;
        work->bottom = screen_height;
    }
    if (work->right <= work->left || work->bottom <= work->top) {
        work->left = 0;
        work->top = 0;
        work->right = screen_width;
        work->bottom = screen_height;
    }
}

/* Default window size, shrunk to the work area and centred on it. */
static void gui_initial_bounds(int *x, int *y, int *width, int *height)
{
    RECT work;
    int work_width;
    int work_height;

    gui_work_area(&work);
    work_width = (int)(work.right - work.left);
    work_height = (int)(work.bottom - work.top);
    *width = 720;
    *height = 560;
    if (work_width > 0 && *width > work_width - 8) {
        *width = work_width - 8;
    }
    if (work_height > 0 && *height > work_height - 8) {
        *height = work_height - 8;
    }
    if (*width < 480) {
        *width = 480;
    }
    if (*height < 320) {
        *height = 320;
    }
    *x = work.left + (work_width - *width) / 2;
    *y = work.top + (work_height - *height) / 2;
    if (*x < work.left) {
        *x = work.left;
    }
    if (*y < work.top) {
        *y = work.top;
    }
}

/* Minimum tracking size for WM_GETMINMAXINFO, clamped to the work area so a
 * 640x480 desktop can still shrink the window until the send row is visible. */
static void gui_min_track_size(int *width, int *height)
{
    RECT work;
    int work_width;
    int work_height;

    gui_work_area(&work);
    work_width = (int)(work.right - work.left);
    work_height = (int)(work.bottom - work.top);
    *width = 640;
    *height = 460;
    if (work_width > 0 && *width > work_width - 8) {
        *width = work_width - 8;
    }
    if (work_height > 0 && *height > work_height - 8) {
        *height = work_height - 8;
    }
    if (*width < 480) {
        *width = 480;
    }
    if (*height < 320) {
        *height = 320;
    }
}

static void gui_layout(HWND hwnd)
{
    RECT client;
    int width;
    int height;
    int margin;
    int gap;
    int row_height;
    int label_height;
    int y;
    int chat_top;
    int input_row;
    int tool_row;
    int list_top;
    int tasks_top;
    int tasks_height;
    int log_label_top;
    int log_top;
    int log_height;
    int available;
    int button_right;
    int discover_width;
    int connect_width;
    int disconnect_width;
    int newchat_width;
    int archive_width;
    int toolbox_width;
    int status_width;

    if (g_view.host == NULL || GetClientRect(hwnd, &client) == FALSE) {
        return;
    }
    width = (int)(client.right - client.left);
    height = (int)(client.bottom - client.top);
    if (width < 200 || height < 200) {
        return;
    }
    margin = 8;
    gap = 6;
    row_height = 24;
    label_height = 16;

    discover_width = 84;
    connect_width = 84;
    disconnect_width = 64;
    button_right = width - margin;

    y = margin;
    MoveWindow(g_view.label_host, margin, y + 4, 40, label_height, TRUE);
    MoveWindow(g_view.host, margin + 42, y, 150, row_height, TRUE);
    MoveWindow(g_view.label_port, margin + 42 + 154, y + 4, 34, label_height, TRUE);
    MoveWindow(g_view.port, margin + 42 + 154 + 36, y, 56, row_height, TRUE);
    MoveWindow(g_view.disconnect, button_right - disconnect_width, y, disconnect_width, row_height, TRUE);
    button_right -= disconnect_width + gap;
    MoveWindow(g_view.connect, button_right - connect_width, y, connect_width, row_height, TRUE);
    button_right -= connect_width + gap;
    MoveWindow(g_view.discover, button_right - discover_width, y, discover_width, row_height, TRUE);

    y += row_height + gap;
    MoveWindow(g_view.label_code, margin, y + 4, 48, label_height, TRUE);
    MoveWindow(g_view.code, margin + 50, y, 72, row_height, TRUE);
    MoveWindow(g_view.pair, margin + 50 + 76, y, 100, row_height, TRUE);
    MoveWindow(g_view.hint, margin + 50 + 76 + 104, y + 4,
               width - (margin + 50 + 76 + 104) - margin, label_height, TRUE);

    y += row_height + gap;
    status_width = width - margin * 2 - 118 - gap;
    if (status_width < 60) {
        status_width = 60;
    }
    MoveWindow(g_view.status, margin, y, status_width, label_height + 4, TRUE);
    if (g_view.hide != NULL) {
        MoveWindow(g_view.hide, width - margin - 118, y, 118, label_height + 4, TRUE);
    }

    list_top = y + label_height + 4 + gap;
    /* Two bottom rows: the chat input row sits on the window bottom edge and
     * the conversation tool row (新建对话 / 历史归档) directly above it, so a
     * 640x480 desktop still shows the input row completely. */
    newchat_width = 96;
    archive_width = 96;
    toolbox_width = 96;
    input_row = height - margin - row_height;
    tool_row = input_row - gap - row_height;
    chat_top = tool_row;
    if (chat_top < list_top + 120) {
        chat_top = list_top + 120;
    }
    if (chat_top > tool_row) {
        chat_top = tool_row;
    }
    available = chat_top - gap - list_top;
    if (available < 100) {
        available = 100;
    }
    tasks_top = list_top + label_height + 2;
    tasks_height = (available * 45) / 100;
    {
        int max_tasks;

        /* Keep a usable log area on low-resolution desktops: the task list
         * absorbs the squeeze first so the log and the bottom input row stay
         * visible.  90 = log label (18) + gap (6) + minimum log (48) +
         * layout slack (18). */
        max_tasks = available - 90;
        if (max_tasks < 24) {
            max_tasks = 24;
        }
        if (tasks_height > max_tasks) {
            tasks_height = max_tasks;
        }
    }
    if (tasks_height < 32) {
        tasks_height = 32;
    }
    log_label_top = tasks_top + tasks_height + gap;
    log_top = log_label_top + label_height + 2;
    log_height = chat_top - gap - log_top;
    if (log_height < 24) {
        log_height = 24;
    }
    MoveWindow(g_view.label_tasks, margin, list_top, width - margin * 2, label_height, TRUE);
    MoveWindow(g_view.tasks, margin, tasks_top, width - margin * 2, tasks_height, TRUE);
    MoveWindow(g_view.label_log, margin, log_label_top, width - margin * 2, label_height, TRUE);
    MoveWindow(g_view.log, margin, log_top, width - margin * 2, log_height, TRUE);
    MoveWindow(g_view.chat, margin, input_row,
               width - margin * 2 - 84 - gap - 84 - gap, row_height, TRUE);
    MoveWindow(g_view.view, width - margin - 84 - gap - 84, input_row, 84, row_height, TRUE);
    MoveWindow(g_view.send, width - margin - 84, input_row, 84, row_height, TRUE);
    MoveWindow(g_view.newchat, margin, tool_row, newchat_width, row_height, TRUE);
    MoveWindow(g_view.archive, margin + newchat_width + gap, tool_row,
               archive_width, row_height, TRUE);
    MoveWindow(g_view.toolbox, margin + newchat_width + gap + archive_width + gap,
               tool_row, toolbox_width, row_height, TRUE);
}

/* Apply the demo-mode presentation to the host/pairing editors.  Only the
 * displayed text changes; g_state.host / token and the ini stay real. */
static void gui_apply_hide_mode(void)
{
    char host[64];
    int hidden;

    EnterCriticalSection(&g_state.lock);
    hidden = g_state.hide_sensitive;
    str_copy(host, sizeof(host), g_state.host);
    LeaveCriticalSection(&g_state.lock);
    if (g_view.host != NULL) {
        if (hidden) {
            SetWindowTextA(g_view.host, "[IP已隐藏]");
            SendMessageA(g_view.host, EM_SETREADONLY, (WPARAM)TRUE, 0);
        } else {
            SetWindowTextA(g_view.host, host[0] != '\0' ? host : "127.0.0.1");
            SendMessageA(g_view.host, EM_SETREADONLY, (WPARAM)FALSE, 0);
        }
    }
    if (g_view.code != NULL) {
        SendMessageA(g_view.code, EM_SETPASSWORDCHAR,
                     (WPARAM)(hidden ? (unsigned char)'*' : (unsigned char)0), 0);
        InvalidateRect(g_view.code, NULL, TRUE);
    }
}

static int hide_sensitive_active(void)
{
    int hidden;

    EnterCriticalSection(&g_state.lock);
    hidden = g_state.hide_sensitive;
    LeaveCriticalSection(&g_state.lock);
    return hidden;
}

static void gui_create_controls(HWND hwnd)
{
    DWORD edit_style;
    DWORD log_style;
    DWORD button_style;
    DWORD static_style;
    DWORD list_style;

    edit_style = WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL;
    log_style = WS_CHILD | WS_VISIBLE | WS_BORDER | WS_VSCROLL |
                ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL;
    button_style = WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON;
    static_style = WS_CHILD | WS_VISIBLE | SS_LEFT | SS_NOPREFIX;
    list_style = WS_CHILD | WS_VISIBLE | WS_BORDER | WS_VSCROLL | WS_TABSTOP |
                 LBS_NOINTEGRALHEIGHT;

    g_view.font = (HFONT)GetStockObject(ANSI_VAR_FONT);

    g_view.label_host = gui_create_control(hwnd, "STATIC", "服务器", static_style, IDC_LABEL_HOST);
    g_view.host = gui_create_control(hwnd, "EDIT", "", edit_style, IDC_HOST);
    g_view.label_port = gui_create_control(hwnd, "STATIC", "端口", static_style, IDC_LABEL_PORT);
    g_view.port = gui_create_control(hwnd, "EDIT", "", edit_style | ES_NUMBER, IDC_PORT);
    g_view.discover = gui_create_control(hwnd, "BUTTON", "自动发现", button_style, IDC_DISCOVER);
    g_view.connect = gui_create_control(hwnd, "BUTTON", "重新连接", button_style, IDC_CONNECT);
    g_view.disconnect = gui_create_control(hwnd, "BUTTON", "断开", button_style, IDC_DISCONNECT);

    g_view.label_code = gui_create_control(hwnd, "STATIC", "配对码", static_style, IDC_LABEL_CODE);
    g_view.code = gui_create_control(hwnd, "EDIT", "", edit_style | ES_NUMBER, IDC_CODE);
    g_view.pair = gui_create_control(hwnd, "BUTTON", "配对并连接", button_style, IDC_PAIR);
    g_view.hint = gui_create_control(hwnd, "STATIC",
                                     "配对码请在台式机 DSH98 管理界面生成（10 分钟内有效）",
                                     static_style, IDC_HINT);

    g_view.status = gui_create_control(hwnd, "STATIC", "未连接", static_style, IDC_STATUS);
    g_view.hide = gui_create_control(hwnd, "BUTTON", "隐藏敏感信息",
                                     WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_AUTOCHECKBOX,
                                     IDC_HIDE);
    g_view.label_tasks = gui_create_control(hwnd, "STATIC", "任务记录", static_style, IDC_LABEL_TASKS);
    g_view.tasks = gui_create_control(hwnd, "LISTBOX", "",
                                      list_style | WS_TABSTOP | LBS_NOTIFY, IDC_TASKS);
    g_view.label_log = gui_create_control(hwnd, "STATIC", "运行日志", static_style, IDC_LABEL_LOG);
    g_view.log = gui_create_control(hwnd, "EDIT", "", log_style, IDC_LOG);
    if (g_view.log != NULL) {
        /* Lift the 32 KB default EDIT limit.  Win9x keeps the frozen 64 KB
         * ceiling (predictable 16-bit limit); Win2K/XP widens it to 1 MB so
         * the 16,000-byte reply previews fit comfortably. */
        SendMessageA(g_view.log, EM_SETLIMITTEXT, (WPARAM)edit_limit_bytes(), 0);
    }
    g_view.chat = gui_create_control(hwnd, "EDIT", "", edit_style, IDC_CHAT);
    if (g_view.chat != NULL) {
        /* Long Chinese input must survive the round trip: the edit control
         * accepts up to DSH98_CHAT_MAX - 1 bytes and the send handler reads
         * the same amount, instead of the old 1024-byte silent cut. */
        SendMessageA(g_view.chat, EM_SETLIMITTEXT, (WPARAM)(DSH98_CHAT_MAX - 1), 0);
    }
    g_view.send = gui_create_control(hwnd, "BUTTON", "发送", button_style, IDC_SEND);
    g_view.view = gui_create_control(hwnd, "BUTTON", "查看全文", button_style, IDC_VIEW);
    g_view.newchat = gui_create_control(hwnd, "BUTTON", "新建对话", button_style, IDC_NEWCHAT);
    g_view.archive = gui_create_control(hwnd, "BUTTON", "历史归档", button_style, IDC_ARCHIVE);
    g_view.toolbox = gui_create_control(hwnd, "BUTTON", "工具箱", button_style, IDC_TOOLBOX);

    SetWindowTextA(g_view.port, "8765");
    if (g_state.host[0] != '\0') {
        SetWindowTextA(g_view.host, g_state.host);
    } else {
        SetWindowTextA(g_view.host, "127.0.0.1");
    }
    {
        char port_text[16];
        sprintf(port_text, "%d", g_state.port);
        SetWindowTextA(g_view.port, port_text);
    }
    EnterCriticalSection(&g_state.lock);
    g_view.seen_endpoint = g_state.endpoint_seq;
    LeaveCriticalSection(&g_state.lock);
    /* Restore the persisted demo-mode checkbox and apply its presentation
     * before the first paint. */
    if (g_view.hide != NULL) {
        SendMessageA(g_view.hide, BM_SETCHECK,
                     (WPARAM)(hide_sensitive_active() ? BST_CHECKED : BST_UNCHECKED), 0);
    }
    gui_apply_hide_mode();
}

/* Append only the newly published rows so the listboxes do not flicker. */
static void gui_refresh(void)
{
    char status[200];
    char status_display[512];
    char line[DSH98_LOG_LINE];
    char task_display[512];
    char host_text[64];
    char port_text[16];
    unsigned long log_seq;
    unsigned long task_seq;
    unsigned long endpoint_seq;
    int endpoint_port;
    int count;
    int log_eol;
    int hide_sensitive;

    if (g_view.hwnd == NULL) {
        return;
    }
    EnterCriticalSection(&g_state.lock);
    str_copy(status, sizeof(status), g_state.status);
    log_seq = g_state.log_seq;
    task_seq = g_state.task_seq;
    endpoint_seq = g_state.endpoint_seq;
    hide_sensitive = g_state.hide_sensitive;
    LeaveCriticalSection(&g_state.lock);
    redact_sensitive_text(status, status_display, sizeof(status_display));
    SetWindowTextA(g_view.status, status_display);

    /* UDP discovery publishes host/port from the worker thread; mirror the
     * new endpoint into the "服务器/端口" edit boxes so a following
     * "配对并连接" click targets the discovered host, not the stale default.
     * In demo mode the host stays masked while the port may still update. */
    if (endpoint_seq != g_view.seen_endpoint) {
        EnterCriticalSection(&g_state.lock);
        str_copy(host_text, sizeof(host_text), g_state.host);
        endpoint_port = g_state.port;
        LeaveCriticalSection(&g_state.lock);
        if (host_text[0] != '\0' && !hide_sensitive) {
            SetWindowTextA(g_view.host, host_text);
        }
        sprintf(port_text, "%d", endpoint_port);
        SetWindowTextA(g_view.port, port_text);
        g_view.seen_endpoint = endpoint_seq;
    }

    if (log_seq < g_view.seen_log) {
        g_log_buffer[0] = '\0';
        SetWindowTextA(g_view.log, "");
        g_view.seen_log = 0;
    }
    if (hide_sensitive) {
        /* Demo mode renders whole logical lines, so the EDIT is always
         * rebuilt from the raw ring instead of incrementally appended. */
        if (log_seq != g_view.seen_log) {
            SendMessageA(g_view.log, WM_SETREDRAW, (WPARAM)FALSE, 0);
            gui_log_rebuild(log_seq);
            g_view.seen_log = log_seq;
            SendMessageA(g_view.log, WM_SETREDRAW, (WPARAM)TRUE, 0);
            InvalidateRect(g_view.log, NULL, TRUE);
        }
    } else if (log_seq > g_view.seen_log) {
        /* Batch appends with redraw disabled: a long reply is several ring
         * entries, and repainting the EDIT after every entry is what made
         * Win98 stutter.  One repaint at the end is enough. */
        SendMessageA(g_view.log, WM_SETREDRAW, (WPARAM)FALSE, 0);
        while (g_view.seen_log < log_seq) {
            if (GetWindowTextLengthA(g_view.log) > DSH98_LOG_COMPACT_AT) {
                gui_log_rebuild(log_seq);
                g_view.seen_log = log_seq;
                break;
            }
            EnterCriticalSection(&g_state.lock);
            str_copy(line, sizeof(line), g_state.log_ring[g_view.seen_log % DSH98_LOG_MAX]);
            log_eol = (int)g_state.log_eol[g_view.seen_log % DSH98_LOG_MAX];
            LeaveCriticalSection(&g_state.lock);
            gui_log_append(line, log_eol);
            g_view.seen_log++;
        }
        SendMessageA(g_view.log, WM_SETREDRAW, (WPARAM)TRUE, 0);
        InvalidateRect(g_view.log, NULL, TRUE);
    }

    if (task_seq < g_view.seen_task) {
        SendMessageA(g_view.tasks, LB_RESETCONTENT, 0, 0);
        g_view.seen_task = 0;
    }
    while (g_view.seen_task < task_seq) {
        EnterCriticalSection(&g_state.lock);
        str_copy(line, sizeof(line), g_state.task_ring[g_view.seen_task % DSH98_TASK_MAX]);
        LeaveCriticalSection(&g_state.lock);
        redact_sensitive_text(line, task_display, sizeof(task_display));
        SendMessageA(g_view.tasks, LB_ADDSTRING, 0, (LPARAM)task_display);
        g_view.seen_task++;
        count = (int)SendMessageA(g_view.tasks, LB_GETCOUNT, 0, 0);
        /* The ring is sized for NT5 (200 rows); Win9x displays the newest 100. */
        if (count > task_history_limit()) {
            SendMessageA(g_view.tasks, LB_DELETESTRING, 0, 0);
            count = (int)SendMessageA(g_view.tasks, LB_GETCOUNT, 0, 0);
        }
        SendMessageA(g_view.tasks, LB_SETTOPINDEX, (WPARAM)(count - 1), 0);
    }
}

/* v1.4.0: double-clicking a task row shows the full detail text.  The task
 * ring is mapped from the listbox row via seen_task (the listbox always holds
 * the newest task_history_limit() rows), and demo/redaction mode is applied
 * to the displayed copy only. */
static void show_task_detail(HWND owner)
{
    char detail[DSH98_TASK_DETAIL_LINE];
    char row[DSH98_TASK_LINE];
    char display[DSH98_TASK_DETAIL_LINE * 3 + 64];
    unsigned long seq;
    int count;
    int index;
    int hidden;

    if (g_view.tasks == NULL) {
        return;
    }
    index = (int)SendMessageA(g_view.tasks, LB_GETCURSEL, 0, 0);
    if (index == LB_ERR) {
        return;
    }
    count = (int)SendMessageA(g_view.tasks, LB_GETCOUNT, 0, 0);
    if (count <= 0 || (unsigned long)count > g_view.seen_task) {
        return;
    }
    seq = g_view.seen_task - (unsigned long)count + (unsigned long)index;
    EnterCriticalSection(&g_state.lock);
    str_copy(detail, sizeof(detail),
             g_state.task_detail_ring[seq % DSH98_TASK_MAX]);
    str_copy(row, sizeof(row), g_state.task_ring[seq % DSH98_TASK_MAX]);
    hidden = g_state.hide_sensitive;
    LeaveCriticalSection(&g_state.lock);
    if (detail[0] == '\0') {
        str_copy(detail, sizeof(detail), row);
    }
    if (hidden) {
        redact_sensitive_text(detail, display, sizeof(display));
    } else {
        str_copy(display, sizeof(display), detail);
    }
    MessageBoxA(owner, display, "任务详情", MB_OK | MB_ICONINFORMATION);
}

static void gui_apply_host_port(void)
{
    char host[64];
    char port_text[16];
    long port;
    int hidden;

    GetWindowTextA(g_view.host, host, (int)sizeof(host));
    host[sizeof(host) - 1] = '\0';
    str_trim(host);
    GetWindowTextA(g_view.port, port_text, (int)sizeof(port_text));
    port_text[sizeof(port_text) - 1] = '\0';
    str_trim(port_text);
    port = strtol(port_text, NULL, 10);
    EnterCriticalSection(&g_state.lock);
    hidden = g_state.hide_sensitive;
    /* Never overwrite the real host with the demo mask; the port still
     * applies so the connection remains usable while hidden. */
    if (host[0] != '\0' && !hidden) {
        str_copy(g_state.host, sizeof(g_state.host), host);
    }
    if (port > 0 && port <= 65535) {
        g_state.port = (int)port;
    }
    LeaveCriticalSection(&g_state.lock);
    config_save();
}

/* ------------------------------------------------------------------ */
/* 16 KB paged full-text reader (Win32, read-only)                     */
/* ------------------------------------------------------------------ */
#define DSH98_VIEWER_CLASS   "DSH98ViewerWnd"
#define IDC_VIEWER_EDIT      2001
#define IDC_VIEWER_PREV      2002
#define IDC_VIEWER_NEXT      2003
#define IDC_VIEWER_OPEN      2004
#define IDC_VIEWER_STATUS    2005

typedef struct viewer_state {
    HWND hwnd;
    HWND edit;
    HWND status;
    HWND prev;
    HWND next;
    HWND open;
    sbuf data;
    sbuf display;
    int display_hidden;
    int loaded;
    size_t page_start[DSH98_VIEW_MAX_PAGES];
    unsigned long page_count;
    unsigned long page;
} viewer_state;

static viewer_state g_viewer;
static char g_viewer_page[DSH98_VIEW_PAGE + 2];
static int g_viewer_class = 0;

static void viewer_layout(HWND hwnd)
{
    RECT client;
    int width;
    int height;
    int margin;
    int button_height;
    int status_height;
    int buttons_top;
    int status_top;
    int edit_height;

    if (g_viewer.edit == NULL || GetClientRect(hwnd, &client) == FALSE) {
        return;
    }
    width = (int)(client.right - client.left);
    height = (int)(client.bottom - client.top);
    if (width < 200 || height < 160) {
        return;
    }
    margin = 8;
    button_height = 26;
    status_height = 18;
    buttons_top = height - margin - button_height;
    status_top = buttons_top - status_height - 4;
    edit_height = status_top - margin - 4;
    if (edit_height < 40) {
        edit_height = 40;
    }
    MoveWindow(g_viewer.edit, margin, margin, width - margin * 2, edit_height, TRUE);
    MoveWindow(g_viewer.status, margin, status_top, width - margin * 2, status_height, TRUE);
    MoveWindow(g_viewer.prev, margin, buttons_top, 84, button_height, TRUE);
    MoveWindow(g_viewer.next, margin + 90, buttons_top, 84, button_height, TRUE);
    MoveWindow(g_viewer.open, margin + 180, buttons_top, 96, button_height, TRUE);
}

/* Render exactly one page (<= 16 KB) into the read-only EDIT.  Page
 * boundaries were aligned to GBK and CRLF while splitting, so the control
 * never sees a partial character or a bare LF and never holds more than
 * 16 KB of text (the primary defence against Win9x EDIT stalls). */
static void viewer_render(void)
{
    size_t start;
    size_t end;
    size_t length;
    char status[200];

    if (g_viewer.edit == NULL) {
        return;
    }
    if (!g_viewer.loaded || g_viewer.page_count == 0) {
        SetWindowTextA(g_viewer.edit, "");
        SetWindowTextA(g_viewer.status,
                       "未加载聊天记录；点击“打开文件”选择 inbox\\chat_*.txt。");
        return;
    }
    if (g_viewer.page >= g_viewer.page_count) {
        g_viewer.page = g_viewer.page_count - 1;
    }
    start = g_viewer.page_start[g_viewer.page];
    if (g_viewer.page + 1 < g_viewer.page_count) {
        end = g_viewer.page_start[g_viewer.page + 1];
    } else {
        end = g_viewer.display.len;
    }
    length = end - start;
    if (length > DSH98_VIEW_PAGE) {
        length = DSH98_VIEW_PAGE;
    }
    memcpy(g_viewer_page, g_viewer.display.data + start, length);
    g_viewer_page[length] = '\0';
    SetWindowTextA(g_viewer.edit, g_viewer_page);
    SendMessageA(g_viewer.edit, EM_SETSEL, 0, 0);
    SendMessageA(g_viewer.edit, EM_SCROLLCARET, 0, 0);
    str_format(status, sizeof(status), "第 %lu / %lu 页 · 共 %lu 字节",
               g_viewer.page + 1, g_viewer.page_count,
               (unsigned long)g_viewer.display.len);
    SetWindowTextA(g_viewer.status, status);
}

/* Re-split the current display buffer into 16 KB, GBK/CRLF-aligned pages. */
static void viewer_build_pages(void)
{
    size_t start;
    size_t cut;

    g_viewer.page = 0;
    g_viewer.page_count = 0;
    start = 0;
    while (start < g_viewer.display.len &&
           g_viewer.page_count < DSH98_VIEW_MAX_PAGES) {
        cut = gbk_chunk_length(g_viewer.display.data + start,
                               g_viewer.display.len - start, DSH98_VIEW_PAGE);
        if (cut == 0) {
            break;
        }
        g_viewer.page_start[g_viewer.page_count] = start;
        g_viewer.page_count++;
        start += cut;
    }
}

static int viewer_load(const char *path)
{
    sbuf fresh;
    sbuf display;
    int hidden;
    int truncated;

    if (path == NULL || path[0] == '\0') {
        return 0;
    }
    if (!sb_init(&fresh, 4096)) {
        return 0;
    }
    truncated = 0;
    if (!read_file_bytes(path, &fresh, (size_t)DSH98_VIEW_MAX_BYTES, &truncated)) {
        sb_free(&fresh);
        return 0;
    }
    if (!sb_init(&display, fresh.len + 64)) {
        sb_free(&fresh);
        return 0;
    }
    hidden = hide_sensitive_active();
    if (hidden) {
        redact_sensitive_to_sbuf(fresh.data, &display);
    } else {
        sb_append(&display, fresh.data, fresh.len);
    }
    if (g_viewer.loaded) {
        sb_free(&g_viewer.data);
        sb_free(&g_viewer.display);
    }
    g_viewer.data = fresh;
    g_viewer.display = display;
    g_viewer.display_hidden = hidden ? 1 : 0;
    g_viewer.loaded = 1;
    viewer_build_pages();
    viewer_render();
    return 1;
}

/* Rebuild the rendered text when demo mode is toggled while the pager is
 * open.  The raw file bytes in g_viewer.data are never modified. */
static void viewer_apply_hide_mode(void)
{
    sbuf rebuilt;
    int hidden;

    if (!g_viewer.loaded || g_viewer.data.data == NULL) {
        return;
    }
    hidden = hide_sensitive_active();
    if (!sb_init(&rebuilt, g_viewer.data.len + 64)) {
        return;
    }
    if (hidden) {
        redact_sensitive_to_sbuf(g_viewer.data.data, &rebuilt);
    } else {
        sb_append(&rebuilt, g_viewer.data.data, g_viewer.data.len);
    }
    sb_free(&g_viewer.display);
    g_viewer.display = rebuilt;
    g_viewer.display_hidden = hidden ? 1 : 0;
    viewer_build_pages();
    viewer_render();
}

static void viewer_open_dialog(HWND owner)
{
    static const char filter[] =
        "聊天记录 (*.txt)\0*.txt\0所有文件 (*.*)\0*.*\0";
    OPENFILENAMEA dialog;
    char file[MAX_PATH];
    char exe_dir[MAX_PATH];
    char initial[MAX_PATH * 2];

    file[0] = '\0';
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(initial, sizeof(initial), exe_dir, DSH98_INBOX_DIR);
    ZeroMemory(&dialog, sizeof(dialog));
    dialog.lStructSize = sizeof(dialog);
    dialog.hwndOwner = owner;
    dialog.lpstrFilter = filter;
    dialog.lpstrFile = file;
    dialog.nMaxFile = (DWORD)sizeof(file);
    dialog.lpstrInitialDir = initial;
    dialog.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_HIDEREADONLY;
    if (GetOpenFileNameA(&dialog) != FALSE) {
        viewer_load(file);
    }
}

static LRESULT CALLBACK viewer_window_proc(HWND hwnd, UINT message,
                                           WPARAM wparam, LPARAM lparam)
{
    HFONT font;

    switch (message) {
    case WM_CREATE:
        g_viewer.hwnd = hwnd;
        font = (HFONT)GetStockObject(ANSI_VAR_FONT);
        g_viewer.edit = CreateWindowExA(0, "EDIT", "",
                                        WS_CHILD | WS_VISIBLE | WS_BORDER |
                                        WS_VSCROLL | ES_MULTILINE | ES_READONLY |
                                        ES_AUTOVSCROLL,
                                        0, 0, 10, 10, hwnd,
                                        (HMENU)IDC_VIEWER_EDIT, g_instance, NULL);
        g_viewer.status = CreateWindowExA(0, "STATIC", "",
                                          WS_CHILD | WS_VISIBLE | SS_LEFT | SS_NOPREFIX,
                                          0, 0, 10, 10, hwnd,
                                          (HMENU)IDC_VIEWER_STATUS, g_instance, NULL);
        g_viewer.prev = CreateWindowExA(0, "BUTTON", "上一页",
                                        WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                                        0, 0, 10, 10, hwnd,
                                        (HMENU)IDC_VIEWER_PREV, g_instance, NULL);
        g_viewer.next = CreateWindowExA(0, "BUTTON", "下一页",
                                        WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                                        0, 0, 10, 10, hwnd,
                                        (HMENU)IDC_VIEWER_NEXT, g_instance, NULL);
        g_viewer.open = CreateWindowExA(0, "BUTTON", "打开文件",
                                        WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                                        0, 0, 10, 10, hwnd,
                                        (HMENU)IDC_VIEWER_OPEN, g_instance, NULL);
        if (g_viewer.edit != NULL && font != NULL) {
            SendMessageA(g_viewer.edit, WM_SETFONT, (WPARAM)font, (LPARAM)1);
            SendMessageA(g_viewer.edit, EM_SETLIMITTEXT, (WPARAM)edit_limit_bytes(), 0);
        }
        if (g_viewer.status != NULL && font != NULL) {
            SendMessageA(g_viewer.status, WM_SETFONT, (WPARAM)font, (LPARAM)1);
        }
        if (g_viewer.prev != NULL && font != NULL) {
            SendMessageA(g_viewer.prev, WM_SETFONT, (WPARAM)font, (LPARAM)1);
        }
        if (g_viewer.next != NULL && font != NULL) {
            SendMessageA(g_viewer.next, WM_SETFONT, (WPARAM)font, (LPARAM)1);
        }
        if (g_viewer.open != NULL && font != NULL) {
            SendMessageA(g_viewer.open, WM_SETFONT, (WPARAM)font, (LPARAM)1);
        }
        viewer_layout(hwnd);
        return 0;
    case WM_SIZE:
        /* Same guard as the main window: an iconified pager has no client
         * area to lay the EDIT / buttons out in. */
        if (wparam == SIZE_MINIMIZED) {
            return 0;
        }
        viewer_layout(hwnd);
        return 0;
    case WM_COMMAND:
        switch ((int)LOWORD(wparam)) {
        case IDC_VIEWER_PREV:
            if (g_viewer.page > 0) {
                g_viewer.page--;
                viewer_render();
            }
            return 0;
        case IDC_VIEWER_NEXT:
            if (g_viewer.page + 1 < g_viewer.page_count) {
                g_viewer.page++;
                viewer_render();
            }
            return 0;
        case IDC_VIEWER_OPEN:
            viewer_open_dialog(hwnd);
            return 0;
        default:
            break;
        }
        return 0;
    case WM_CLOSE:
        DestroyWindow(hwnd);
        return 0;
    case WM_DESTROY:
        if (g_viewer.loaded) {
            sb_free(&g_viewer.data);
            g_viewer.loaded = 0;
        }
        sb_free(&g_viewer.display);
        g_viewer.display_hidden = 0;
        g_viewer.hwnd = NULL;
        g_viewer.edit = NULL;
        g_viewer.status = NULL;
        g_viewer.prev = NULL;
        g_viewer.next = NULL;
        g_viewer.open = NULL;
        return 0;
    default:
        break;
    }
    return DefWindowProcA(hwnd, message, wparam, lparam);
}

static void viewer_create(HWND owner, const char *path)
{
    WNDCLASSA window_class;
    RECT work;
    int width;
    int height;
    int x;
    int y;

    if (!g_viewer_class) {
        ZeroMemory(&window_class, sizeof(window_class));
        window_class.lpfnWndProc = viewer_window_proc;
        window_class.hInstance = g_instance;
        window_class.hIcon = LoadIconA(g_instance, MAKEINTRESOURCEA(DSH98_ICON_ID));
        if (window_class.hIcon == NULL) {
            window_class.hIcon = LoadIconA(NULL, IDI_APPLICATION);
        }
        window_class.hCursor = LoadCursorA(NULL, IDC_ARROW);
        window_class.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
        window_class.lpszClassName = DSH98_VIEWER_CLASS;
        if (RegisterClassA(&window_class) == 0) {
            return;
        }
        g_viewer_class = 1;
    }
    gui_work_area(&work);
    width = 640;
    height = 520;
    if (work.right - work.left > 0 && width > (int)(work.right - work.left) - 8) {
        width = (int)(work.right - work.left) - 8;
    }
    if (work.bottom - work.top > 0 && height > (int)(work.bottom - work.top) - 8) {
        height = (int)(work.bottom - work.top) - 8;
    }
    if (width < 400) {
        width = 400;
    }
    if (height < 300) {
        height = 300;
    }
    x = (int)work.left + ((int)(work.right - work.left) - width) / 2;
    y = (int)work.top + ((int)(work.bottom - work.top) - height) / 2;
    if (x < (int)work.left) {
        x = (int)work.left;
    }
    if (y < (int)work.top) {
        y = (int)work.top;
    }
    g_viewer.hwnd = CreateWindowExA(0, DSH98_VIEWER_CLASS, "DSH-98 查看全文",
                                    WS_OVERLAPPEDWINDOW, x, y, width, height,
                                    owner, NULL, g_instance, NULL);
    if (g_viewer.hwnd == NULL) {
        return;
    }
    ShowWindow(g_viewer.hwnd, SW_SHOW);
    UpdateWindow(g_viewer.hwnd);
    if (path != NULL && path[0] != '\0') {
        viewer_load(path);
    } else {
        viewer_render();
    }
}

static void open_viewer(HWND owner)
{
    char latest[MAX_PATH * 2];
    char session_path[MAX_PATH * 2];
    char session_id[64];

    if (g_viewer.hwnd != NULL) {
        ShowWindow(g_viewer.hwnd, SW_RESTORE);
        SetForegroundWindow(g_viewer.hwnd);
        return;
    }
    /* A valid session id always wins: show its transcript when it exists,
     * otherwise open an empty pager instead of stale one-shot chat_*.txt
     * text left over from a different (or newly reset) conversation. */
    session_id[0] = '\0';
    EnterCriticalSection(&g_state.lock);
    str_copy(session_id, sizeof(session_id), g_state.session_id);
    LeaveCriticalSection(&g_state.lock);
    if (session_id_valid(session_id)) {
        if (session_file_path(session_path, sizeof(session_path), session_id) &&
            file_exists(session_path)) {
            viewer_create(owner, session_path);
        } else {
            viewer_create(owner, NULL);
        }
        return;
    }
    /* Legacy fallback only when no valid session id is known. */
    latest[0] = '\0';
    chat_inbox_latest(latest, sizeof(latest));
    viewer_create(owner, latest[0] != '\0' ? latest : NULL);
}

/* ------------------------------------------------------------------ */
/* v1.2.0 archive browser (native modal Win32 dialog)                  */
/* ------------------------------------------------------------------ */
#define DSH98_ARCHIVE_CLASS   "DSH98ArchiveWnd"
#define IDC_ARCHIVE_LIST      2101
#define IDC_ARCHIVE_VIEW      2102
#define IDC_ARCHIVE_ACTIVATE  2103
#define IDC_ARCHIVE_CLOSE     2104

typedef struct archive_dialog {
    HWND hwnd;
    HWND list;
    HWND view;
    HWND activate;
    HWND close_button;
    int count;
    char ids[DSH98_ARCHIVE_MAX][64];
    char lines[DSH98_ARCHIVE_MAX][DSH98_ARCHIVE_LINE];
    char selected_id[64];
    int selected_action;
    int closed;
} archive_dialog;

static archive_dialog g_archive;
static int g_archive_class = 0;

/* "2026-12-11T01:02:03Z" -> "12-11 01:02"; anything unexpected is shown
 * unchanged so a protocol change never blanks the list. */
static void archive_display_time(const char *iso, char *out, size_t size)
{
    size_t length;

    if (out == NULL || size == 0) {
        return;
    }
    out[0] = '\0';
    if (iso == NULL) {
        return;
    }
    length = strlen(iso);
    if (length < 16 || iso[4] != '-' || iso[7] != '-' ||
        (iso[10] != 'T' && iso[10] != ' ')) {
        str_copy(out, size, iso);
        return;
    }
    if (size < 12) {
        str_copy(out, size, iso);
        return;
    }
    out[0] = iso[5];
    out[1] = iso[6];
    out[2] = '-';
    out[3] = iso[8];
    out[4] = iso[9];
    out[5] = ' ';
    out[6] = iso[11];
    out[7] = iso[12];
    out[8] = ':';
    out[9] = iso[14];
    out[10] = iso[15];
    out[11] = '\0';
}

static void archive_dialog_layout(HWND hwnd)
{
    RECT client;
    int width;
    int height;
    int margin;
    int row_height;
    int buttons_top;
    int list_height;

    if (g_archive.list == NULL || GetClientRect(hwnd, &client) == FALSE) {
        return;
    }
    width = (int)(client.right - client.left);
    height = (int)(client.bottom - client.top);
    if (width < 200 || height < 160) {
        return;
    }
    margin = 8;
    row_height = 26;
    buttons_top = height - margin - row_height;
    list_height = buttons_top - margin - 6 - margin;
    if (list_height < 40) {
        list_height = 40;
    }
    MoveWindow(g_archive.list, margin, margin, width - margin * 2, list_height, TRUE);
    MoveWindow(g_archive.view, margin, buttons_top, 96, row_height, TRUE);
    MoveWindow(g_archive.activate, margin + 96 + 6, buttons_top, 96, row_height, TRUE);
    MoveWindow(g_archive.close_button, width - margin - 84, buttons_top, 84, row_height, TRUE);
}

/* 1 = 查看归档, 2 = 切换继续.  The selection is copied into the result buffer
 * and the dialog is destroyed; archive_dialog_run() publishes the request
 * after its modal message loop returns. */
static void archive_dialog_choose(int action)
{
    int index;

    if (g_archive.count <= 0) {
        MessageBoxA(g_archive.hwnd, "暂无历史会话。", "DSH-98 历史归档",
                    MB_OK | MB_ICONINFORMATION);
        return;
    }
    index = (int)SendMessageA(g_archive.list, LB_GETCURSEL, 0, 0);
    if (index < 0 || index >= g_archive.count) {
        MessageBoxA(g_archive.hwnd, "请先在列表中选择一个会话。", "DSH-98 历史归档",
                    MB_OK | MB_ICONINFORMATION);
        return;
    }
    if (!session_id_valid(g_archive.ids[index])) {
        return;
    }
    str_copy(g_archive.selected_id, sizeof(g_archive.selected_id), g_archive.ids[index]);
    g_archive.selected_action = action;
    DestroyWindow(g_archive.hwnd);
}

static LRESULT CALLBACK archive_window_proc(HWND hwnd, UINT message,
                                            WPARAM wparam, LPARAM lparam)
{
    HFONT font;
    int index;

    switch (message) {
    case WM_CREATE:
        g_archive.hwnd = hwnd;
        font = (HFONT)GetStockObject(ANSI_VAR_FONT);
        g_archive.list = CreateWindowExA(0, "LISTBOX", "",
                                         WS_CHILD | WS_VISIBLE | WS_BORDER | WS_VSCROLL |
                                         WS_TABSTOP | LBS_NOINTEGRALHEIGHT | LBS_NOTIFY,
                                         0, 0, 10, 10, hwnd,
                                         (HMENU)IDC_ARCHIVE_LIST, g_instance, NULL);
        g_archive.view = CreateWindowExA(0, "BUTTON", "查看归档",
                                         WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                                         0, 0, 10, 10, hwnd,
                                         (HMENU)IDC_ARCHIVE_VIEW, g_instance, NULL);
        g_archive.activate = CreateWindowExA(0, "BUTTON", "切换继续",
                                             WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                                             0, 0, 10, 10, hwnd,
                                             (HMENU)IDC_ARCHIVE_ACTIVATE, g_instance, NULL);
        g_archive.close_button = CreateWindowExA(0, "BUTTON", "关闭",
                                                 WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                                                 0, 0, 10, 10, hwnd,
                                                 (HMENU)IDC_ARCHIVE_CLOSE, g_instance, NULL);
        if (font != NULL) {
            if (g_archive.list != NULL) {
                SendMessageA(g_archive.list, WM_SETFONT, (WPARAM)font, (LPARAM)1);
            }
            if (g_archive.view != NULL) {
                SendMessageA(g_archive.view, WM_SETFONT, (WPARAM)font, (LPARAM)1);
            }
            if (g_archive.activate != NULL) {
                SendMessageA(g_archive.activate, WM_SETFONT, (WPARAM)font, (LPARAM)1);
            }
            if (g_archive.close_button != NULL) {
                SendMessageA(g_archive.close_button, WM_SETFONT, (WPARAM)font, (LPARAM)1);
            }
        }
        if (g_archive.count > 0) {
            for (index = 0; index < g_archive.count; index++) {
                SendMessageA(g_archive.list, LB_ADDSTRING, 0, (LPARAM)g_archive.lines[index]);
            }
            SendMessageA(g_archive.list, LB_SETCURSEL, 0, 0);
        } else {
            SendMessageA(g_archive.list, LB_ADDSTRING, 0,
                         (LPARAM)"（暂无历史会话，发送一条消息即可创建）");
            EnableWindow(g_archive.view, FALSE);
            EnableWindow(g_archive.activate, FALSE);
        }
        archive_dialog_layout(hwnd);
        return 0;
    case WM_SIZE:
        archive_dialog_layout(hwnd);
        return 0;
    case WM_COMMAND:
        switch ((int)LOWORD(wparam)) {
        case IDC_ARCHIVE_LIST:
            if (HIWORD(wparam) == LBN_DBLCLK) {
                archive_dialog_choose(1);
            }
            return 0;
        case IDC_ARCHIVE_VIEW:
            archive_dialog_choose(1);
            return 0;
        case IDC_ARCHIVE_ACTIVATE:
            archive_dialog_choose(2);
            return 0;
        case IDC_ARCHIVE_CLOSE:
            DestroyWindow(hwnd);
            return 0;
        default:
            break;
        }
        return 0;
    case WM_CLOSE:
        DestroyWindow(hwnd);
        return 0;
    case WM_DESTROY:
        g_archive.closed = 1;
        g_archive.hwnd = NULL;
        g_archive.list = NULL;
        g_archive.view = NULL;
        g_archive.activate = NULL;
        g_archive.close_button = NULL;
        PostQuitMessage(0);
        return 0;
    default:
        break;
    }
    return DefWindowProcA(hwnd, message, wparam, lparam);
}

/* Native modal dialog: the owner is disabled, an inner message loop runs
 * until the archive window is destroyed, then the owner is re-enabled.  The
 * list is filled from a snapshot of the shared arrays taken under the lock
 * before creation, so the modal loop never touches shared state. */
static void archive_dialog_run(HWND owner)
{
    WNDCLASSA window_class;
    MSG message;
    RECT work;
    char selected[64];
    int selected_action;
    int work_width;
    int work_height;
    int width;
    int height;
    int x;
    int y;
    int index;

    if (g_archive.hwnd != NULL) {
        SetForegroundWindow(g_archive.hwnd);
        return;
    }
    if (!g_archive_class) {
        ZeroMemory(&window_class, sizeof(window_class));
        window_class.lpfnWndProc = archive_window_proc;
        window_class.hInstance = g_instance;
        window_class.hIcon = LoadIconA(g_instance, MAKEINTRESOURCEA(DSH98_ICON_ID));
        if (window_class.hIcon == NULL) {
            window_class.hIcon = LoadIconA(NULL, IDI_APPLICATION);
        }
        window_class.hCursor = LoadCursorA(NULL, IDC_ARROW);
        window_class.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
        window_class.lpszClassName = DSH98_ARCHIVE_CLASS;
        if (RegisterClassA(&window_class) == 0) {
            return;
        }
        g_archive_class = 1;
    }
    ZeroMemory(&g_archive, sizeof(g_archive));
    EnterCriticalSection(&g_state.lock);
    g_archive.count = g_state.archive_count;
    if (g_archive.count < 0) {
        g_archive.count = 0;
    }
    if (g_archive.count > DSH98_ARCHIVE_MAX) {
        g_archive.count = DSH98_ARCHIVE_MAX;
    }
    for (index = 0; index < g_archive.count; index++) {
        str_copy(g_archive.ids[index], sizeof(g_archive.ids[index]),
                 g_state.archive_ids[index]);
        str_copy(g_archive.lines[index], sizeof(g_archive.lines[index]),
                 g_state.archive_lines[index]);
    }
    LeaveCriticalSection(&g_state.lock);

    gui_work_area(&work);
    work_width = (int)(work.right - work.left);
    work_height = (int)(work.bottom - work.top);
    width = 560;
    height = 380;
    if (work_width > 0 && width > work_width - 8) {
        width = work_width - 8;
    }
    if (work_height > 0 && height > work_height - 8) {
        height = work_height - 8;
    }
    if (width < 360) {
        width = 360;
    }
    if (height < 240) {
        height = 240;
    }
    x = (int)work.left + (work_width - width) / 2;
    y = (int)work.top + (work_height - height) / 2;
    if (x < (int)work.left) {
        x = (int)work.left;
    }
    if (y < (int)work.top) {
        y = (int)work.top;
    }

    g_archive.closed = 0;
    g_archive.selected_action = 0;
    g_archive.selected_id[0] = '\0';
    g_archive.hwnd = CreateWindowExA(0, DSH98_ARCHIVE_CLASS, "DSH-98 历史归档",
                                     WS_OVERLAPPEDWINDOW | WS_CAPTION, x, y, width, height,
                                     owner, NULL, g_instance, NULL);
    if (g_archive.hwnd == NULL) {
        ZeroMemory(&g_archive, sizeof(g_archive));
        return;
    }
    if (owner != NULL) {
        EnableWindow(owner, FALSE);
    }
    ShowWindow(g_archive.hwnd, SW_SHOW);
    UpdateWindow(g_archive.hwnd);
    message.message = 0;
    while (GetMessageA(&message, NULL, 0, 0) > 0) {
        if (!IsDialogMessageA(g_archive.hwnd, &message)) {
            TranslateMessage(&message);
            DispatchMessageA(&message);
        }
    }
    if (owner != NULL) {
        EnableWindow(owner, TRUE);
        SetForegroundWindow(owner);
    }
    if (message.message == WM_QUIT && !g_archive.closed) {
        PostQuitMessage((int)message.wParam);
    }
    selected_action = g_archive.selected_action;
    str_copy(selected, sizeof(selected), g_archive.selected_id);
    ZeroMemory(&g_archive, sizeof(g_archive));
    if (selected_action != 0 && session_id_valid(selected)) {
        EnterCriticalSection(&g_state.lock);
        if (selected_action == 1) {
            str_copy(g_state.archive_open_id, sizeof(g_state.archive_open_id), selected);
            g_state.archive_open_request = 1;
        } else {
            str_copy(g_state.archive_activate_id, sizeof(g_state.archive_activate_id),
                     selected);
            g_state.archive_activate_request = 1;
        }
        LeaveCriticalSection(&g_state.lock);
    }
}

/* ------------------------------------------------------------------ */
/* v1.2.0 session worker helpers (network I/O off the UI thread)       */
/* ------------------------------------------------------------------ */
static int client_new_chat(const client_conn *conn, char *session_id_out,
                           size_t session_id_size, char *title_out, size_t title_size,
                           char *error, size_t error_size)
{
    http_resp response;
    jpool pool;
    jval *root;
    const char *session_value;
    const char *title_value;
    int result;
    int parsed;

    error[0] = '\0';
    if (session_id_out != NULL && session_id_size > 0) {
        session_id_out[0] = '\0';
    }
    if (title_out != NULL && title_size > 0) {
        title_out[0] = '\0';
    }
    root = NULL;
    parsed = 0;
    ZeroMemory(&pool, sizeof(pool));
    http_resp_init(&response);
    result = client_json_call(conn, "/chat/new", "{}", 2, 1, &response,
                              DSH98_HTTP_TIMEOUT_MS, error, error_size);
    if (result == DSH98_RESULT_OK &&
        jparse(response.body.data, response.body.len, &pool, &root)) {
        parsed = 1;
        session_value = jv_member_string(root, "session_id");
        if (!session_id_valid(session_value)) {
            str_copy(error, error_size, "新建对话响应缺少有效会话 ID");
            result = DSH98_RESULT_ERROR;
        } else {
            if (session_id_out != NULL && session_id_size > 0) {
                str_copy(session_id_out, session_id_size, session_value);
            }
            title_value = jv_member_string(root, "title");
            if (title_out != NULL && title_size > 0) {
                str_copy(title_out, title_size,
                         title_value[0] != '\0' ? title_value : "新对话");
            }
        }
    } else if (result == DSH98_RESULT_OK) {
        str_copy(error, error_size, "新建对话响应不是有效 JSON");
        result = DSH98_RESULT_ERROR;
    }
    if (parsed) {
        jpool_free(&pool);
    }
    http_resp_free(&response);
    return result;
}

/* GET /chat/sessions -> shared archive arrays + WM_APP+1 notification. */
static int client_session_list(client_conn *conn)
{
    char error[256];
    char ids[DSH98_ARCHIVE_MAX][64];
    char lines[DSH98_ARCHIVE_MAX][DSH98_ARCHIVE_LINE];
    char line[DSH98_ARCHIVE_LINE];
    char redacted[1024];
    char stamp[24];
    char tag[16];
    const char *session_value;
    const char *title_value;
    const char *updated_value;
    http_resp response;
    jpool pool;
    jval *root;
    jval *sessions;
    jval *item;
    int count;
    int index;
    int result;
    int active;
    int archived;
    long turns;

    count = 0;
    root = NULL;
    error[0] = '\0';
    ZeroMemory(&pool, sizeof(pool));
    http_resp_init(&response);
    result = http_request(conn, "GET", "/chat/sessions", NULL, 0, 1, &response,
                          DSH98_HTTP_TIMEOUT_MS);
    if (result != 0) {
        http_resp_free(&response);
        state_logf("获取历史会话失败：%s", "无法连接主机");
        return 0;
    }
    if (response.status != 200) {
        http_error_text(&response, error, sizeof(error));
        http_resp_free(&response);
        state_logf("获取历史会话失败：%s", error);
        return 0;
    }
    if (!jparse(response.body.data, response.body.len, &pool, &root)) {
        http_resp_free(&response);
        state_logf("获取历史会话失败：%s", "响应不是有效 JSON");
        return 0;
    }
    sessions = jv_member(root, "sessions");
    if (sessions != NULL && sessions->type == JV_ARRAY) {
        item = sessions->child;
        while (item != NULL && count < DSH98_ARCHIVE_MAX) {
            if (item->type == JV_OBJECT) {
                session_value = jv_member_string(item, "session_id");
                if (session_value[0] != '\0' && session_id_valid(session_value)) {
                    title_value = jv_member_string(item, "title");
                    if (title_value[0] == '\0') {
                        title_value = "新对话";
                    }
                    updated_value = jv_member_string(item, "updated_at");
                    archive_display_time(updated_value, stamp, sizeof(stamp));
                    active = jv_bool(jv_member(item, "is_active"));
                    archived = jv_bool(jv_member(item, "archived"));
                    turns = jv_member_int(item, "turn_count");
                    if (active) {
                        str_copy(tag, sizeof(tag), "[活跃]");
                    } else if (archived) {
                        str_copy(tag, sizeof(tag), "[已归档]");
                    } else {
                        str_copy(tag, sizeof(tag), "[会话]");
                    }
                    str_format(line, sizeof(line), "%s %s · %ld 轮 · %s",
                               tag, title_value, turns, stamp);
                    redact_sensitive_text(line, redacted, sizeof(redacted));
                    str_copy(ids[count], sizeof(ids[count]), session_value);
                    str_copy(lines[count], sizeof(lines[count]), redacted);
                    count++;
                }
            }
            item = item->next;
        }
    }
    jpool_free(&pool);
    http_resp_free(&response);
    EnterCriticalSection(&g_state.lock);
    g_state.archive_count = count;
    ZeroMemory(g_state.archive_ids, sizeof(g_state.archive_ids));
    ZeroMemory(g_state.archive_lines, sizeof(g_state.archive_lines));
    for (index = 0; index < count; index++) {
        str_copy(g_state.archive_ids[index], sizeof(g_state.archive_ids[index]),
                 ids[index]);
        str_copy(g_state.archive_lines[index], sizeof(g_state.archive_lines[index]),
                 lines[index]);
    }
    LeaveCriticalSection(&g_state.lock);
    if (g_view.hwnd != NULL) {
        PostMessageA(g_view.hwnd, DSH98_WM_ARCHIVE_LIST, 0, 0);
    }
    return 1;
}

/* GET /chat/sessions/<id>: save the GBK+CRLF transcript body verbatim to
 * inbox\archive_<id>.txt through .part + MoveFileA, then ask the UI thread
 * to open it in the paged viewer. */
static int client_session_transcript(client_conn *conn, const char *session_id)
{
    char request_path[96];
    char exe_dir[MAX_PATH];
    char inbox[MAX_PATH * 2];
    char name[96];
    char target[MAX_PATH * 2];
    char part[MAX_PATH * 2];
    char error[256];
    http_resp response;
    int result;

    if (!session_id_valid(session_id)) {
        state_logf("查看归档失败：%s", "会话 ID 非法");
        return 0;
    }
    str_format(request_path, sizeof(request_path), "/chat/sessions/%s", session_id);
    http_resp_init(&response);
    result = http_request(conn, "GET", request_path, NULL, 0, 1, &response,
                          DSH98_ARCHIVE_TIMEOUT_MS);
    if (result != 0) {
        http_resp_free(&response);
        state_logf("查看归档失败：%s", "无法连接主机");
        return 0;
    }
    if (response.status != 200) {
        http_error_text(&response, error, sizeof(error));
        http_resp_free(&response);
        state_logf("查看归档失败：%s", error);
        return 0;
    }
    path_exe_dir(exe_dir, sizeof(exe_dir));
    path_join(inbox, sizeof(inbox), exe_dir, DSH98_INBOX_DIR);
    if (!dir_ensure(inbox)) {
        http_resp_free(&response);
        state_logf("查看归档失败：%s", "无法创建 inbox 目录");
        return 0;
    }
    str_format(name, sizeof(name), "archive_%s.txt", session_id);
    if (!path_join_checked(target, sizeof(target), inbox, name) ||
        strlen(target) + 8 > sizeof(part)) {
        http_resp_free(&response);
        state_logf("查看归档失败：%s", "归档文件路径过长");
        return 0;
    }
    str_format(part, sizeof(part), "%s.part", target);
    if (!write_bytes_chunked(part, response.body.data, response.body.len)) {
        http_resp_free(&response);
        state_logf("查看归档失败：%s", "写入归档文件失败");
        return 0;
    }
    DeleteFileA(target);
    if (MoveFileA(part, target) == FALSE) {
        DeleteFileA(part);
        http_resp_free(&response);
        state_logf("查看归档失败：%s", "归档文件落盘失败");
        return 0;
    }
    EnterCriticalSection(&g_state.lock);
    str_copy(g_state.archive_open_path, sizeof(g_state.archive_open_path), target);
    LeaveCriticalSection(&g_state.lock);
    http_resp_free(&response);
    state_logf("会话归档已保存：inbox\\%s", name);
    if (g_view.hwnd != NULL) {
        PostMessageA(g_view.hwnd, DSH98_WM_ARCHIVE_OPEN, 0, 0);
    }
    return 1;
}

/* POST /chat/sessions/<id>/activate: switch the desktop-side active session,
 * keep the local transcript file untouched (later turns append to it). */
static int client_session_activate(client_conn *conn, const char *session_id)
{
    char request_path[96];
    char title[72];
    char error[256];
    http_resp response;
    jpool pool;
    jval *root;
    const char *title_value;
    int result;
    int parsed;

    if (!session_id_valid(session_id)) {
        state_logf("切换会话失败：%s", "会话 ID 非法");
        return 0;
    }
    title[0] = '\0';
    parsed = 0;
    root = NULL;
    error[0] = '\0';
    ZeroMemory(&pool, sizeof(pool));
    str_format(request_path, sizeof(request_path), "/chat/sessions/%s/activate", session_id);
    http_resp_init(&response);
    result = client_json_call(conn, request_path, "{}", 2, 1, &response,
                              DSH98_HTTP_TIMEOUT_MS, error, sizeof(error));
    if (result != DSH98_RESULT_OK) {
        http_resp_free(&response);
        state_logf("切换会话失败：%s", error);
        return 0;
    }
    if (jparse(response.body.data, response.body.len, &pool, &root)) {
        parsed = 1;
        title_value = jv_member_string(root, "title");
        str_copy(title, sizeof(title), title_value);
    }
    http_resp_free(&response);
    if (parsed) {
        jpool_free(&pool);
    }
    EnterCriticalSection(&g_state.lock);
    str_copy(g_state.session_id, sizeof(g_state.session_id), session_id);
    if (title[0] != '\0') {
        str_copy(g_state.session_title, sizeof(g_state.session_title), title);
    }
    LeaveCriticalSection(&g_state.lock);
    state_clear_log();
    config_save();
    state_logf("--- 已切换对话 (%s) ---", session_id);
    return 1;
}

/* ------------------------------------------------------------------ */
/* Worker thread: all network I/O happens off the UI thread            */
/* ------------------------------------------------------------------ */
static DWORD WINAPI client_worker(LPVOID parameter)
{
    client_conn conn;
    char pair_code[8];
    char *chat_text;
    char error[256];
    char status[200];
    int discover_request;
    int pair_request;
    int chat_request;
    int newchat_request;
    int archive_list_request;
    int archive_open_request;
    int archive_activate_request;
    int toolbox_request;
    int toolbox_choice;
    int connected;
    int result;
    int udp_port;
    char found_host[64];
    int found_port;
    char new_token[65];
    char new_device[64];
    char archive_view_id[64];
    char archive_activate_id[64];
    char chat_session_id[64];
    char chat_title[72];
    char session_path[MAX_PATH * 2];
    sbuf reply;

    (void)parameter;
    /* 32 KB of chat input on a 64 KB XP worker stack left almost no room for
     * the download call chain; keep this buffer on the heap as well. */
    chat_text = (char *)malloc(DSH98_CHAT_MAX);
    if (chat_text == NULL) {
        state_logf("无法分配网络线程缓冲区，网络线程退出");
        return 0;
    }
    conn_reset(&conn);
    conn_sync_from_state(&conn);
    conn.registered = 0;
    for (;;) {
        if (WaitForSingleObject(g_state.stop_event, DSH98_TIMER_MS) == WAIT_OBJECT_0) {
            break;
        }
        discover_request = 0;
        pair_request = 0;
        chat_request = 0;
        newchat_request = 0;
        archive_list_request = 0;
        archive_open_request = 0;
        archive_activate_request = 0;
        toolbox_request = 0;
        toolbox_choice = 0;
        pair_code[0] = '\0';
        chat_text[0] = '\0';
        archive_view_id[0] = '\0';
        archive_activate_id[0] = '\0';
        chat_session_id[0] = '\0';
        chat_title[0] = '\0';
        udp_port = DSH98_DEFAULT_UDP_PORT;
        EnterCriticalSection(&g_state.lock);
        if (g_state.discover_request) {
            g_state.discover_request = 0;
            discover_request = 1;
        }
        if (g_state.pair_request) {
            g_state.pair_request = 0;
            pair_request = 1;
            str_copy(pair_code, sizeof(pair_code), g_state.pairing_code);
        }
        if (g_state.chat_request) {
            g_state.chat_request = 0;
            chat_request = 1;
            str_copy(chat_text, DSH98_CHAT_MAX, g_state.chat_text);
        }
        if (g_state.newchat_request) {
            g_state.newchat_request = 0;
            newchat_request = 1;
        }
        if (g_state.archive_list_request) {
            g_state.archive_list_request = 0;
            archive_list_request = 1;
        }
        if (g_state.archive_open_request) {
            g_state.archive_open_request = 0;
            archive_open_request = 1;
            str_copy(archive_view_id, sizeof(archive_view_id), g_state.archive_open_id);
        }
        if (g_state.archive_activate_request) {
            g_state.archive_activate_request = 0;
            archive_activate_request = 1;
            str_copy(archive_activate_id, sizeof(archive_activate_id), g_state.archive_activate_id);
        }
        if (g_state.toolbox_request) {
            g_state.toolbox_request = 0;
            toolbox_request = 1;
            toolbox_choice = g_state.toolbox_choice;
        }
        if (g_state.connect_request) {
            g_state.connect_request = 0;
            conn.registered = 0;
        }
        if (g_state.disconnect_request) {
            g_state.disconnect_request = 0;
            conn.registered = 0;
        }
        udp_port = g_state.udp_port;
        connected = g_state.connected && g_state.paired;
        LeaveCriticalSection(&g_state.lock);

        if (discover_request) {
            state_set_status("正在自动发现主机...");
            found_host[0] = '\0';
            found_port = 0;
            if (discovery_probe(udp_port, found_host, sizeof(found_host), &found_port)) {
                EnterCriticalSection(&g_state.lock);
                str_copy(g_state.host, sizeof(g_state.host), found_host);
                g_state.port = found_port;
                g_state.endpoint_seq++;
                LeaveCriticalSection(&g_state.lock);
                config_save();
                str_format(status, sizeof(status), "已发现主机 %s:%d",
                           found_host, found_port);
                status[sizeof(status) - 1] = '\0';
                state_set_status(status);
                state_logf("发现主机 %s:%d", found_host, found_port);
            } else {
                state_set_status("自动发现失败，请填写台式机地址");
                state_logf("自动发现超时：未收到 DSH98_HOST 应答（UDP %d）", udp_port);
            }
            conn_sync_from_state(&conn);
            conn.registered = 0;
        }

        if (pair_request) {
            conn_sync_from_state(&conn);
            conn.registered = 0;
            state_set_status("正在配对...");
            state_set_ui(DSH98_UI_CONNECTING);
            error[0] = '\0';
            new_token[0] = '\0';
            new_device[0] = '\0';
            result = client_pair(&conn, pair_code, new_device, sizeof(new_device),
                                 new_token, sizeof(new_token), error, sizeof(error));
            if (result == DSH98_RESULT_OK) {
                EnterCriticalSection(&g_state.lock);
                str_copy(g_state.token, sizeof(g_state.token), new_token);
                str_copy(g_state.device_id, sizeof(g_state.device_id), new_device);
                g_state.paired = 1;
                g_state.connected = 1;
                LeaveCriticalSection(&g_state.lock);
                config_save();
                conn_sync_from_state(&conn);
                conn.registered = 0;
                conn.last_heartbeat = 0;
                state_logf("配对成功，设备 ID %s", new_device);
                state_set_ui(DSH98_UI_CONNECTED);
            } else {
                state_logf("配对失败：%s", error);
                state_set_status("配对失败，请检查配对码与主机地址");
                state_set_ui(DSH98_UI_NEEDS_PAIR);
            }
        }

        if (newchat_request) {
            conn_sync_from_state(&conn);
            if (!connected || conn.token[0] == '\0') {
                state_logf("尚未连接主机，无法新建对话");
            } else {
                error[0] = '\0';
                chat_session_id[0] = '\0';
                chat_title[0] = '\0';
                result = client_new_chat(&conn, chat_session_id, sizeof(chat_session_id),
                                         chat_title, sizeof(chat_title), error, sizeof(error));
                if (result == DSH98_RESULT_OK) {
                    EnterCriticalSection(&g_state.lock);
                    str_copy(g_state.session_id, sizeof(g_state.session_id), chat_session_id);
                    str_copy(g_state.session_title, sizeof(g_state.session_title), chat_title);
                    LeaveCriticalSection(&g_state.lock);
                    if (session_file_path(session_path, sizeof(session_path), chat_session_id)) {
                        DeleteFileA(session_path);
                    }
                    state_clear_log();
                    config_save();
                    state_logf("--- 已开启新对话 (%s) ---", chat_session_id);
                } else {
                    state_logf("新建对话失败：%s", error);
                }
            }
        }

        if (archive_list_request) {
            conn_sync_from_state(&conn);
            if (!connected || conn.token[0] == '\0') {
                state_logf("尚未连接主机，无法获取历史会话");
            } else {
                client_session_list(&conn);
            }
        }

        if (archive_open_request) {
            conn_sync_from_state(&conn);
            if (conn.token[0] == '\0') {
                state_logf("尚未连接主机，无法查看归档");
            } else {
                client_session_transcript(&conn, archive_view_id);
            }
        }

        if (archive_activate_request) {
            conn_sync_from_state(&conn);
            if (!connected || conn.token[0] == '\0') {
                state_logf("尚未连接主机，无法切换会话");
            } else {
                client_session_activate(&conn, archive_activate_id);
            }
        }

        if (chat_request) {
            conn_sync_from_state(&conn);
            if (!connected) {
                state_logf("尚未连接主机，无法发送对话");
            } else if (sb_init(&reply, 512)) {
                error[0] = '\0';
                chat_session_id[0] = '\0';
                chat_title[0] = '\0';
                client_log_user_text(chat_text);
                result = client_chat(&conn, chat_text, &reply,
                                     chat_session_id, sizeof(chat_session_id),
                                     chat_title, sizeof(chat_title), error, sizeof(error));
                if (result == DSH98_RESULT_OK) {
                    client_log_chat_reply("DSH：", reply.data);
                    error[0] = '\0';
                    if (!client_record_turn(chat_session_id, chat_title, chat_text,
                                            reply.data, error, sizeof(error)) &&
                        error[0] != '\0') {
                        state_logf("保存会话记录失败：%s", error);
                    }
                } else if (result == DSH98_RESULT_AUTH) {
                    state_logf("对话被拒绝：%s", error);
                    state_clear_token();
                    conn.registered = 0;
                } else {
                    state_logf("对话失败：%s", error);
                }
                sb_free(&reply);
            }
        }

        if (toolbox_request) {
            conn_sync_from_state(&conn);
            toolbox_dispatch(&conn, toolbox_choice, connected);
        }

        if (connected) {
            conn_sync_from_state(&conn);
            client_serve_tick(&conn);
        } else {
            conn.registered = 0;
        }
    }
    free(chat_text);
    return 0;
}

static LRESULT CALLBACK client_window_proc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam)
{
    char code[16];
    static char text[DSH98_CHAT_MAX];
    int min_width;
    int min_height;

    switch (message) {
    case WM_CREATE:
        g_view.hwnd = hwnd;
        g_main_hwnd = hwnd;
        gui_create_controls(hwnd);
        gui_layout(hwnd);
        SetTimer(hwnd, DSH98_TIMER_ID, DSH98_TIMER_MS, NULL);
        return 0;
    case WM_SIZE:
        /* A minimised window reports a 0x0 client rect.  Never feed those
         * numbers into the layout maths: with the window iconified the
         * control positions would all be computed from zero width/height. */
        if (wparam == SIZE_MINIMIZED) {
            return 0;
        }
        gui_layout(hwnd);
        return 0;
    case WM_GETMINMAXINFO:
        gui_min_track_size(&min_width, &min_height);
        ((MINMAXINFO *)lparam)->ptMinTrackSize.x = min_width;
        ((MINMAXINFO *)lparam)->ptMinTrackSize.y = min_height;
        return 0;
    case WM_TIMER:
        if (wparam == DSH98_TIMER_ID) {
            gui_refresh();
        }
        return 0;
    case DSH98_WM_ARCHIVE_LIST:
        archive_dialog_run(hwnd);
        return 0;
    case DSH98_WM_ARCHIVE_OPEN:
        {
            char path[MAX_PATH * 2];

            EnterCriticalSection(&g_state.lock);
            str_copy(path, sizeof(path), g_state.archive_open_path);
            LeaveCriticalSection(&g_state.lock);
            if (path[0] != '\0') {
                /* One pager window only: reload in place when it already
                 * exists instead of creating a duplicate reader. */
                if (g_viewer.hwnd != NULL) {
                    viewer_load(path);
                    ShowWindow(g_viewer.hwnd, SW_RESTORE);
                    SetForegroundWindow(g_viewer.hwnd);
                } else {
                    viewer_create(hwnd, path);
                }
            }
        }
        return 0;
    case DSH98_WM_UI_ACTION:
        if (wparam == DSH98_UI_ACTION_MINIMIZE) {
            ShowWindow(hwnd, SW_MINIMIZE);
        } else if (wparam == DSH98_UI_ACTION_RESTORE) {
            ShowWindow(hwnd, SW_RESTORE);
            SetForegroundWindow(hwnd);
        }
        if (g_ui_action_event != NULL) {
            SetEvent(g_ui_action_event);
        }
        return 0;
    case WM_COMMAND:
        if ((HWND)lparam == g_view.tasks &&
            HIWORD(wparam) == LBN_DBLCLK) {
            show_task_detail(hwnd);
            return 0;
        }
        switch ((int)LOWORD(wparam)) {
        case IDC_DISCOVER:
            EnterCriticalSection(&g_state.lock);
            g_state.discover_request = 1;
            LeaveCriticalSection(&g_state.lock);
            return 0;
        case IDC_CONNECT:
            gui_apply_host_port();
            EnterCriticalSection(&g_state.lock);
            g_state.connected = 1;
            g_state.registered = 0;
            g_state.connect_request = 1;
            LeaveCriticalSection(&g_state.lock);
            state_set_status("正在连接主机...");
            return 0;
        case IDC_DISCONNECT:
            EnterCriticalSection(&g_state.lock);
            g_state.connected = 0;
            g_state.registered = 0;
            g_state.disconnect_request = 1;
            LeaveCriticalSection(&g_state.lock);
            state_set_status("已断开（后台 daemon 与 MCP 服务不受影响）");
            state_logf("已断开主机连接");
            return 0;
        case IDC_PAIR:
            gui_apply_host_port();
            GetWindowTextA(g_view.code, code, (int)sizeof(code));
            code[sizeof(code) - 1] = '\0';
            str_trim(code);
            if (!is_six_digits(code)) {
                MessageBoxA(hwnd, "请输入 6 位数字配对码。", "DSH-98 Bridge",
                            MB_OK | MB_ICONWARNING);
                return 0;
            }
            EnterCriticalSection(&g_state.lock);
            str_copy(g_state.pairing_code, sizeof(g_state.pairing_code), code);
            g_state.pair_request = 1;
            LeaveCriticalSection(&g_state.lock);
            state_set_status("正在配对...");
            return 0;
        case IDC_SEND:
            {
                int armed;
                int handled;

                handled = 0;
                GetWindowTextA(g_view.chat, text, (int)sizeof(text));
                text[sizeof(text) - 1] = '\0';
                str_trim(text);
                if (text[0] == '\0') {
                    return 0;
                }
                EnterCriticalSection(&g_state.lock);
                armed = g_state.toolbox_armed;
                LeaveCriticalSection(&g_state.lock);
                if (armed) {
                    if (text[0] >= '1' && text[0] <= '8' && text[1] == '\0') {
                        EnterCriticalSection(&g_state.lock);
                        g_state.toolbox_armed = 0;
                        g_state.toolbox_choice = (int)(text[0] - '0');
                        g_state.toolbox_request = 1;
                        LeaveCriticalSection(&g_state.lock);
                        SetWindowTextA(g_view.chat, "");
                        state_set_status("本地工具箱正在后台执行...");
                        handled = 1;
                    } else if (strcmp(text, "0") == 0) {
                        EnterCriticalSection(&g_state.lock);
                        g_state.toolbox_armed = 0;
                        LeaveCriticalSection(&g_state.lock);
                        SetWindowTextA(g_view.chat, "");
                        state_set_status("已取消工具箱模式");
                        state_logf("已取消工具箱模式");
                        handled = 1;
                    } else {
                        EnterCriticalSection(&g_state.lock);
                        g_state.toolbox_armed = 0;
                        LeaveCriticalSection(&g_state.lock);
                        state_logf("已退出工具箱模式，按普通对话发送");
                    }
                }
                if (handled) {
                    return 0;
                }
                EnterCriticalSection(&g_state.lock);
                str_copy(g_state.chat_text, sizeof(g_state.chat_text), text);
                g_state.chat_request = 1;
                LeaveCriticalSection(&g_state.lock);
                SetWindowTextA(g_view.chat, "");
            }
            return 0;
        case IDC_TOOLBOX:
            EnterCriticalSection(&g_state.lock);
            g_state.toolbox_armed = 1;
            LeaveCriticalSection(&g_state.lock);
            state_set_status("工具箱模式：请输入编号 1-8，0 取消");
            toolbox_log_menu();
            return 0;
        case IDC_VIEW:
            open_viewer(hwnd);
            return 0;
        case IDC_NEWCHAT:
            EnterCriticalSection(&g_state.lock);
            g_state.newchat_request = 1;
            LeaveCriticalSection(&g_state.lock);
            return 0;
        case IDC_ARCHIVE:
            EnterCriticalSection(&g_state.lock);
            g_state.archive_list_request = 1;
            LeaveCriticalSection(&g_state.lock);
            return 0;
        case IDC_HIDE:
            {
                unsigned long log_seq;
                unsigned long task_seq;
                int checked;

                checked = (int)SendMessageA(g_view.hide, BM_GETCHECK, 0, 0);
                EnterCriticalSection(&g_state.lock);
                g_state.hide_sensitive = (checked == BST_CHECKED) ? 1 : 0;
                log_seq = g_state.log_seq;
                task_seq = g_state.task_seq;
                LeaveCriticalSection(&g_state.lock);
                config_save();
                gui_apply_hide_mode();
                /* Force a full re-render from 0: the EDIT, the in-memory
                 * rebuild buffer and the task list all restart empty. */
                SendMessageA(g_view.log, WM_SETREDRAW, (WPARAM)FALSE, 0);
                g_log_buffer[0] = '\0';
                SetWindowTextA(g_view.log, "");
                g_view.seen_log = 0;
                gui_log_rebuild(log_seq);
                g_view.seen_log = log_seq;
                SendMessageA(g_view.log, WM_SETREDRAW, (WPARAM)TRUE, 0);
                InvalidateRect(g_view.log, NULL, TRUE);
                SendMessageA(g_view.tasks, LB_RESETCONTENT, 0, 0);
                /* Rebuild only the newest rows that the ring still holds; the
                 * previous code started from sequence 0 and duplicated stale
                 * wrapped slots after more than DSH98_TASK_MAX tasks. */
                g_view.seen_task = task_seq > (unsigned long)task_history_limit()
                    ? task_seq - (unsigned long)task_history_limit() : 0;
                if (g_viewer.hwnd != NULL) {
                    viewer_apply_hide_mode();
                }
                gui_refresh();
            }
            return 0;
        default:
            break;
        }
        return 0;
    case WM_CLOSE:
        DestroyWindow(hwnd);
        return 0;
    case WM_DESTROY:
        KillTimer(hwnd, DSH98_TIMER_ID);
        if (g_main_hwnd == hwnd) {
            g_main_hwnd = NULL;
        }
        PostQuitMessage(0);
        return 0;
    default:
        break;
    }
    return DefWindowProcA(hwnd, message, wparam, lparam);
}

static int gui_run(HINSTANCE instance, int show_command)
{
    WNDCLASSA window_class;
    HWND hwnd;
    MSG message;
    DWORD thread_id;
    char os_name[72];
    char version[32];
    char family[16];
    char computer[64];
    DWORD computer_size;
    int window_x;
    int window_y;
    int window_width;
    int window_height;

    g_instance = instance;
    state_init();
    config_load();
    os_detect(os_name, sizeof(os_name), version, sizeof(version), family, sizeof(family));
    computer_size = (DWORD)sizeof(computer);
    computer[0] = '\0';
    GetComputerNameA(computer, &computer_size);
    EnterCriticalSection(&g_state.lock);
    if (g_state.os_name[0] == '\0') {
        str_copy(g_state.os_name, sizeof(g_state.os_name), os_name);
    }
    if (g_state.device_name[0] == '\0') {
        str_copy(g_state.device_name, sizeof(g_state.device_name),
                 computer[0] != '\0' ? computer : "WIN98-CLIENT");
    }
    LeaveCriticalSection(&g_state.lock);

    ZeroMemory(&window_class, sizeof(window_class));
    window_class.lpfnWndProc = client_window_proc;
    window_class.hInstance = instance;
    window_class.hIcon = LoadIconA(instance, MAKEINTRESOURCEA(DSH98_ICON_ID));
    if (window_class.hIcon == NULL) {
        window_class.hIcon = LoadIconA(NULL, IDI_APPLICATION);
    }
    window_class.hCursor = LoadCursorA(NULL, IDC_ARROW);
    window_class.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
    window_class.lpszClassName = DSH98_WINDOW_CLASS;
    if (RegisterClassA(&window_class) == 0) {
        MessageBoxA(NULL, "窗口类注册失败。", "DSH-98 Bridge", MB_OK | MB_ICONERROR);
        state_close();
        return 1;
    }
    gui_initial_bounds(&window_x, &window_y, &window_width, &window_height);
    hwnd = CreateWindowExA(0, DSH98_WINDOW_CLASS, "DSH-98 Bridge 客户端 (Win98/XP)",
                           WS_OVERLAPPEDWINDOW, window_x, window_y,
                           window_width, window_height,
                           NULL, NULL, instance, NULL);
    if (hwnd == NULL) {
        MessageBoxA(NULL, "主窗口创建失败。", "DSH-98 Bridge", MB_OK | MB_ICONERROR);
        state_close();
        return 1;
    }
    ShowWindow(hwnd, show_command);
    UpdateWindow(hwnd);

    thread_id = 0;
    g_worker = CreateThread(NULL, 0, client_worker, NULL, 0, &thread_id);
    if (g_worker == NULL) {
        MessageBoxA(hwnd, "无法创建网络线程（CreateThread 失败），客户端只能离线运行。",
                    "DSH-98 Bridge", MB_OK | MB_ICONERROR);
    } else {
        state_logf("客户端已启动，Winsock 1.1，线程 ID %lu", (unsigned long)thread_id);
    }
    state_logf("运行模式：%s（os_tier=%s，日志 EDIT 上限 %lu 字节，回复预览 %d 字节）",
               runtime_mode_text(), g_os_tier, edit_limit_bytes(), reply_spill_limit());
    if (g_state.paired && g_state.host[0] != '\0') {
        state_logf("尝试连接已配对主机 %s:%d", g_state.host, g_state.port);
    } else {
        state_logf("尚未配对：输入配对码后点击“配对并连接”");
    }
    gui_refresh();

    while (GetMessageA(&message, NULL, 0, 0) > 0) {
        TranslateMessage(&message);
        DispatchMessageA(&message);
    }

    if (g_state.stop_event != NULL) {
        SetEvent(g_state.stop_event);
    }
    if (g_worker != NULL) {
        if (WaitForSingleObject(g_worker, 20000) == WAIT_OBJECT_0) {
            CloseHandle(g_worker);
            g_worker = NULL;
            state_close();
        } else {
            CloseHandle(g_worker);
            g_worker = NULL;
        }
    } else {
        state_close();
    }
    return 0;
}

#endif /* DSH98_HEADLESS_TEST */

/* ------------------------------------------------------------------ */
/* Entry points                                                       */
/*                                                                    */
/* The production build is a Win32 GUI binary (nt_win) so no console   */
/* code page handling is required or allowed on Windows 98.  The same  */
/* source file also compiles a console harness (build.bat clienttest)  */
/* used by tests/test_phase3.py for automated protocol verification.   */
/* ------------------------------------------------------------------ */
#ifdef DSH98_HEADLESS_TEST

static void print_result(const char *name, int ok, const char *detail)
{
    if (detail != NULL && detail[0] != '\0') {
        printf("TEST%s ok=%d %s\n", name, ok, detail);
    } else {
        printf("TEST%s ok=%d\n", name, ok);
    }
    fflush(stdout);
}

/* Known-answer mode for the SHA-256 / CRC32 implementations.  The Python
 * acceptance test recomputes every digest with hashlib/zlib. */
static int run_hash_selftest(void)
{
    unsigned char binary[256];
    char sha[65];
    char crc[9];
    unsigned int index;

    for (index = 0; index < 256; index++) {
        binary[index] = (unsigned char)index;
    }
    sha256_hex((const unsigned char *)"", 0, sha);
    sprintf(crc, "%08lx", (unsigned long)crc32_bytes((const unsigned char *)"", 0));
    printf("TESTHASH case=empty sha=%s crc=%s\n", sha, crc);
    sha256_hex((const unsigned char *)"abc", 3, sha);
    sprintf(crc, "%08lx", (unsigned long)crc32_bytes((const unsigned char *)"abc", 3));
    printf("TESTHASH case=abc sha=%s crc=%s\n", sha, crc);
    sha256_hex((const unsigned char *)"123456789", 9, sha);
    sprintf(crc, "%08lx", (unsigned long)crc32_bytes((const unsigned char *)"123456789", 9));
    printf("TESTHASH case=digits sha=%s crc=%s\n", sha, crc);
    sha256_hex(binary, sizeof(binary), sha);
    sprintf(crc, "%08lx", (unsigned long)crc32_bytes(binary, sizeof(binary)));
    printf("TESTHASH case=binary sha=%s crc=%s\n", sha, crc);
    fflush(stdout);
    return 0;
}

/* Multi-threaded run-time verification used by tests/test_phase3.py.
 *
 * The production client runs malloc()/free() from the UI thread and the
 * network worker thread at the same time.  Watcom only protects the near heap
 * once __InitMultipleThread_ has installed the __AccessNHeap / __ReleaseNHeap
 * hooks (see the comment above g_state); before that both point at the same
 * bare-RET stub.  This mode reports the hook state plus the result of a real
 * concurrent allocator stress test, so removing the imthread reference fails
 * the acceptance suite instead of crashing a customer's Windows XP box. */
#define DSH98_MT_THREADS   4
#define DSH98_MT_ROUNDS    6000

extern void (*_AccessNHeap)(void);
extern void (*_ReleaseNHeap)(void);

typedef struct mt_worker {
    unsigned long errors;
} mt_worker;

static DWORD WINAPI mt_worker_run(LPVOID parameter)
{
    mt_worker *worker;
    char *block;
    size_t size;
    int index;

    worker = (mt_worker *)parameter;
    for (index = 0; index < DSH98_MT_ROUNDS; index++) {
        size = (size_t)(((index * 37) % 3900) + 24);
        block = (char *)malloc(size);
        if (block == NULL) {
            worker->errors++;
            continue;
        }
        memset(block, (int)(index & 0x7F), size - 1);
        free(block);
    }
    return 0;
}

static int run_mt_selftest(void)
{
    HANDLE threads[DSH98_MT_THREADS];
    mt_worker workers[DSH98_MT_THREADS];
    DWORD thread_id;
    int created;
    int index;
    int locked;
    int heap_status;
    unsigned long errors;

    locked = (_AccessNHeap != _ReleaseNHeap) ? 1 : 0;
    errors = 0;
    created = 0;
    for (index = 0; index < DSH98_MT_THREADS; index++) {
        threads[index] = NULL;
        workers[index].errors = 0;
        thread_id = 0;
        threads[index] = CreateThread(NULL, 0, mt_worker_run, &workers[index], 0,
                                      &thread_id);
        if (threads[index] == NULL) {
            break;
        }
        created++;
    }
    for (index = 0; index < created; index++) {
        WaitForSingleObject(threads[index], 60000);
        CloseHandle(threads[index]);
        errors += workers[index].errors;
    }
    heap_status = _heapchk();
    printf("TESTMT hooks=%d heap=%d threads=%d rounds=%d errors=%lu\n",
           locked, (int)heap_status, created, DSH98_MT_ROUNDS, errors);
    fflush(stdout);
    if (!locked || heap_status != _HEAPOK || created != DSH98_MT_THREADS || errors != 0) {
        return 1;
    }
    return 0;
}

static int run_mb_selftest(void)
{
    static const unsigned long values[5] = {
        535719936UL, 524288UL, 524287UL, 1048576UL, 26214400UL
    };
    static const long expected[5] = { 511L, 1L, 0L, 1L, 25L };
    int index;
    int failures;

    failures = 0;
    for (index = 0; index < 5; index++) {
        long actual;

        actual = bytes_to_mb(values[index]);
        printf("TESTMB bytes=%lu mb=%ld expected=%ld ok=%d\n",
               values[index], actual, expected[index],
               actual == expected[index] ? 1 : 0);
        if (actual != expected[index]) {
            failures++;
        }
    }
    fflush(stdout);
    return failures == 0 ? 0 : 1;
}

/* Gate 2 regression: the tool-box [3] scan used both GetTempPathA's short
 * path and USERPROFILE's long path.  Verify the canonicaliser resolves the
 * long spelling when GetLongPathNameA exists, strips trailing separators
 * and keeps case-insensitive equality, so the same physical directory can
 * only be added to the scan list once. */
static int run_path_selftest(void)
{
    char temp[MAX_PATH];
    char directory[MAX_PATH * 2];
    char canonical[MAX_PATH * 2];
    char padded[MAX_PATH * 2];
    char padded_canonical[MAX_PATH * 2];
    char lower[MAX_PATH * 2];
    char lower_canonical[MAX_PATH * 2];
    char short_path[MAX_PATH * 2];
    char short_canonical[MAX_PATH * 2];
    DWORD short_length;
    DWORD temp_length;
    int failures;
    int api_available;
    int short_long_tested;

    failures = 0;
    api_available = 0;
    short_long_tested = 0;
    temp[0] = '\0';
    temp_length = GetTempPathA((DWORD)sizeof(temp), temp);
    if (temp_length == 0 || temp_length >= (DWORD)sizeof(temp)) {
        str_copy(temp, sizeof(temp), "C:\\");
    }
    str_format(directory, sizeof(directory), "%sdsh98-path-selftest-%lu",
               temp, (unsigned long)GetTickCount());
    RemoveDirectoryA(directory);
    if (!CreateDirectoryA(directory, NULL)) {
        printf("TESTPATH api=0 normalize=0 case=0 trailing=0 short_long=0 ok=0\n");
        fflush(stdout);
        return 1;
    }
    api_available = (GetModuleHandleA("kernel32.dll") != NULL &&
                     GetProcAddress(GetModuleHandleA("kernel32.dll"),
                                    "GetLongPathNameA") != NULL) ? 1 : 0;
    path_canonical_existing(directory, canonical, sizeof(canonical));
    str_format(padded, sizeof(padded), "%s\\\\", canonical);
    path_canonical_existing(padded, padded_canonical, sizeof(padded_canonical));
    str_copy(lower, sizeof(lower), canonical);
    str_lower(lower);
    path_canonical_existing(lower, lower_canonical, sizeof(lower_canonical));
    if (!str_ieq(canonical, padded_canonical) ||
        canonical[strlen(canonical) - 1] == '\\' &&
        strlen(canonical) > 3) {
        failures++;
    }
    if (!str_ieq(canonical, lower_canonical)) {
        failures++;
    }
    short_length = GetShortPathNameA(directory, short_path,
                                     (DWORD)sizeof(short_path));
    if (short_length > 0 && short_length < (DWORD)sizeof(short_path)) {
        short_path[short_length] = '\0';
        if (!str_ieq(short_path, directory)) {
            short_long_tested = 1;
            path_canonical_existing(short_path, short_canonical,
                                    sizeof(short_canonical));
            if (!str_ieq(canonical, short_canonical)) {
                failures++;
            }
        }
    }
    RemoveDirectoryA(directory);
    printf("TESTPATH api=%d normalize=%d case=%d trailing=%d short_long=%d ok=%d\n",
           api_available, failures == 0 ? 1 : 0, failures == 0 ? 1 : 0,
           failures == 0 ? 1 : 0, short_long_tested,
           failures == 0 ? 1 : 0);
    fflush(stdout);
    return failures == 0 ? 0 : 1;
}

/* Gate 2 regression: XP reported seven Code 0 devices because the filter
 * treated "not DN_STARTED" as abnormal.  Exercise the exact status/problem
 * pairs reported by XP (0x01802000 and 0x41802000 with Problem=0) so a
 * future edit cannot reintroduce the started-bit false positive. */
static int run_pnp_selftest(void)
{
    static const unsigned long statuses[7] = {
        0x00000000UL, 0x00000008UL, 0x01802000UL, 0x41802000UL,
        0x00000000UL, 0x00000008UL, 0x01802000UL
    };
    static const unsigned long problems[7] = {
        0UL, 0UL, 0UL, 0UL, 24UL, 10UL, 28UL
    };
    static const int expected[7] = {0, 0, 0, 0, 1, 1, 1};
    int failures;
    int index;

    failures = 0;
    for (index = 0; index < 7; index++) {
        int actual;

        actual = pnp_problem_is_anomaly(statuses[index], problems[index]);
        printf("TESTPNP status=0x%lx problem=%lu anomaly=%d expected=%d ok=%d\n",
               (unsigned long)statuses[index], (unsigned long)problems[index],
               actual, expected[index], actual == expected[index] ? 1 : 0);
        if (actual != expected[index]) {
            failures++;
        }
    }
    fflush(stdout);
    return failures == 0 ? 0 : 1;
}

static void headless_defaults(char *host, size_t host_size, int *port, int *udp_port,
                              int *duration, char *name, size_t name_size,
                              char *os_name, size_t os_size, char *chat_text,
                              size_t chat_size, int *use_discovery)
{
    char version[32];
    char family[16];
    DWORD computer_size;
    char computer[64];

    (void)chat_size;
    str_copy(host, host_size, "");
    *port = DSH98_DEFAULT_PORT;
    *udp_port = DSH98_DEFAULT_UDP_PORT;
    *duration = 20;
    *use_discovery = 0;
    chat_text[0] = '\0';
    computer_size = (DWORD)sizeof(computer);
    computer[0] = '\0';
    GetComputerNameA(computer, &computer_size);
    str_copy(name, name_size, computer[0] != '\0' ? computer : "WIN98-CLIENT");
    os_detect(os_name, os_size, version, sizeof(version), family, sizeof(family));
    if (strstr(os_name, "98") == NULL && strstr(os_name, "XP") == NULL) {
        str_copy(os_name, os_size, "Windows 98");
    }
}

static int headless_run(int argc, char *argv[])
{
    char host[64];
    char name[72];
    char os_name[72];
    char pair_code[16];
    char chat_text[DSH98_CHAT_MAX];
    char token[65];
    char device_id[64];
    char error[256];
    char detail[256];
    int port;
    int udp_port;
    int duration;
    int use_discovery;
    int index;
    int failures;
    int result;
    int registered;
    int processed;
    int total_processed;
    int did_chat;
    long pending;
    DWORD start;
    DWORD now;
    DWORD next_heartbeat;
    client_conn conn;
    sbuf reply;

    headless_defaults(host, sizeof(host), &port, &udp_port, &duration, name, sizeof(name),
                      os_name, sizeof(os_name), chat_text, sizeof(chat_text), &use_discovery);
    pair_code[0] = '\0';
    for (index = 1; index < argc; index++) {
        const char *argument;
        argument = argv[index];
        if (strcmp(argument, "--hash-selftest") == 0) {
            return run_hash_selftest();
        }
        if (strcmp(argument, "--mt-selftest") == 0) {
            return run_mt_selftest();
        }
        if (strcmp(argument, "--mb-selftest") == 0) {
            return run_mb_selftest();
        }
        if (strcmp(argument, "--path-selftest") == 0) {
            return run_path_selftest();
        }
        if (strcmp(argument, "--pnp-selftest") == 0) {
            return run_pnp_selftest();
        }
        if (strcmp(argument, "--host") == 0 && index + 1 < argc) {
            index++;
            str_copy(host, sizeof(host), argv[index]);
        } else if (strcmp(argument, "--port") == 0 && index + 1 < argc) {
            index++;
            port = atoi(argv[index]);
        } else if (strcmp(argument, "--udp-port") == 0 && index + 1 < argc) {
            index++;
            udp_port = atoi(argv[index]);
        } else if (strcmp(argument, "--pair-code") == 0 && index + 1 < argc) {
            index++;
            str_copy(pair_code, sizeof(pair_code), argv[index]);
        } else if (strcmp(argument, "--duration") == 0 && index + 1 < argc) {
            index++;
            duration = atoi(argv[index]);
        } else if (strcmp(argument, "--name") == 0 && index + 1 < argc) {
            index++;
            str_copy(name, sizeof(name), argv[index]);
        } else if (strcmp(argument, "--os") == 0 && index + 1 < argc) {
            index++;
            str_copy(os_name, sizeof(os_name), argv[index]);
        } else if (strcmp(argument, "--chat") == 0 && index + 1 < argc) {
            index++;
            str_copy(chat_text, sizeof(chat_text), argv[index]);
        } else if (strcmp(argument, "--discover") == 0) {
            use_discovery = 1;
        } else if (strcmp(argument, "--help") == 0) {
            printf("dsh98_clienttest --host H --port P [--udp-port U] [--pair-code C]\n");
            printf("                 [--duration SEC] [--name N] [--os O] [--chat TEXT]\n");
            printf("                 [--discover] [--mt-selftest] [--path-selftest]\n");
            printf("                 [--pnp-selftest]\n");
            return 0;
        }
    }
    if (port <= 0 || port > 65535) {
        port = DSH98_DEFAULT_PORT;
    }
    if (udp_port <= 0 || udp_port > 65535) {
        udp_port = DSH98_DEFAULT_UDP_PORT;
    }
    if (duration < 1) {
        duration = 1;
    }
    if (duration > 300) {
        duration = 300;
    }

    state_init();
    EnterCriticalSection(&g_state.lock);
    g_state.port = port;
    g_state.udp_port = udp_port;
    str_copy(g_state.device_name, sizeof(g_state.device_name), name);
    str_copy(g_state.os_name, sizeof(g_state.os_name), os_name);
    str_copy(g_state.host, sizeof(g_state.host), host);
    LeaveCriticalSection(&g_state.lock);
    config_load();
    if (use_discovery) {
        /* Auto discovery must not be short-circuited by a cached host. */
        EnterCriticalSection(&g_state.lock);
        g_state.host[0] = '\0';
        LeaveCriticalSection(&g_state.lock);
    }
    conn_reset(&conn);
    conn_sync_from_state(&conn);
    conn.registered = 0;
    failures = 0;
    total_processed = 0;
    did_chat = 0;
    registered = 0;

    if (use_discovery && g_state.host[0] == '\0') {
        char found_host[64];
        int found_port;

        found_host[0] = '\0';
        found_port = 0;
        if (discovery_probe(udp_port, found_host, sizeof(found_host), &found_port)) {
            EnterCriticalSection(&g_state.lock);
            str_copy(g_state.host, sizeof(g_state.host), found_host);
            g_state.port = found_port;
            LeaveCriticalSection(&g_state.lock);
            str_format(detail, sizeof(detail), "host=%s port=%d",
                       found_host, found_port);
            detail[sizeof(detail) - 1] = '\0';
            print_result("DISCOVER", 1, detail);
        } else {
            print_result("DISCOVER", 0, NULL);
            failures++;
        }
        conn_sync_from_state(&conn);
    }
    if (g_state.host[0] == '\0') {
        print_result("HOST", 0, "host_missing");
        state_close();
        return 2;
    }
    str_format(detail, sizeof(detail), "host=%s port=%d name=%s",
               conn.host, conn.port, conn.device_name);
    detail[sizeof(detail) - 1] = '\0';
    print_result("TARGET", 1, detail);
    str_format(detail, sizeof(detail), "os_tier=%s caps=10 edit_limit=%lu preview=%d",
               g_os_tier, edit_limit_bytes(), reply_spill_limit());
    detail[sizeof(detail) - 1] = '\0';
    print_result("OS", 1, detail);

    if (pair_code[0] != '\0') {
        error[0] = '\0';
        token[0] = '\0';
        device_id[0] = '\0';
        result = client_pair(&conn, pair_code, device_id, sizeof(device_id),
                             token, sizeof(token), error, sizeof(error));
        if (result == DSH98_RESULT_OK) {
            EnterCriticalSection(&g_state.lock);
            str_copy(g_state.token, sizeof(g_state.token), token);
            str_copy(g_state.device_id, sizeof(g_state.device_id), device_id);
            g_state.paired = 1;
            g_state.connected = 1;
            LeaveCriticalSection(&g_state.lock);
            config_save();
            str_format(detail, sizeof(detail),
                       "device_id=%s token_len=%d", device_id, (int)strlen(token));
            detail[sizeof(detail) - 1] = '\0';
            print_result("PAIR", 1, detail);
            state_logf("配对成功，设备 ID %s", device_id);
        } else {
            print_result("PAIR", 0, "see_log");
            printf("TESTPAIRERR %s\n", error);
            fflush(stdout);
            failures++;
            state_close();
            return 3;
        }
        conn_sync_from_state(&conn);
    }
    if (conn.token[0] == '\0') {
        print_result("TOKEN", 0, "no_token");
        state_close();
        return 4;
    }
    error[0] = '\0';
    result = client_register(&conn, error, sizeof(error));
    if (result != DSH98_RESULT_OK) {
        print_result("REGISTER", 0, "http_error");
        failures++;
        state_close();
        return 5;
    }
    registered = 1;
    conn.registered = 1;
    conn.last_heartbeat = GetTickCount();
    print_result("REGISTER", 1, "caps=10 proto=1");
    state_logf("已注册主机 %s:%d", conn.host, conn.port);
    str_format(detail, sizeof(detail), "device_id=%s",
               g_state.device_id);
    detail[sizeof(detail) - 1] = '\0';
    print_result("READY", 1, detail);

    if (chat_text[0] != '\0') {
        if (sb_init(&reply, 512)) {
            error[0] = '\0';
            result = client_chat(&conn, chat_text, &reply, NULL, 0, NULL, 0,
                                 error, sizeof(error));
            if (result == DSH98_RESULT_OK) {
                str_format(detail, sizeof(detail), "reply_len=%d",
                           (int)reply.len);
                detail[sizeof(detail) - 1] = '\0';
                print_result("CHAT", 1, detail);
            } else {
                print_result("CHAT", 0, "failed");
                failures++;
            }
            sb_free(&reply);
        }
        did_chat = 1;
    }

    start = GetTickCount();
    next_heartbeat = start;
    while ((int)(GetTickCount() - start) < duration * 1000) {
        now = GetTickCount();
        if ((int)(now - next_heartbeat) >= 0) {
            error[0] = '\0';
            pending = 0;
            result = client_heartbeat(&conn, &pending, error, sizeof(error));
            if (result != DSH98_RESULT_OK) {
                print_result("HEARTBEAT", 0, "failed");
                failures++;
                break;
            }
            print_result("HEARTBEAT", 1, "ok");
            next_heartbeat = now + 5000UL;
        }
        error[0] = '\0';
        processed = 0;
        result = client_poll(&conn, &processed, error, sizeof(error));
        if (result == DSH98_RESULT_AUTH) {
            print_result("POLL", 0, "unauthorized");
            failures++;
            break;
        }
        total_processed += processed;
        if (result != DSH98_RESULT_OK) {
            print_result("POLL", 0, "transport");
            failures++;
            break;
        }
        Sleep(100);
    }
    /* Task-level failures (for example an explicitly rejected capability) are
     * reported in the DONE line for the caller to inspect; only transport,
     * pairing and authentication problems fail the harness. */
    str_format(detail, sizeof(detail),
               "tasks=%d completed=%ld failed=%ld chat=%d registered=%d",
               total_processed, (long)g_state.tasks_completed,
               (long)g_state.tasks_failed, did_chat, registered);
    detail[sizeof(detail) - 1] = '\0';
    print_result("DONE", failures == 0 ? 1 : 0, detail);
    state_close();
    return failures == 0 ? 0 : 1;
}

int main(int argc, char *argv[])
{
    WSADATA wsa;
    int startup;
    int exit_code;

    startup = WSAStartup(MAKEWORD(1, 1), &wsa);
    if (startup != 0) {
        printf("TESTWINSOCK ok=0 code=%d\n", startup);
        return 2;
    }
    printf("TESTWINSOCK ok=1 version=%u.%u\n", (unsigned int)LOBYTE(wsa.wVersion),
           (unsigned int)HIBYTE(wsa.wVersion));
    fflush(stdout);
    exit_code = headless_run(argc, argv);
    WSACleanup();
    return exit_code;
}

#else /* DSH98_HEADLESS_TEST */

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR command_line,
                   int show_command)
{
    WSADATA wsa;
    int startup;
    int exit_code;

    (void)previous;
    (void)command_line;
    startup = WSAStartup(MAKEWORD(1, 1), &wsa);
    if (startup != 0) {
        MessageBoxA(NULL, "Winsock 1.1 初始化失败，无法启动 DSH-98 客户端。",
                    "DSH-98 Bridge", MB_OK | MB_ICONERROR);
        return 1;
    }
    exit_code = gui_run(instance, show_command);
    WSACleanup();
    return exit_code;
}

#endif /* DSH98_HEADLESS_TEST */
