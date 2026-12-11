/*
 * DSH-98 Bridge - Phase 3 Step 3.1
 * Minimal Win98/XP compatibility verifier.
 *
 * Strict ANSI C (C89), 32-bit PE console program.
 * Source file is stored as GBK / CP936 because all user-facing text is
 * Simplified Chinese for Win98/XP.
 *
 * Tests:
 *   1. ANSI code page + Chinese console/MessageBox display
 *   2. GetVersion / GlobalMemoryStatus / GetDiskFreeSpaceExA(回退 A) / FindFirstFileA
 *   3. COMSPEC + temp-file redirection + CreateProcessA "ver" with 15000 ms reap timeout
 *   4. Winsock 1.1, UDP broadcast discovery (port 8081), HTTP/1.0 GET /ping
 *
 * Build: build.bat verify
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winsock.h>
#include <tlhelp32.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef CREATE_NO_WINDOW
#define CREATE_NO_WINDOW 0x08000000
#endif

#define VERIFY_PROCESS_WAIT_MS   15000
#define VERIFY_FILE_READ_WAIT_MS 2000
#define VERIFY_UDP_TIMEOUT_MS    1500
#define VERIFY_HTTP_TIMEOUT_MS   5000

static int g_failures = 0;
static DWORD g_platform = 0;

typedef struct {
    char path[MAX_PATH];
    char data[2048];
    DWORD bytes;
} FILE_READER;

static FILE_READER g_file_reader;

static void mark_failure(const char *message)
{
    g_failures++;
    printf("[FAIL] %s\n", message);
    fflush(stdout);
}

static void mark_pass(const char *message)
{
    printf("[ OK ] %s\n", message);
    fflush(stdout);
}

static void print_last_error(const char *where)
{
    DWORD error;

    error = GetLastError();
    printf("  %s 失败，Win32 错误码=%lu\n", where, (unsigned long)error);
    fflush(stdout);
}

static void print_platform_label(void)
{
    if (g_platform == VER_PLATFORM_WIN32_WINDOWS) {
        printf("  内核识别：WIN_98_9X\n");
    } else if (g_platform == VER_PLATFORM_WIN32_NT) {
        printf("  内核识别：WIN_XP_NT\n");
    } else {
        printf("  内核识别：WIN_OTHER (dwPlatformId=%lu)\n", (unsigned long)g_platform);
    }
}

/* ------------------------------------------------------------------ */
/* 1. ANSI code page / Chinese font display                            */
/* ------------------------------------------------------------------ */static int test_codepage(void)
{
    int acp;
    int oem;
    int console_cp;

    printf("\n[1/4] 系统 ANSI 代码页与中文字体显示验证\n");

    acp = GetACP();
    oem = GetOEMCP();
    console_cp = GetConsoleCP();

    printf("  GetACP()       = %d\n", acp);
    printf("  GetOEMCP()     = %d\n", oem);
    printf("  GetConsoleCP() = %d\n", console_cp);
    printf("  Win98 兼容策略：不调用 SetConsoleOutputCP/SetConsoleCP（返回 120）。\n");

    if (acp == 936) {
        mark_pass("系统 ANSI 代码页是 936 (GBK / 简体中文)");
    } else {
        mark_failure("系统 ANSI 代码页不是 936，中文可能乱码");
    }
    if (oem == 936) {
        mark_pass("系统 OEM 代码页是 936，控制台可直接显示 GBK 中文");
    } else {
        mark_failure("系统 OEM 代码页不是 936，控制台中文可能乱码");
    }

    printf("  中文字体显示：简体中文测试 你好，世界。\n");
    printf("  请确认这一行以及稍后的中文消息框没有乱码。\n");
    fflush(stdout);
    return acp;
}

/* ------------------------------------------------------------------ */
/* 2. Native Win32 API diagnostics                                     */
/* ------------------------------------------------------------------ */
typedef struct verify_uint64 {
    unsigned long low;
    unsigned long high;
} verify_uint64;

typedef BOOL (WINAPI *verify_disk_space_ex_fn)(const char *root, void *free_bytes,
                                               void *total_bytes, void *total_free_bytes);

static double verify_uint64_mb(unsigned long low, unsigned long high)
{
    return ((double)high * 4294967296.0 + (double)low) / 1048576.0;
}

/* GetDiskFreeSpaceA caps FAT32 at 2047.7 MB on Windows 9x; prefer the
 * 64-bit GetDiskFreeSpaceExA when kernel32 exports it and fall back
 * otherwise.  The 64-bit values are read as two DWORD halves so the
 * program stays ANSI C89 (no long long). */
static int query_disk_space_mb(const char *root, double *free_mb, double *total_mb,
                               int *used_ex)
{
    HMODULE module;
    FARPROC procedure;
    verify_disk_space_ex_fn query_ex;
    verify_uint64 free_bytes;
    verify_uint64 total_bytes;
    verify_uint64 total_free_bytes;
    DWORD sectors_per_cluster;
    DWORD bytes_per_sector;
    DWORD free_clusters;
    DWORD total_clusters;

    *free_mb = 0.0;
    *total_mb = 0.0;
    *used_ex = 0;
    module = GetModuleHandleA("kernel32.dll");
    if (module == NULL) {
        module = LoadLibraryA("kernel32.dll");
    }
    query_ex = NULL;
    if (module != NULL) {
        procedure = GetProcAddress(module, "GetDiskFreeSpaceExA");
        if (procedure != NULL) {
            query_ex = (verify_disk_space_ex_fn)procedure;
        }
    }
    if (query_ex != NULL) {
        ZeroMemory(&free_bytes, sizeof(free_bytes));
        ZeroMemory(&total_bytes, sizeof(total_bytes));
        ZeroMemory(&total_free_bytes, sizeof(total_free_bytes));
        if (query_ex(root, &free_bytes, &total_bytes, &total_free_bytes)) {
            *free_mb = verify_uint64_mb(free_bytes.low, free_bytes.high);
            *total_mb = verify_uint64_mb(total_bytes.low, total_bytes.high);
            *used_ex = 1;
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
    *free_mb = ((double)sectors_per_cluster * (double)bytes_per_sector *
                (double)free_clusters) / 1048576.0;
    *total_mb = ((double)sectors_per_cluster * (double)bytes_per_sector *
                 (double)total_clusters) / 1048576.0;
    return 1;
}

static void test_win32(void)
{
    DWORD version;
    OSVERSIONINFOA osvi;
    BOOL ok;
    MEMORYSTATUS memory;
    double total_mb;
    double free_mb;
    int used_ex;
    HANDLE find_handle;
    WIN32_FIND_DATAA find_data;
    int count;
    int shown;

    printf("\n[2/4] 原生 Win32 API 诊断\n");

    version = GetVersion();
    printf("  GetVersion() = 0x%08lX\n", (unsigned long)version);
    printf("  GetVersion() 原始低字=0x%04lX, 高字=0x%04lX\n",
           (unsigned long)(version & 0xFFFFUL),
           (unsigned long)((version >> 16) & 0xFFFFUL));

    ZeroMemory(&osvi, sizeof(osvi));
    osvi.dwOSVersionInfoSize = sizeof(osvi);
    ok = GetVersionExA(&osvi);
    if (!ok) {
        print_last_error("GetVersionExA");
        mark_failure("GetVersionExA 调用失败，无法可靠区分 9x / NT");
        g_platform = 0;
    } else {
        g_platform = osvi.dwPlatformId;
        printf("  GetVersionExA: major=%lu minor=%lu build(raw)=%lu LOWORD(build)=%lu platform=%lu\n",
               (unsigned long)osvi.dwMajorVersion,
               (unsigned long)osvi.dwMinorVersion,
               (unsigned long)osvi.dwBuildNumber,
               (unsigned long)LOWORD(osvi.dwBuildNumber),
               (unsigned long)osvi.dwPlatformId);
        print_platform_label();
        if (g_platform == VER_PLATFORM_WIN32_WINDOWS) {
            mark_pass("识别为 WIN_98_9X");
        } else if (g_platform == VER_PLATFORM_WIN32_NT) {
            mark_pass("识别为 WIN_XP_NT");
        } else {
            mark_failure("无法识别为 WIN_98_9X 或 WIN_XP_NT");
        }
    }

    ZeroMemory(&memory, sizeof(memory));
    GlobalMemoryStatus(&memory);
    /* dwTotalPhys / dwAvailPhys are BYTES; divide by 1048576 for MB. */
    printf("  GlobalMemoryStatus: load=%lu%% total=%lu bytes (%lu MB) avail=%lu bytes (%lu MB)\n",
           (unsigned long)memory.dwMemoryLoad,
           (unsigned long)memory.dwTotalPhys,
           (unsigned long)(memory.dwTotalPhys / 1048576UL),
           (unsigned long)memory.dwAvailPhys,
           (unsigned long)(memory.dwAvailPhys / 1048576UL));
    if (memory.dwTotalPhys == 0) {
        mark_failure("GlobalMemoryStatus 返回物理内存为 0");
    } else {
        mark_pass("GlobalMemoryStatus 读取内存成功（字节单位 + MB 换算）");
    }

    total_mb = 0.0;
    free_mb = 0.0;
    used_ex = 0;
    if (query_disk_space_mb("C:\\", &free_mb, &total_mb, &used_ex)) {
        printf("  %s(C:\\): 总容量约 %.1f MB, 可用约 %.1f MB\n",
               used_ex ? "GetDiskFreeSpaceExA" : "GetDiskFreeSpaceA(回退)",
               total_mb, free_mb);
        if (used_ex) {
            mark_pass("GetDiskFreeSpaceExA 读取 C: 成功（64 位，突破 2GB 封顶）");
        } else {
            mark_pass("GetDiskFreeSpaceA 回退读取 C: 成功（本机无 Ex API）");
        }
    } else {
        print_last_error("GetDiskFreeSpaceExA/GetDiskFreeSpaceA(C:\\)");
        mark_failure("磁盘空间读取失败");
    }

    find_handle = FindFirstFileA("C:\\*.*", &find_data);
    if (find_handle == INVALID_HANDLE_VALUE) {
        print_last_error("FindFirstFileA(C:\\*.*)");
        mark_failure("FindFirstFileA 枚举 C:\\*.* 失败");
    } else {
        count = 0;
        shown = 0;
        do {
            count++;
            if (shown < 5) {
                printf("    [%d] %s\n", shown + 1, find_data.cFileName);
                shown++;
            }
        } while (FindNextFileA(find_handle, &find_data));
        FindClose(find_handle);
        printf("  FindFirstFileA: C:\\*.* 共枚举 %d 项\n", count);
        if (count > 0) {
            mark_pass("FindFirstFileA 目录枚举成功");
        } else {
            mark_failure("FindFirstFileA 没有枚举到任何目录项");
        }
    }
    fflush(stdout);
}

/* ------------------------------------------------------------------ */
/* 3. COMSPEC + temp file + CreateProcessA "ver"                       */
/* ------------------------------------------------------------------ */
static DWORD WINAPI file_reader_thread(LPVOID parameter)
{
    FILE_READER *reader;
    HANDLE file_handle;
    DWORD total;
    DWORD got;
    DWORD room;
    char chunk[512];

    reader = (FILE_READER *)parameter;
    total = 0;
    reader->data[0] = '\0';
    reader->bytes = 0;
    file_handle = CreateFileA(reader->path, GENERIC_READ,
                              FILE_SHARE_READ | FILE_SHARE_WRITE,
                              NULL, OPEN_EXISTING,
                              FILE_ATTRIBUTE_NORMAL, NULL);
    if (file_handle == INVALID_HANDLE_VALUE) {
        return 0;
    }
    while (total < (DWORD)(sizeof(reader->data) - 1)) {
        got = 0;
        if (!ReadFile(file_handle, chunk, (DWORD)sizeof(chunk), &got, NULL)) {
            break;
        }
        if (got == 0) {
            break;
        }
        room = (DWORD)(sizeof(reader->data) - 1) - total;
        if (got > room) {
            got = room;
        }
        memcpy(reader->data + total, chunk, (size_t)got);
        total += got;
    }
    CloseHandle(file_handle);
    reader->data[total] = '\0';
    reader->bytes = total;
    return 0;
}

static int find_winoldap_process(void)
{
    HANDLE snapshot;
    PROCESSENTRY32 entry;
    int found;

    snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) {
        print_last_error("CreateToolhelp32Snapshot");
        return -1;
    }
    found = 0;
    ZeroMemory(&entry, sizeof(entry));
    entry.dwSize = sizeof(entry);
    if (Process32First(snapshot, &entry)) {
        do {
            if (lstrcmpiA(entry.szExeFile, "winoldap.exe") == 0 ||
                lstrcmpiA(entry.szExeFile, "winoldap") == 0) {
                found = 1;
                break;
            }
        } while (Process32Next(snapshot, &entry));
    }
    CloseHandle(snapshot);
    return found;
}

static void test_comspec(void)
{
    char comspec[MAX_PATH];
    char temp_path[MAX_PATH];
    char temp_file[MAX_PATH];
    DWORD comspec_len;
    DWORD temp_path_len;
    UINT temp_result;
    HANDLE thread_handle;
    STARTUPINFOA startup;
    PROCESS_INFORMATION process;
    char command_line[MAX_PATH * 3];
    DWORD creation_flags;
    DWORD wait_result;
    DWORD read_wait;
    DWORD exit_code;
    DWORD thread_id;
    BOOL ok;
    int winoldap;

    printf("\n[3/4] COMSPEC 与 CreateProcessA 临时文件重定向 ver 验证\n");

    comspec_len = GetEnvironmentVariableA("COMSPEC", comspec, (DWORD)sizeof(comspec));
    if (comspec_len == 0 || comspec_len >= (DWORD)sizeof(comspec)) {
        print_last_error("GetEnvironmentVariableA(COMSPEC)");
        mark_failure("无法读取 COMSPEC 环境变量");
        return;
    }
    printf("  COMSPEC = %s\n", comspec);

    temp_path[0] = '\0';
    temp_file[0] = '\0';
    temp_path_len = GetTempPathA((DWORD)sizeof(temp_path), temp_path);
    if (temp_path_len == 0 || temp_path_len >= (DWORD)sizeof(temp_path)) {
        print_last_error("GetTempPathA");
        mark_failure("无法获取临时目录");
        return;
    }
    temp_result = GetTempFileNameA(temp_path, "DSH", 0, temp_file);
    if (temp_result == 0) {
        print_last_error("GetTempFileNameA");
        mark_failure("无法创建临时文件名");
        return;
    }
    DeleteFileA(temp_file);
    printf("  临时输出文件：%s\n", temp_file);

    ZeroMemory(&startup, sizeof(startup));
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESHOWWINDOW;
    startup.wShowWindow = SW_HIDE;

    sprintf(command_line, "\"%s\" /c ver > \"%s\"", comspec, temp_file);
    printf("  执行命令行：%s\n", command_line);

    creation_flags = 0;
    if (g_platform == VER_PLATFORM_WIN32_NT) {
        creation_flags = CREATE_NO_WINDOW;
    }

    ZeroMemory(&process, sizeof(process));
    ok = CreateProcessA(NULL, command_line, NULL, NULL, FALSE,
                        creation_flags, NULL, NULL, &startup, &process);
    if (!ok) {
        print_last_error("CreateProcessA");
        mark_failure("CreateProcessA 启动 COMSPEC /c ver 失败");
        DeleteFileA(temp_file);
        return;
    }

    wait_result = WaitForSingleObject(process.hProcess, VERIFY_PROCESS_WAIT_MS);
    if (wait_result == WAIT_TIMEOUT) {
        printf("  COMSPEC /c ver 超过 %d ms，强制回收子进程\n", VERIFY_PROCESS_WAIT_MS);
        TerminateProcess(process.hProcess, 0xFFFFFFFFUL);
        WaitForSingleObject(process.hProcess, 5000);
        mark_failure("COMSPEC /c ver 未在 15000 ms 内退出，已超时回收");
    } else if (wait_result != WAIT_OBJECT_0) {
        print_last_error("WaitForSingleObject(ver)");
        mark_failure("等待 COMSPEC /c ver 时发生错误");
    } else {
        exit_code = 0;
        if (GetExitCodeProcess(process.hProcess, &exit_code)) {
            printf("  COMSPEC /c ver 已正常退出，退出码=%lu\n", (unsigned long)exit_code);
            mark_pass("CreateProcessA + 15000 ms 等待正常回收");
        } else {
            print_last_error("GetExitCodeProcess(ver)");
            mark_failure("无法读取 COMSPEC /c ver 退出码");
        }
    }

    ZeroMemory(&g_file_reader, sizeof(g_file_reader));
    strncpy(g_file_reader.path, temp_file, sizeof(g_file_reader.path) - 1);
    g_file_reader.path[sizeof(g_file_reader.path) - 1] = '\0';

    thread_id = 0;
    thread_handle = CreateThread(NULL, 0, file_reader_thread, &g_file_reader, 0, &thread_id);
    if (thread_handle == NULL) {
        print_last_error("CreateThread(file_reader)");
        mark_failure("无法创建临时文件读取线程，ver 输出可能不可用");
    } else {
        printf("  CreateThread 使用 &dwThreadId 成功，线程 ID=%lu\n", (unsigned long)thread_id);
        mark_pass("CreateThread(&dwThreadId) 成功");
    }

    read_wait = WAIT_FAILED;
    if (thread_handle != NULL) {
        read_wait = WaitForSingleObject(thread_handle, VERIFY_FILE_READ_WAIT_MS);
    }

    if (thread_handle != NULL && read_wait == WAIT_OBJECT_0) {
        printf("  ver 输出：%s\n", g_file_reader.data);
        if (g_file_reader.bytes > 0) {
            mark_pass("临时文件成功读取 ver 输出");
        } else {
            mark_failure("ver 命令没有产生输出，或临时文件读取失败");
        }
    } else if (thread_handle != NULL) {
        printf("  临时文件读取线程未在 %d ms 内结束，可能存在 Winoldap 僵尸占用文件\n",
               VERIFY_FILE_READ_WAIT_MS);
        mark_failure("ver 临时文件读取超时，可能有 Winoldap 僵尸占用");
        WaitForSingleObject(thread_handle, 1000);
    } else {
        mark_failure("没有临时文件读取线程，ver 输出不可用");
    }

    if (thread_handle != NULL) {
        CloseHandle(thread_handle);
    }
    CloseHandle(process.hProcess);
    CloseHandle(process.hThread);

    if (DeleteFileA(temp_file)) {
        mark_pass("临时文件已删除");
    } else {
        print_last_error("DeleteFileA(ver temp)");
        mark_failure("临时文件删除失败，可能被 Winoldap 僵尸占用");
    }

    winoldap = find_winoldap_process();
    if (winoldap < 0) {
        mark_failure("无法枚举进程检查 Winoldap 僵尸");
    } else if (winoldap != 0) {
        mark_failure("检测到 winoldap 进程，可能存在 Winoldap 僵尸");
    } else {
        mark_pass("未发现 winoldap 僵尸进程");
    }
    fflush(stdout);
}

/* ------------------------------------------------------------------ */
/* 4. Winsock 1.1 / UDP discovery / HTTP ping                          */
/* ------------------------------------------------------------------ */
static int resolve_ipv4(const char *host, struct in_addr *address)
{
    unsigned long raw;
    struct hostent *resolved;

    raw = inet_addr(host);
    if (raw != INADDR_NONE) {
        address->s_addr = raw;
        return 1;
    }

    resolved = gethostbyname(host);
    if (resolved == NULL || resolved->h_addr_list == NULL ||
        resolved->h_addr_list[0] == NULL) {
        return 0;
    }
    memcpy(&address->s_addr, resolved->h_addr_list[0], (size_t)resolved->h_length);
    return 1;
}

static void test_network(const char *host, int port)
{
    WSADATA wsa;
    int startup_result;
    SOCKET udp_socket;
    BOOL broadcast_enabled;
    struct sockaddr_in udp_target;
    struct sockaddr_in udp_from;
    int from_length;
    char udp_request[32];
    char udp_reply[256];
    int sent;
    int received;
    int selected;
    fd_set read_set;
    fd_set write_set;
    struct timeval timeout;
    SOCKET http_socket;
    struct in_addr target_address;
    struct sockaddr_in http_target;
    u_long nonblocking;
    int result;
    int socket_error;
    int socket_error_length;
    char http_request[512];
    char http_response[2048];
    int total;
    int sent_total;
    int count;
    int first_line_length;
    char first_line[256];

    printf("\n[4/4] Winsock 1.1 / UDP 广播发现 / HTTP/1.0 GET /ping\n");

    startup_result = WSAStartup(MAKEWORD(1, 1), &wsa);
    if (startup_result != 0) {
        printf("  WSAStartup 失败，返回码=%d\n", startup_result);
        mark_failure("WSAStartup(MAKEWORD(1,1)) 失败");
        return;
    }
    printf("  WSAStartup 成功，协商版本=%u.%u\n",
           (unsigned int)LOBYTE(wsa.wVersion), (unsigned int)HIBYTE(wsa.wVersion));
    if (LOBYTE(wsa.wVersion) == 1 && HIBYTE(wsa.wVersion) == 1) {
        mark_pass("Winsock 1.1 初始化成功");
    } else {
        mark_failure("Winsock 未协商到 1.1");
    }

    /* UDP broadcast discovery */
    strcpy(udp_request, "DISCOVER_DSH98_HOST");
    udp_socket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (udp_socket == INVALID_SOCKET) {
        printf("  创建 UDP socket 失败，WSA 错误码=%d\n", WSAGetLastError());
        mark_failure("UDP socket 创建失败");
    } else {
        broadcast_enabled = TRUE;
        result = setsockopt(udp_socket, SOL_SOCKET, SO_BROADCAST,
                            (const char *)&broadcast_enabled,
                            (int)sizeof(broadcast_enabled));
        if (result == SOCKET_ERROR) {
            printf("  setsockopt(SO_BROADCAST) 失败，WSA 错误码=%d\n", WSAGetLastError());
            mark_failure("无法启用 UDP 广播");
        }

        ZeroMemory(&udp_target, sizeof(udp_target));
        udp_target.sin_family = AF_INET;
        udp_target.sin_port = htons(8081);
        udp_target.sin_addr.s_addr = htonl(INADDR_BROADCAST);

        sent = sendto(udp_socket, udp_request, (int)strlen(udp_request), 0,
                      (struct sockaddr *)&udp_target, (int)sizeof(udp_target));
        if (sent == SOCKET_ERROR) {
            printf("  UDP 广播发送失败，WSA 错误码=%d\n", WSAGetLastError());
            mark_failure("DISCOVER_DSH98_HOST 广播发送失败");
        } else {
            printf("  已广播 DISCOVER_DSH98_HOST 到 255.255.255.255:8081\n");
            FD_ZERO(&read_set);
            FD_SET(udp_socket, &read_set);
            timeout.tv_sec = 1;
            timeout.tv_usec = 500000;
            selected = select((int)udp_socket + 1, &read_set, NULL, NULL, &timeout);
            if (selected > 0 && FD_ISSET(udp_socket, &read_set)) {
                from_length = (int)sizeof(udp_from);
                received = recvfrom(udp_socket, udp_reply, (int)sizeof(udp_reply) - 1, 0,
                                    (struct sockaddr *)&udp_from, &from_length);
                if (received > 0) {
                    udp_reply[received] = '\0';
                    printf("  UDP 发现应答：%s\n", udp_reply);
                    if (strncmp(udp_reply, "DSH98_HOST|", 11) == 0) {
                        mark_pass("收到 DSH98_HOST UDP 发现应答");
                    } else {
                        mark_failure("UDP 应答格式不是 DSH98_HOST|...");
                    }
                } else {
                    printf("  recvfrom 失败，WSA 错误码=%d\n", WSAGetLastError());
                    mark_failure("UDP 发现应答接收失败");
                }
            } else {
                printf("  UDP 广播在 1.5 秒内没有应答（检查网络/防火墙/daemon 8081）\n");
                mark_failure("UDP 广播发现超时");
            }
        }
        closesocket(udp_socket);
    }

    /* HTTP/1.0 GET /ping */
    ZeroMemory(&target_address, sizeof(target_address));
    printf("  HTTP 目标：%s:%d\n", host, port);
    if (!resolve_ipv4(host, &target_address)) {
        printf("  无法解析目标主机：%s\n", host);
        mark_failure("HTTP 目标主机解析失败");
        WSACleanup();
        return;
    }

    http_socket = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (http_socket == INVALID_SOCKET) {
        printf("  创建 TCP socket 失败，WSA 错误码=%d\n", WSAGetLastError());
        mark_failure("HTTP TCP socket 创建失败");
        WSACleanup();
        return;
    }

    ZeroMemory(&http_target, sizeof(http_target));
    http_target.sin_family = AF_INET;
    http_target.sin_port = htons((u_short)port);
    http_target.sin_addr.s_addr = target_address.s_addr;

    nonblocking = 1;
    ioctlsocket(http_socket, FIONBIO, &nonblocking);
    result = connect(http_socket, (struct sockaddr *)&http_target, (int)sizeof(http_target));
    if (result == SOCKET_ERROR) {
        socket_error = WSAGetLastError();
        if (socket_error != WSAEWOULDBLOCK) {
            printf("  HTTP connect 失败，WSA 错误码=%d\n", socket_error);
            mark_failure("HTTP TCP 连接失败");
            closesocket(http_socket);
            WSACleanup();
            return;
        }
        FD_ZERO(&write_set);
        FD_SET(http_socket, &write_set);
        timeout.tv_sec = 5;
        timeout.tv_usec = 0;
        selected = select((int)http_socket + 1, NULL, &write_set, NULL, &timeout);
        if (selected <= 0) {
            printf("  HTTP connect 超时\n");
            mark_failure("HTTP TCP 连接超时");
            closesocket(http_socket);
            WSACleanup();
            return;
        }
        socket_error = 0;
        socket_error_length = (int)sizeof(socket_error);
        getsockopt(http_socket, SOL_SOCKET, SO_ERROR,
                   (char *)&socket_error, &socket_error_length);
        if (socket_error != 0) {
            printf("  HTTP connect 失败，SO_ERROR=%d\n", socket_error);
            mark_failure("HTTP TCP 连接失败");
            closesocket(http_socket);
            WSACleanup();
            return;
        }
    }
    nonblocking = 0;
    ioctlsocket(http_socket, FIONBIO, &nonblocking);
    mark_pass("HTTP TCP 连接建立");

    sprintf(http_request,
            "GET /ping HTTP/1.0\r\nHost: %s:%d\r\nConnection: close\r\n\r\n",
            host, port);
    count = (int)strlen(http_request);
    sent_total = 0;
    while (sent_total < count) {
        result = send(http_socket, http_request + sent_total, count - sent_total, 0);
        if (result == SOCKET_ERROR || result == 0) {
            break;
        }
        sent_total += result;
    }
    if (sent_total != count) {
        printf("  HTTP 请求发送不完整，WSA 错误码=%d\n", WSAGetLastError());
        mark_failure("HTTP/1.0 GET /ping 发送失败");
    } else {
        printf("  已发送 HTTP/1.0 GET /ping\n");
        total = 0;
        http_response[0] = '\0';
        while (total < (int)sizeof(http_response) - 1) {
            FD_ZERO(&read_set);
            FD_SET(http_socket, &read_set);
            timeout.tv_sec = 5;
            timeout.tv_usec = 0;
            selected = select((int)http_socket + 1, &read_set, NULL, NULL, &timeout);
            if (selected <= 0) {
                break;
            }
            result = recv(http_socket, http_response + total,
                          (int)sizeof(http_response) - 1 - total, 0);
            if (result <= 0) {
                break;
            }
            total += result;
        }
        http_response[total] = '\0';
        first_line_length = 0;
        while (first_line_length < (int)sizeof(first_line) - 1 &&
               first_line_length < total &&
               http_response[first_line_length] != '\r' &&
               http_response[first_line_length] != '\n') {
            first_line[first_line_length] = http_response[first_line_length];
            first_line_length++;
        }
        first_line[first_line_length] = '\0';
        printf("  HTTP 响应首行：%s\n", first_line);
        if (strstr(http_response, " 200 ") != NULL) {
            mark_pass("HTTP/1.0 GET /ping 返回 200");
        } else {
            mark_failure("HTTP/1.0 GET /ping 未返回 200");
        }
    }

    closesocket(http_socket);
    WSACleanup();
    fflush(stdout);
}

/* ------------------------------------------------------------------ */
/* MessageBox + main                                                   */
/* ------------------------------------------------------------------ */
static void show_summary_message(int acp)
{
    char message[1024];
    int result;

    if (g_failures == 0) {
        sprintf(message,
                "DSH-98 Step 3.1 验证完成。\r\n\r\n"
                "ANSI 代码页：%d\r\n"
                "内核家族：%s\r\n"
                "失败项：0\r\n\r\n"
                "中文显示正常，最小 Win98 API / Winsock 1.1 / UDP / HTTP 验证通过。",
                acp,
                (g_platform == VER_PLATFORM_WIN32_WINDOWS) ? "WIN_98_9X" : "WIN_XP_NT");
    } else {
        sprintf(message,
                "DSH-98 Step 3.1 验证完成，但有失败项。\r\n\r\n"
                "ANSI 代码页：%d\r\n"
                "内核家族：%s\r\n"
                "失败项：%d\r\n\r\n"
                "请查看控制台诊断日志。",
                acp,
                (g_platform == VER_PLATFORM_WIN32_WINDOWS) ? "WIN_98_9X" : "WIN_XP_NT",
                g_failures);
    }
    result = MessageBoxA(NULL, message, "DSH-98 Step 3.1 中文验证",
                         MB_OK | MB_ICONINFORMATION | MB_SETFOREGROUND);
    (void)result;
}

int main(int argc, char *argv[])
{
    int index;
    int no_gui;
    int port;
    int acp;
    char host[64];
    char target[128];
    char *colon;

    no_gui = 0;
    port = 8765;
    strcpy(host, "127.0.0.1");
    target[0] = '\0';

    for (index = 1; index < argc; index++) {
        if (strcmp(argv[index], "--no-gui") == 0) {
            no_gui = 1;
        } else if (strcmp(argv[index], "--help") == 0 ||
                   strcmp(argv[index], "-h") == 0) {
            printf("用法：verify_win98.exe [--no-gui] [host:port]\n");
            printf("示例：verify_win98.exe 192.0.2.10:8765\n");
            printf("默认目标：127.0.0.1:8765\n");
            return 0;
        } else if (target[0] == '\0') {
            strncpy(target, argv[index], sizeof(target) - 1);
            target[sizeof(target) - 1] = '\0';
        }
    }

    if (target[0] != '\0') {
        colon = strrchr(target, ':');
        if (colon != NULL) {
            *colon = '\0';
            strncpy(host, target, sizeof(host) - 1);
            host[sizeof(host) - 1] = '\0';
            port = atoi(colon + 1);
        } else {
            strncpy(host, target, sizeof(host) - 1);
            host[sizeof(host) - 1] = '\0';
        }
    }
    if (port <= 0 || port > 65535) {
        printf("端口无效：%d，使用默认 8765\n", port);
        port = 8765;
    }

    SetConsoleTitleA("DSH-98 Step 3.1 Win98 兼容性验证");

    printf("============================================================\n");
    printf(" DSH-98 Bridge - Phase 3 Step 3.1 Win98/XP 兼容性验证程序\n");
    printf(" 严格 ANSI C89 / GBK(CP936) / wsock32.lib / _WIN32_WINDOWS=0x0410\n");
    printf(" 目标 daemon：%s:%d\n", host, port);
    printf("============================================================\n");
    fflush(stdout);

    acp = test_codepage();
    test_win32();
    test_comspec();
    test_network(host, port);

    printf("\n============================================================\n");
    if (g_failures == 0) {
        printf(" Step 3.1 验证结果：全部通过 (0 失败)\n");
    } else {
        printf(" Step 3.1 验证结果：%d 项失败\n", g_failures);
    }
    printf("============================================================\n");
    fflush(stdout);

    if (!no_gui) {
        show_summary_message(acp);
    }
    return (g_failures == 0) ? 0 : 1;
}
