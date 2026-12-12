/**
 * dsh98-bridge: native DSH-98 Bridge plugin.
 *
 * Responsibilities
 *  - keep the Python daemon alive (singleton autostart, same as dsh98_plugin);
 *  - expose retro_status / retro_exec / retro_push_file / retro_processes /
 *    retro_diagnose / retro_session_context as native DSH tools that talk to
 *    the daemon's loopback IPC (X-IPC-Secret) instead of MCP;
 *  - register the /dsh98 human command (status, pairing code, management GUI);
 *  - run a loopback chat bridge so the daemon's POST /chat reuses the model
 *    selection of this DSH profile through ctx.llm.stream() - no
 *    DEEPSEEK_API_KEY and no headless CLI route.
 */

import { spawn } from 'node:child_process'
import crypto from 'node:crypto'
import fs from 'node:fs'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

export const inject = ['tools', 'commands']

const HERE = path.dirname(fs.realpathSync(fileURLToPath(import.meta.url)))
const REPO_ROOT = process.env.DSH98_REPO_ROOT || path.resolve(HERE, '..')

function resolvePythonExecutable(configured) {
  if (process.platform !== 'win32') return configured
  const name = path.basename(configured).toLowerCase()
  if (!name.startsWith('python') || !name.endsWith('.exe') || name.includes('pythonw')) {
    return configured
  }
  const candidate = path.join(path.dirname(configured), 'pythonw.exe')
  try {
    if (fs.existsSync(candidate)) return candidate
  } catch {
    /* keep the configured interpreter */
  }
  return configured
}

const PYTHON = resolvePythonExecutable(process.env.DSH98_PYTHON || 'python')
const DATA_DIR = process.env.DSH98_DATA_DIR
  || path.join(process.env.LOCALAPPDATA || process.env.HOME || REPO_ROOT, 'DSH98')
const BRIDGE_FILE = path.join(DATA_DIR, 'dsh_bridge.json')
const ONLINE_WINDOW_MS = 90 * 1000
const MAX_PUSH_BYTES = 2 * 1024 * 1024
const MAX_PUSH_BYTES_NT5 = 25 * 1024 * 1024
const TERMINAL = new Set(['COMPLETED', 'FAILED', 'CANCELLED', 'EXPIRED'])

function log(ctx, message) {
  try {
    ctx?.logger?.info?.(`[dsh98] ${message}`)
  } catch {
    /* logging must never break the plugin */
  }
}

function logError(ctx, message) {
  try {
    ctx?.logger?.warn?.(`[dsh98] ${message}`)
  } catch {
    /* ignore */
  }
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'))
  } catch {
    return undefined
  }
}

function readText(file) {
  try {
    return fs.readFileSync(file, 'utf8').trim()
  } catch {
    return ''
  }
}

function daemonState() {
  return readJson(path.join(DATA_DIR, 'daemon.json'))
}

function ipcSecret() {
  return readText(path.join(DATA_DIR, 'ipc.secret'))
}

function httpJson(port, method, requestPath, { secret, json, raw, contentType, timeoutMs = 15000 } = {}) {
  return new Promise((resolve, reject) => {
    let body
    const headers = { Connection: 'close' }
    if (json !== undefined) {
      body = Buffer.from(JSON.stringify(json), 'utf8')
      headers['Content-Type'] = 'application/json; charset=utf-8'
    } else if (raw !== undefined) {
      body = Buffer.from(raw)
      headers['Content-Type'] = contentType || 'application/octet-stream'
    }
    if (body) headers['Content-Length'] = String(body.length)
    if (secret) headers['X-IPC-Secret'] = secret
    const request = http.request(
      { host: '127.0.0.1', port, path: requestPath, method, headers, timeout: timeoutMs },
      (response) => {
        const chunks = []
        response.on('data', (chunk) => chunks.push(chunk))
        response.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8')
          let payload
          try {
            payload = JSON.parse(text)
          } catch {
            reject(new Error(`IPC ${method} ${requestPath} returned non-JSON (HTTP ${response.statusCode})`))
            return
          }
          if ((response.statusCode || 500) >= 400) {
            const error = new Error(String(payload.message || `HTTP ${response.statusCode}`))
            error.code = String(payload.error || `IPC_HTTP_${response.statusCode}`)
            reject(error)
            return
          }
          resolve(payload)
        })
      },
    )
    request.on('timeout', () => request.destroy(new Error(`IPC ${method} ${requestPath} timed out`)))
    request.on('error', reject)
    if (body) request.write(body)
    request.end()
  })
}

async function ipc(method, requestPath, options = {}) {
  const state = daemonState()
  const port = Number(state?.http_port)
  const secret = ipcSecret()
  if (!port || !secret) {
    throw new Error('DSH-98 daemon is not running (missing daemon.json or ipc.secret)')
  }
  return httpJson(port, method, requestPath, { ...options, secret })
}

/** Best-effort cleanup of a staged share file (e.g. an over-limit .zip). */
async function removeShare(name) {
  if (!name) return
  try {
    await ipc('POST', '/ipc/share/delete', { json: { name } })
  } catch {
    /* cleanup must never mask the original size/queue error */
  }
}

async function daemonReady() {
  try {
    await ipc('GET', '/ipc/status', { timeoutMs: 2500 })
    return true
  } catch {
    return false
  }
}

async function ensureDaemon(ctx) {
  if (await daemonReady()) return
  fs.mkdirSync(DATA_DIR, { recursive: true })
  log(ctx, `starting daemon (data=${DATA_DIR})`)
  const child = spawn(
    PYTHON,
    ['-m', 'dsh98_plugin.core.daemon_manager', 'start', '--data-dir', DATA_DIR],
    {
      cwd: REPO_ROOT,
      env: { ...process.env, PYTHONPATH: REPO_ROOT, PYTHONIOENCODING: 'utf-8' },
      // The daemon manager spawns the long-lived process with pythonw.exe +
      // CREATE_NO_WINDOW; the short-lived launcher only needs to stay hidden.
      // Do not use detached here: DETACHED_PROCESS conflicts with the hidden
      // console flags on Windows.
      detached: false,
      stdio: 'ignore',
      windowsHide: true,
    },
  )
  child.on('error', (error) => logError(ctx, `daemon spawn failed: ${error.message}`))
  child.unref()
  const deadline = Date.now() + 25000
  while (Date.now() < deadline) {
    await sleep(300)
    if (await daemonReady()) return
  }
  throw new Error(`DSH-98 daemon did not become ready within 25s (python=${PYTHON}, repo=${REPO_ROOT})`)
}

function isOnline(device) {
  if (device?.revoked_at) return false
  const seen = Date.parse(device?.last_seen || '')
  if (!Number.isFinite(seen)) return false
  return Date.now() - seen <= ONLINE_WINDOW_MS
}

/** Resolve one paired device record; returns undefined when it disappeared. */
async function lookupDevice(deviceId) {
  if (!deviceId) return undefined
  try {
    const payload = await ipc('GET', '/ipc/devices')
    return (payload.devices || []).find((device) => device.device_id === deviceId)
  } catch {
    return undefined
  }
}

/** v1.3.0 tiering: only an explicit nt5 device gets the 25 MiB ceiling. */
function devicePushLimit(device) {
  return device?.os_tier === 'nt5' ? MAX_PUSH_BYTES_NT5 : MAX_PUSH_BYTES
}

function deviceOsTier(device) {
  return device?.os_tier === 'nt5' ? 'nt5' : 'win9x'
}

/** nt5 transfers/polls may take 180 s; win9x keeps a shorter budget. */
function deviceTimeoutSeconds(device) {
  return device?.os_tier === 'nt5' ? 180 : 60
}

function limitLabel(bytes) {
  return bytes >= 25 * 1024 * 1024 ? '25 MiB' : '2 MiB'
}

function crc32(buffer) {
  let table = crc32.table
  if (!table) {
    table = new Uint32Array(256)
    for (let index = 0; index < 256; index += 1) {
      let value = index
      for (let bit = 0; bit < 8; bit += 1) {
        value = (value & 1) ? (0xEDB88320 ^ (value >>> 1)) : (value >>> 1)
      }
      table[index] = value >>> 0
    }
    crc32.table = table
  }
  let value = 0xFFFFFFFF
  for (const byte of buffer) {
    value = table[(value ^ byte) & 0xFF] ^ (value >>> 8)
  }
  return ((value ^ 0xFFFFFFFF) >>> 0).toString(16).padStart(8, '0')
}

const SENSITIVE_NAMES = new Set([
  'autoexec.bat', 'config.sys', 'win.ini', 'system.ini', 'boot.ini', 'ntldr',
  'ntdetect.com', 'io.sys', 'msdos.sys', 'bootmgr', 'pagefile.sys',
  'hiberfil.sys', 'swapfile.sys', 'desktop.ini',
])
const RESERVED_NAMES = new Set([
  'con', 'prn', 'aux', 'nul',
  'com1', 'com2', 'com3', 'com4', 'com5', 'com6', 'com7', 'com8', 'com9',
  'lpt1', 'lpt2', 'lpt3', 'lpt4', 'lpt5', 'lpt6', 'lpt7', 'lpt8', 'lpt9',
])

function validateRemoteName(name) {
  if (typeof name !== 'string') throw new Error('remote_name must be a string')
  const value = name.trim()
  if (value.length < 1 || value.length > 120) throw new Error('remote_name must be 1..120 characters')
  if (value.includes('/') || value.includes('\\')) throw new Error('remote_name must not contain path separators')
  if (value === '.' || value === '..') throw new Error('remote_name must be a plain filename')
  if (value.startsWith('.')) throw new Error('hidden remote_name is not allowed')
  if (/[:\x00-\x1f]/.test(value)) throw new Error('remote_name contains an illegal character')
  if (/[ .]$/.test(value)) throw new Error('remote_name must not end with a space or dot')
  if (RESERVED_NAMES.has(value.split('.')[0].toLowerCase())) throw new Error('reserved device name is not allowed')
  if (SENSITIVE_NAMES.has(value.toLowerCase())) throw new Error('sensitive system filename is not allowed')
  return value
}

async function waitTask(taskId, timeoutSeconds, signal) {
  const deadline = Date.now() + timeoutSeconds * 1000
  for (;;) {
    if (signal?.aborted) throw new Error('cancelled')
    const payload = await ipc('GET', `/ipc/tasks/${encodeURIComponent(taskId)}`)
    const task = payload.task
    if (TERMINAL.has(String(task?.status))) return { task, timedOut: false }
    if (Date.now() > deadline) {
      try {
        await ipc('POST', `/ipc/tasks/${encodeURIComponent(taskId)}/cancel`, { json: {} })
      } catch {
        /* the task may already be terminal */
      }
      return { task, timedOut: true }
    }
    await sleep(250)
  }
}

function textBlock(value) {
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  return [{ type: 'text', text }]
}

const OBJECT_OUTPUT = {
  schema: { type: 'object', additionalProperties: true },
  render: (_args, value) => textBlock(value),
}

const STATUS_TOOL = {
  name: 'retro_status',
  description:
    'List DSH-98 bridge devices (Win98/XP) with generation, capabilities, online state, and current task counts. No arguments.',
  parameters: { type: 'object', properties: {}, additionalProperties: false },
  output: OBJECT_OUTPUT,
  timeoutMs: 20000,
  async execute() {
    await ensureDaemon()
    const [status, devices, tasks] = await Promise.all([
      ipc('GET', '/ipc/status'),
      ipc('GET', '/ipc/devices'),
      ipc('GET', '/ipc/tasks'),
    ])
    const list = (devices.devices || []).map((device) => ({
      device_id: device.device_id,
      name: device.name,
      os: device.os,
      generation: device.generation,
      proto: device.proto,
      caps: device.caps,
      last_seen: device.last_seen,
      revoked_at: device.revoked_at,
      online: isOnline(device),
    }))
    const recent = (tasks.tasks || []).slice(-20).map((task) => ({
      task_id: task.task_id,
      device_id: task.device_id,
      kind: task.kind,
      status: task.status,
      created_at: task.created_at,
      updated_at: task.updated_at,
      delivery_count: task.delivery_count,
      error: task.error,
    }))
    return {
      daemon: {
        pid: status.pid,
        instance_id: status.instance_id,
        http_port: status.http_port,
        udp_port: status.udp_port,
        uptime: status.uptime,
        version: status.version,
        pairing: status.pairing,
      },
      devices: list,
      tasks: recent,
    }
  },
}

const EXEC_TOOL = {
  name: 'retro_exec',
  description:
    'Dispatch one audited DSH-98 capability operation to a Win98/XP device and wait for a terminal state. Allowed operations: sys.info, diag.snapshot, fs.list, fs.read, proc.list, diag.logs, fs.push, file.download, chat. Free-form shell commands are rejected by the daemon.',
  parameters: {
    type: 'object',
    properties: {
      device_id: { type: 'string', description: 'Registered device id, e.g. dev-...' },
      operation: {
        type: 'string',
        description: 'Capability name: sys.info, diag.snapshot, fs.list, fs.read, proc.list, diag.logs, fs.push, file.download, chat.',
      },
      args: { type: 'object', additionalProperties: true, description: 'Operation arguments (e.g. {path} for fs.list/fs.read).' },
      timeout: { type: 'number', minimum: 1, maximum: 120, description: 'Seconds to wait before cancelling the task (default 15).' },
    },
    required: ['device_id', 'operation'],
    additionalProperties: false,
  },
  output: OBJECT_OUTPUT,
  timeoutMs: 130000,
  async execute(args, exec) {
    const input = args || {}
    const deviceId = String(input.device_id || '').trim()
    const operation = String(input.operation || '').trim()
    if (!deviceId) throw new Error('device_id is required')
    if (!operation) throw new Error('operation is required')
    const timeoutSeconds = Math.max(1, Math.min(120, Number(input.timeout) || 15))
    const payload = (input.args && typeof input.args === 'object') ? input.args : {}
    await ensureDaemon()
    const created = await ipc('POST', '/ipc/tasks', {
      json: {
        device_id: deviceId,
        kind: operation,
        payload,
        ttl: Math.min(3600, timeoutSeconds + 60),
      },
    })
    const taskId = created?.task?.task_id
    if (!taskId) throw new Error('daemon did not return a task id')
    const startedAt = Date.now()
    const { task, timedOut } = await waitTask(taskId, timeoutSeconds, exec?.signal)
    return {
      device_id: deviceId,
      operation,
      task_id: taskId,
      status: task.status,
      timed_out: timedOut,
      elapsed_ms: Date.now() - startedAt,
      result: task.result,
      error: task.error,
    }
  },
}

const PUSH_TOOL = {
  name: 'retro_push_file',
  description:
    'Stage a local file or folder (max 2 MiB on win9x, 25 MiB on nt5/Win2K-XP) and push it to a Win98/XP device inbox\\ sandbox. Folders are zipped (ZIP_DEFLATED) automatically. The client verifies SHA-256/CRC32 before writing; remote_name must be a plain filename.',
  parameters: {
    type: 'object',
    properties: {
      device_id: { type: 'string', description: 'Registered device id.' },
      local_path: { type: 'string', description: 'Absolute path of the local file or folder to push.' },
      remote_name: { type: 'string', description: 'Plain filename written under the device inbox\\ (no path separators). Folders get a .zip suffix automatically.' },
      overwrite: { type: 'boolean', description: 'Allow replacing an existing inbox file (default false).' },
    },
    required: ['device_id', 'local_path', 'remote_name'],
    additionalProperties: false,
  },
  output: OBJECT_OUTPUT,
  timeoutMs: 200000,
  async execute(args, exec) {
    const input = args || {}
    const deviceId = String(input.device_id || '').trim()
    if (!deviceId) throw new Error('device_id is required')
    const localPath = path.resolve(String(input.local_path || ''))
    await ensureDaemon()
    const device = await lookupDevice(deviceId)
    if (!device) throw new Error(`unknown device: ${deviceId}`)
    const limit = devicePushLimit(device)
    const overwrite = input.overwrite === true
    let staged
    let data
    let cleanName
    let zipInfo = null
    let directory = null
    try {
      directory = fs.statSync(localPath).isDirectory() ? localPath : null
    } catch (error) {
      throw new Error(`cannot read local path: ${error.message}`)
    }
    if (directory) {
      let zipName = validateRemoteName(input.remote_name)
      if (!zipName.toLowerCase().endsWith('.zip')) zipName = validateRemoteName(`${zipName}.zip`)
      cleanName = zipName
      staged = await ipc('POST', '/ipc/zipdir', {
        json: { local_path: directory, name: cleanName, overwrite, device_id: deviceId },
        timeoutMs: 120000,
      })
      zipInfo = { entries: Number(staged.entries || 0), source_bytes: Number(staged.source_bytes || 0) }
      if (Number(staged.size) > limit) {
        await removeShare(cleanName)
        throw new Error(`zipped folder is ${staged.size} bytes; maximum for ${deviceOsTier(device)} is ${limitLabel(limit)}`)
      }
    } else {
      cleanName = validateRemoteName(input.remote_name)
      try {
        data = fs.readFileSync(localPath)
      } catch (error) {
        throw new Error(`cannot read local file: ${error.message}`)
      }
      if (data.length > limit) {
        throw new Error(`file is ${data.length} bytes; maximum for ${deviceOsTier(device)} is ${limitLabel(limit)}`)
      }
      const sha256 = crypto.createHash('sha256').update(data).digest('hex')
      const crc = crc32(data)
      staged = await ipc(
        'POST',
        `/ipc/share?name=${encodeURIComponent(cleanName)}&overwrite=${overwrite ? '1' : '0'}&device_id=${encodeURIComponent(deviceId)}`,
        { raw: data, contentType: 'application/octet-stream', timeoutMs: 180000 },
      )
      if (String(staged.sha256 || '').toLowerCase() !== sha256 || Number(staged.size) !== data.length) {
        throw new Error('daemon staging digest does not match the local file')
      }
    }
    const size = Number(staged.size)
    const sha256 = String(staged.sha256 || '').toLowerCase()
    const crc = String(staged.crc32 || '').toLowerCase()
    if (size > limit) {
      await removeShare(cleanName)
      throw new Error(`staged payload is ${size} bytes; maximum for this device is ${limitLabel(limit)}`)
    }
    const download = `/dl/${encodeURIComponent(cleanName)}`
    let created
    try {
      created = await ipc('POST', '/ipc/tasks', {
        json: {
          device_id: deviceId,
          kind: 'file.download',
          payload: {
            name: cleanName,
            path: `inbox\\${cleanName}`,
            size,
            sha256,
            crc32: crc,
            download,
            url: download,
            overwrite,
          },
          ttl: 3600,
        },
      })
    } catch (error) {
      await removeShare(cleanName)
      throw error
    }
    const taskId = created?.task?.task_id
    if (!taskId) {
      await removeShare(cleanName)
      throw new Error('daemon did not return a task id')
    }
    const startedAt = Date.now()
    const fileInfo = { name: cleanName, size, sha256, crc32: crc, download, zipped: Boolean(zipInfo) }
    if (exec?.queueOnly === true) {
      // A device that is blocked in /chat cannot poll this task.  Queue it and
      // let the device fetch it right after the chat reply.
      return {
        device_id: deviceId,
        file: fileInfo,
        zip: zipInfo,
        task_id: taskId,
        status: 'QUEUED',
        timed_out: false,
        queued: true,
        elapsed_ms: Date.now() - startedAt,
        device_report: null,
        verified: false,
      }
    }
    const { task, timedOut } = await waitTask(taskId, deviceTimeoutSeconds(device), exec?.signal)
    const result = task.result || {}
    const verified = task.status === 'COMPLETED'
      && String(result.sha256 || '').toLowerCase() === sha256
      && Number(result.size) === size
    if (!timedOut && !verified) {
      throw new Error(`device did not verify the download (status=${task.status}, error=${task.error || ''})`)
    }
    return {
      device_id: deviceId,
      file: fileInfo,
      zip: zipInfo,
      task_id: taskId,
      status: task.status,
      timed_out: timedOut,
      queued: false,
      elapsed_ms: Date.now() - startedAt,
      device_report: result,
      verified,
    }
  },
}

async function generateReply(ctx, text, options = {}) {
  const llm = ctx.get('llm')
  const defaults = ctx.get('agentDefaultModel')
  if (!llm || !defaults) {
    throw Object.assign(new Error('DSH llm/agentDefaultModel services are unavailable'), { code: 'DSH_SERVICES_MISSING' })
  }
  const selection = defaults.currentSelection()
  if (!selection?.provider || !selection?.model) {
    throw Object.assign(new Error('no model selection is configured in this DSH profile'), { code: 'DSH_MODEL_MISSING' })
  }
  const deviceId = typeof options.deviceId === 'string' ? options.deviceId.trim() : ''
  const deviceSnapshot = options.deviceSnapshot && typeof options.deviceSnapshot === 'object'
    && !Array.isArray(options.deviceSnapshot)
    ? options.deviceSnapshot
    : undefined
  const history = Array.isArray(options.history) ? options.history : []
  // v1.3.0: resolve the device tier so the prompt/tools advertise the exact
  // per-device ceiling (2 MiB win9x / 25 MiB nt5) instead of a hard-coded one.
  const device = deviceId ? await lookupDevice(deviceId) : undefined
  const context = {
    osTier: deviceOsTier(device),
    pushLimit: devicePushLimit(device),
  }
  return runChatLoop(ctx, llm, selection, text, deviceId, deviceSnapshot, history, context)
}

/** Private bridge-only tool: download on the desktop, then push into inbox\. */
const DOWNLOAD_TOOL = {
  name: 'retro_download_to_device',
  description:
    'Download one public http(s) file on this desktop (max 2 MiB on win9x, 25 MiB on nt5/Win2K-XP) into a temporary directory, then push it to the paired Win98/XP device inbox\\ sandbox. Use this when the user asks to download software or a file to the device. It never installs or runs the file.',
  parameters: {
    type: 'object',
    properties: {
      device_id: { type: 'string', description: 'Registered device id.' },
      url: { type: 'string', description: 'Absolute public http:// or https:// URL (loopback/private/link-local hosts are rejected).' },
      remote_name: { type: 'string', description: 'Optional plain inbox filename; defaults to the URL basename.' },
      overwrite: { type: 'boolean', description: 'Allow replacing an existing inbox file (default false).' },
    },
    required: ['device_id', 'url'],
    additionalProperties: false,
  },
  timeoutMs: 220000,
  async execute(args, exec) {
    const input = args || {}
    const deviceId = String(input.device_id || '').trim()
    if (!deviceId) throw new Error('device_id is required')
    const device = await lookupDevice(deviceId)
    if (!device) throw new Error(`unknown device: ${deviceId}`)
    const limit = devicePushLimit(device)
    const url = parseDownloadUrl(input.url)
    const explicitName = typeof input.remote_name === 'string' ? input.remote_name.trim() : ''
    let remoteName = explicitName
    if (!remoteName) {
      let basename = path.posix.basename(url.pathname)
      try {
        basename = decodeURIComponent(basename)
      } catch {
        /* keep the raw basename */
      }
      remoteName = basename
    }
    const cleanName = validateRemoteName(remoteName)
    const downloadTimeoutMs = device?.os_tier === 'nt5' ? 180000 : 30000
    const data = await downloadBuffer(url, exec?.signal, limit, downloadTimeoutMs)
    const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'dsh98-dl-'))
    const localPath = path.join(directory, 'payload.bin')
    try {
      fs.writeFileSync(localPath, data)
      const pushed = await PUSH_TOOL.execute({
        device_id: deviceId,
        local_path: localPath,
        remote_name: cleanName,
        overwrite: input.overwrite === true,
      }, exec)
      return { ...pushed, source_url: url.toString(), downloaded_bytes: data.length, delivered: pushed.verified === true }
    } finally {
      try {
        fs.rmSync(directory, { recursive: true, force: true })
      } catch {
        /* temporary directory cleanup must not fail the push */
      }
    }
  },
}

/* ------------------------------------------------------------------ */
/* v1.3.0 read-only troubleshooting tools                             */
/* ------------------------------------------------------------------ */
async function runDeviceCapability(deviceId, operation, timeoutSeconds, signal) {
  await ensureDaemon()
  const device = await lookupDevice(deviceId)
  if (!device) throw new Error(`unknown device: ${deviceId}`)
  const created = await ipc('POST', '/ipc/tasks', {
    json: {
      device_id: deviceId,
      kind: operation,
      payload: {},
      ttl: Math.min(3600, timeoutSeconds + 60),
    },
  })
  const taskId = created?.task?.task_id
  if (!taskId) throw new Error('daemon did not return a task id')
  const startedAt = Date.now()
  const { task, timedOut } = await waitTask(taskId, timeoutSeconds, signal)
  return {
    device_id: deviceId,
    os_tier: deviceOsTier(device),
    operation,
    task_id: taskId,
    status: task.status,
    timed_out: timedOut,
    elapsed_ms: Date.now() - startedAt,
    result: task.result,
    error: task.error,
  }
}

const PROCESSES_TOOL = {
  name: 'retro_processes',
  description:
    'List running processes (name, PID, main window title) on a paired Win98/XP device via the read-only proc.list capability. Useful for diagnosing a hung or crashing application.',
  parameters: {
    type: 'object',
    properties: {
      device_id: { type: 'string', description: 'Registered device id.' },
      timeout: { type: 'number', minimum: 1, maximum: 180, description: 'Seconds to wait (default 30).' },
    },
    required: ['device_id'],
    additionalProperties: false,
  },
  output: OBJECT_OUTPUT,
  timeoutMs: 190000,
  async execute(args, exec) {
    const deviceId = String(args?.device_id || '').trim()
    if (!deviceId) throw new Error('device_id is required')
    const requested = Math.max(1, Math.min(180, Number(args?.timeout) || 30))
    return runDeviceCapability(deviceId, 'proc.list', requested, exec?.signal)
  },
}

const DIAGNOSE_TOOL = {
  name: 'retro_diagnose',
  description:
    'Collect read-only OS troubleshooting data from a paired device via diag.logs: Application/System Error and Warning events plus IP/gateway/DNS on Win2K/XP; on Win98 it reads BOOTLOG.TXT LoadFail / FAULTLOG.TXT and the local IP only (ipconfig is never launched on Win9x). Never shows a console window.',
  parameters: {
    type: 'object',
    properties: {
      device_id: { type: 'string', description: 'Registered device id.' },
      timeout: { type: 'number', minimum: 1, maximum: 180, description: 'Seconds to wait (default 45).' },
    },
    required: ['device_id'],
    additionalProperties: false,
  },
  output: OBJECT_OUTPUT,
  timeoutMs: 190000,
  async execute(args, exec) {
    const deviceId = String(args?.device_id || '').trim()
    if (!deviceId) throw new Error('device_id is required')
    const requested = Math.max(1, Math.min(180, Number(args?.timeout) || 45))
    return runDeviceCapability(deviceId, 'diag.logs', requested, exec?.signal)
  },
}

const SESSION_CONTEXT_TOOL = {
  name: 'retro_session_context',
  description:
    'Read the current conversation summary and latest state snapshot for one paired retro device, so the desktop DSH chat can take over troubleshooting seamlessly. Host-side only; no device task is created.',
  parameters: {
    type: 'object',
    properties: {
      device_id: { type: 'string', description: 'Registered device id.' },
      session_id: { type: 'string', description: 'Optional exact session id; defaults to the active session.' },
    },
    required: ['device_id'],
    additionalProperties: false,
  },
  output: OBJECT_OUTPUT,
  timeoutMs: 60000,
  async execute(args) {
    const deviceId = String(args?.device_id || '').trim()
    if (!deviceId) throw new Error('device_id is required')
    await ensureDaemon()
    const device = await lookupDevice(deviceId)
    if (!device) throw new Error(`unknown device: ${deviceId}`)
    const requested = typeof args?.session_id === 'string' ? args.session_id.trim() : ''
    let sessionId = requested
    let sessions = []
    try {
      const payload = await ipc('GET', `/ipc/sessions?device_id=${encodeURIComponent(deviceId)}`)
      sessions = Array.isArray(payload.sessions) ? payload.sessions : []
    } catch {
      sessions = []
    }
    if (!sessionId) {
      const active = sessions.find((session) => session.is_active)
      sessionId = active?.session_id || sessions[0]?.session_id || ''
    }
    let session = null
    if (sessionId) {
      try {
        const payload = await ipc('GET', `/ipc/sessions/${encodeURIComponent(sessionId)}`)
        session = payload.session || null
      } catch {
        session = null
      }
    }
    const messages = Array.isArray(session?.messages) ? session.messages.slice(-20) : []
    const tasks = await ipc('GET', `/ipc/tasks?device_id=${encodeURIComponent(deviceId)}`)
    const recentTasks = (tasks.tasks || []).slice(-10).map((task) => ({
      task_id: task.task_id,
      kind: task.kind,
      status: task.status,
      error: task.error,
      updated_at: task.updated_at,
    }))
    return {
      device: {
        device_id: device.device_id,
        name: device.name,
        os: device.os,
        generation: device.generation,
        os_tier: deviceOsTier(device),
        online: isOnline(device),
        last_seen: device.last_seen,
        caps: device.caps,
        push_limit_bytes: devicePushLimit(device),
      },
      session: session
        ? {
            session_id: session.session_id,
            title: session.title,
            turn_count: session.turn_count,
            updated_at: session.updated_at,
            messages: messages.map((item) => ({
              role: item.role,
              at: item.at,
              text: String(item.text || '').slice(0, 1200),
              tools: item.tools,
              tool_details: item.tool_details,
            })),
          }
        : null,
      sessions: sessions.slice(0, 10),
      recent_tasks: recentTasks,
    }
  },
}

const BRIDGE_TOOLS = [
  STATUS_TOOL, EXEC_TOOL, PUSH_TOOL, DOWNLOAD_TOOL,
  PROCESSES_TOOL, DIAGNOSE_TOOL, SESSION_CONTEXT_TOOL,
]

function isBlockedDownloadHost(hostname) {
  const bare = hostname.startsWith('[') && hostname.endsWith(']') ? hostname.slice(1, -1) : hostname
  const host = bare.toLowerCase()
  if (host === 'localhost' || host.endsWith('.localhost')) return true
  if (host.includes(':')) {
    if (host === '::' || host === '::1') return true
    // IPv4-mapped and IPv4-compatible IPv6 forms can otherwise smuggle a
    // loopback/private address past the IPv4 checks.
    if (host.startsWith('::ffff:')) return true
    if (host.startsWith('fe80:') || host.startsWith('fc') || host.startsWith('fd')) return true
    return false
  }
  const match = /^(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}$/.exec(host)
  if (!match) return false
  const a = Number(match[1])
  const b = Number(match[2])
  return a === 0 || a === 10 || a === 127
    || (a === 169 && b === 254)
    || (a === 172 && b >= 16 && b <= 31)
    || (a === 192 && b === 168)
    || (a === 100 && b >= 64 && b <= 127)
}

function parseDownloadUrl(raw) {
  let url
  try {
    url = new URL(String(raw || '').trim())
  } catch {
    throw new Error('url must be an absolute http(s) URL')
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    throw new Error('url must use http:// or https://')
  }
  if (url.username || url.password) throw new Error('url must not contain credentials')
  if (isBlockedDownloadHost(url.hostname)) {
    throw new Error('url host must be public (loopback, private, and link-local hosts are blocked)')
  }
  return url
}

async function downloadBuffer(url, signal, maxBytes = MAX_PUSH_BYTES, timeoutMs = 30000) {
  const limit = Number.isFinite(maxBytes) ? maxBytes : MAX_PUSH_BYTES
  const timeoutBudget = Number.isFinite(timeoutMs) && timeoutMs > 0 ? timeoutMs : 30000
  if (typeof fetch !== 'function') throw new Error('this DSH runtime has no fetch() for downloads')
  const abort = AbortSignal.timeout(timeoutBudget)
  const combined = typeof AbortSignal.any === 'function' && signal
    ? AbortSignal.any([signal, abort])
    : abort
  // Follow redirects manually so a public URL cannot bounce to loopback or a
  // private address after the initial validation.
  let current = url
  let response
  for (let redirects = 0; redirects <= 3; redirects += 1) {
    response = await fetch(current, {
      redirect: 'manual',
      signal: combined,
      headers: { 'User-Agent': 'DSH98-Bridge/1.2' },
    })
    if (response.status < 300 || response.status >= 400) break
    const location = response.headers.get('location')
    try {
      await response.body?.cancel()
    } catch {
      /* redirect bodies are irrelevant */
    }
    if (!location) throw new Error(`download redirect ${response.status} has no Location`)
    let next
    try {
      next = new URL(location, current)
    } catch {
      throw new Error('download redirect is not a valid URL')
    }
    current = parseDownloadUrl(next.toString())
    if (redirects === 3) throw new Error('download exceeded the redirect limit')
  }
  if (!response.ok) throw new Error(`download failed with HTTP ${response.status}`)
  const declared = Number(response.headers.get('content-length') || 0)
  if (Number.isFinite(declared) && declared > limit) {
    throw new Error(`remote file is ${declared} bytes; maximum is ${limit} bytes`)
  }
  const chunks = []
  let size = 0
  if (response.body) {
    for await (const chunk of response.body) {
      size += chunk.length
      if (size > limit) {
        throw new Error(`remote file exceeds the ${limit}-byte push limit`)
      }
      chunks.push(Buffer.from(chunk))
    }
  } else {
    const buffer = Buffer.from(await response.arrayBuffer())
    size = buffer.length
    if (size > limit) {
      throw new Error(`remote file exceeds the ${limit}-byte push limit`)
    }
    chunks.push(buffer)
  }
  if (size === 0) throw new Error('remote file is empty')
  return Buffer.concat(chunks, size)
}

function buildChatSystemPrompt(deviceId, deviceSnapshot, context = {}) {
  const snapshot = deviceSnapshot && typeof deviceSnapshot === 'object' && !Array.isArray(deviceSnapshot)
    ? JSON.stringify(deviceSnapshot, null, 2)
    : ''
  const osTier = context.osTier === 'nt5' ? 'nt5' : 'win9x'
  const pushLimit = Number(context.pushLimit || MAX_PUSH_BYTES)
  const tierLabel = osTier === 'nt5' ? 'Win2K/XP 增强模式 (nt5)' : 'Win98/9x 保底模式 (win9x)'
  const limitText = limitLabel(pushLimit)
  const lines = [
    '你是运行在台式机 DeepSeek Harness 上的 DSH-98 Bridge 助手。',
    '你正在通过 DSH-98 Bridge 与一台已配对的 Windows 98/XP 老设备对话。',
    `当前设备 device_id：${deviceId || '（本次请求未提供）'}`,
    `当前设备运行模式：${tierLabel}；单文件推送上限：${limitText}（${pushLimit} 字节）。`,
    '',
    '你可以直接调用以下工具，不要回答“我无法操作你的电脑”：',
    '- retro_status：查看已配对设备、在线状态和任务。',
    '- retro_exec：执行受审核的诊断/只读能力（sys.info、diag.snapshot、fs.list、fs.read、proc.list、diag.logs），不能执行任意 shell 命令，也不要用 chat 操作（会递归回到本对话）。',
    `- retro_push_file：把台式机上已存在的文件或文件夹推送到该设备 inbox\\ 沙盒（当前设备上限 ${limitText}；文件夹会自动打包为 .zip）。`,
    `- retro_download_to_device：从公开 http(s) 地址下载文件到台式机临时目录，再推送到该设备 inbox\\（当前设备上限 ${limitText}）。`,
    '- retro_processes：只读列出设备进程名、PID 与主窗口标题，用于排查闪退或卡死。',
    '- retro_diagnose：只读采集排障日志（Win2K/XP 事件日志 + IP/网关/DNS；Win98 BOOTLOG/FAULTLOG + 仅本机 IP，不调用 ipconfig）。',
    '- retro_session_context：读取该设备当前对话摘要与最新状态快照（宿主侧工具，不发设备任务）。',
    '',
    '规则：',
    '1. 用户询问设备状态、磁盘或文件时，优先使用随消息附带的设备快照；需要在线状态时调用 retro_status；不要对当前设备调用 retro_exec、retro_processes 或 retro_diagnose。',
    `2. 用户要求下载或推送文件时，用 retro_download_to_device 或 retro_push_file；当前设备正在等待本条回复，工具会立即返回 queued=true，任务在本条回复后由设备执行。告知用户已排队、稍后检查 inbox，不要说已送达。超过 ${limitText} 的文件必须明确拒绝并说明原因。`,
    '3. 文件只能进入 inbox\\，严禁写入桌面、系统目录或覆盖系统文件；严禁在设备上静默运行安装程序或脚本，必须让用户自行确认后运行。',
    '4. 不得泄露 device token、IPC secret 或台式机上的敏感路径。',
    '5. 用简体中文回答，简洁直接；设备聊天窗口较窄，避免 Markdown 表格和超长代码块。',
    '6. 目标设备是 Windows 98/XP 纯文本终端：请用空行分段，需要列举时用“1.”“2.”数字序号或“- ”短横线；避免 Markdown 表格、代码围栏和密集的星号/反引号标记，换行会原样保留。',
    '7. 工具结果里的 verified/queued/timed_out 是权威状态：只有 verified=true 才能说“已送达”；queued=true 表示已排队到本条回复之后执行，让用户稍后检查 inbox。',
    '8. 强制：执行完任何文件推送或下载工具（retro_push_file、retro_download_to_device）后，最终回复必须用简短中文总结已入队或已送达的文件名、字节数与用途，例如“已排队推送 tools.zip（1.2 MB）到 inbox，用于安装驱动”。严禁留空或只回复“完成”直接结束。',
    '',
    snapshot
      ? '设备随本条聊天请求附带的即时快照（权威数据，直接用于回答系统信息问题）：\n' + snapshot
      : '设备未附带系统快照（可能是旧客户端）；系统信息可能不完整。',
    '',
    '重要：设备正在阻塞等待本条聊天回复，无法同时轮询任务。不要针对当前设备调用 retro_exec、retro_processes 或 retro_diagnose；'
      + '文件推送会自动排队并在回复后执行。',
  ]
  return lines.join('\n')
}

function textBlocks(text) {
  return text ? [{ type: 'text', text }] : []
}

function boundedJson(value, maxChars) {
  let text
  try {
    text = JSON.stringify(value, null, 2)
  } catch {
    text = String(value)
  }
  if (typeof text !== 'string') text = String(value)
  if (text.length > maxChars) return `${text.slice(0, maxChars)}\n…（结果已截断，共 ${text.length} 字符）`
  return text
}

async function executeBridgeTool(name, args, exec, remainingMs) {
  const tool = BRIDGE_TOOLS.find((candidate) => candidate.name === name)
  if (!tool) throw new Error(`unknown tool: ${name}`)
  if (name === 'retro_exec' && String(args.operation || '') === 'chat') {
    throw new Error('retro_exec chat is not allowed from the chat bridge (it would recurse)')
  }
  if (name === 'retro_exec' && Number.isFinite(remainingMs)) {
    // A device operation must not outlive the /chat request that asked for it:
    // cap the model-requested timeout by the remaining chat budget.
    const requested = Math.max(1, Math.min(120, Number(args.timeout) || 15))
    const affordable = Math.max(1, Math.floor((remainingMs - 2000) / 1000))
    return tool.execute({ ...args, timeout: Math.min(requested, affordable, 30) }, exec)
  }
  return tool.execute(args, exec)
}

async function streamChatTurn(llm, { provider, model, reasoningEffort, system, messages, tools, timeoutMs }) {
  const textByIndex = new Map()
  const deltaIndexes = new Set()
  const toolByIndex = new Map()
  let finish = 'stop'
  const callOptions = {
    provider,
    model,
    system,
    messages: [...messages],
    tools,
    maxTokens: 4096,
    signal: AbortSignal.timeout(Math.max(1000, timeoutMs)),
  }
  if (reasoningEffort) callOptions.reasoningEffort = reasoningEffort
  for await (const chunk of llm.stream(callOptions)) {
    if (chunk.type === 'text-delta') {
      deltaIndexes.add(chunk.index)
      textByIndex.set(chunk.index, (textByIndex.get(chunk.index) || '') + chunk.text)
    } else if (chunk.type === 'tool-call-delta') {
      const previous = toolByIndex.get(chunk.index) || { id: chunk.id, name: '', arguments: '' }
      if (chunk.id) previous.id = chunk.id
      if (chunk.name) previous.name = chunk.name
      previous.arguments += chunk.argumentsDelta
      toolByIndex.set(chunk.index, previous)
    } else if (chunk.type === 'block-end') {
      if (chunk.block.type === 'text' && !deltaIndexes.has(chunk.index)) {
        textByIndex.set(chunk.index, chunk.block.text)
      } else if (chunk.block.type === 'tool-call') {
        toolByIndex.set(chunk.index, {
          id: chunk.block.id,
          name: chunk.block.name,
          arguments: chunk.block.arguments,
        })
      }
    } else if (chunk.type === 'finish') {
      const kind = chunk.reason?.kind
      if (kind === 'error' || kind === 'aborted') {
        const failure = chunk.reason.failure || {}
        throw Object.assign(new Error(failure.message || 'model request failed'), {
          code: failure.code || 'LLM_FAILED',
        })
      }
      finish = kind || 'stop'
    }
  }
  return {
    text: [...textByIndex.values()].join(''),
    finish,
    toolCalls: [...toolByIndex.values()].filter((call) => call.name && call.id),
  }
}

export function historyMessages(history, selection) {
  const source = Array.isArray(history) ? history : []
  const items = []
  for (const item of source) {
    if (!item || typeof item !== 'object') continue
    const role = item.role === 'assistant' ? 'assistant' : (item.role === 'user' ? 'user' : '')
    if (!role) continue
    const text = String(item.text || '').trim()
    if (!text) continue
    items.push({ role, text })
  }
  // Build complete (user, assistant) pairs.  An orphaned assistant message or
  // a user message without a reply is dropped, so the window can only ever
  // start with `user` and strictly alternate.
  const turns = []
  let index = 0
  while (index < items.length) {
    if (items[index].role === 'user'
      && index + 1 < items.length && items[index + 1].role === 'assistant') {
      turns.push([items[index], items[index + 1]])
      index += 2
      continue
    }
    index += 1
  }
  const selected = []
  let chars = 0
  for (let turnIndex = turns.length - 1; turnIndex >= 0 && selected.length < 10; turnIndex -= 1) {
    const [user, assistant] = turns[turnIndex]
    const pairChars = user.text.length + assistant.text.length
    if (chars + pairChars > 16000) break
    selected.push([user, assistant])
    chars += pairChars
  }
  selected.reverse()
  const messages = []
  for (const [user, assistant] of selected) {
    messages.push({
      id: crypto.randomUUID(),
      role: 'user',
      source: { kind: 'user' },
      content: textBlocks(user.text),
    })
    messages.push({
      id: crypto.randomUUID(),
      role: 'assistant',
      source: { kind: 'model', provider: selection.provider, model: selection.model },
      content: textBlocks(assistant.text),
    })
  }
  return messages
}

function makeToolDetail(name, args, value, error) {
  const safeArgs = {}
  const parsed = args && typeof args === 'object' ? args : {}
  for (const key of ['filename', 'remote_name', 'name', 'bytes', 'size', 'device_id', 'url']) {
    if (parsed[key] !== undefined) safeArgs[key] = parsed[key]
  }
  if (error) {
    return { name, args: safeArgs, result: { status: 'ERROR', summary: String(error).slice(0, 200) } }
  }
  const result = {}
  if (value && typeof value === 'object') {
    const file = value.file && typeof value.file === 'object' ? value.file : {}
    if (value.status !== undefined) result.status = value.status
    if (value.queued !== undefined) result.queued = value.queued
    if (value.verified !== undefined) result.verified = value.verified
    if (value.task_id !== undefined) result.task_id = value.task_id
    if (file.name !== undefined) result.filename = file.name
    if (file.size !== undefined) result.bytes = file.size
  }
  return { name, args: safeArgs, result }
}

function forcedToolReply(details) {
  const files = (details || []).filter((item) => item?.result?.filename)
  if (!files.length) return '工具操作已执行，但模型未返回文字说明；请查看设备任务记录。'
  return files.slice(0, 3).map((item) => {
    const filename = item.result.filename
    const bytes = Number(item.result.bytes || 0)
    const state = item.result.queued ? '已排队推送' : (item.result.verified ? '已送达' : '已处理')
    return `${state} ${filename}（${bytes} 字节）到设备 inbox。`
  }).join('\n')
}

async function runChatLoop(ctx, llm, selection, text, deviceId, deviceSnapshot, history, context = {}) {
  const system = buildChatSystemPrompt(deviceId, deviceSnapshot, context)
  const tools = BRIDGE_TOOLS.map((tool) => ({
    name: tool.name,
    description: tool.name === 'retro_push_file' || tool.name === 'retro_download_to_device'
      ? tool.description.replace(/max 2 MiB on win9x, 25 MiB on nt5\/Win2K-XP/g,
        `max ${limitLabel(Number(context.pushLimit || MAX_PUSH_BYTES))} for this device`)
      : tool.description,
    parameters: tool.parameters,
  }))
  // Previous turns are plain user/assistant text supplied by the daemon.  They
  // deliberately carry no device snapshot: only the newest request gets the
  // live snapshot (through the system prompt), so old snapshots cannot mislead
  // the model or inflate the request.
  const previous = historyMessages(history, selection)
  const messages = [...previous, {
    id: crypto.randomUUID(),
    role: 'user',
    source: { kind: 'user' },
    content: textBlocks(text),
  }]
  const deadline = Date.now() + 100000
  let reply = ''
  let executedTools = false
  const usedTools = new Set()
  const toolDetails = []
  for (let round = 0; round < 4; round += 1) {
    const remaining = deadline - Date.now()
    if (remaining < 2000) break
    const turn = await streamChatTurn(llm, {
      provider: selection.provider,
      model: selection.model,
      reasoningEffort: selection.reasoningEffort,
      system,
      messages,
      tools,
      timeoutMs: Math.min(80000, remaining),
    })
    if (turn.text.trim()) {
      reply = reply ? `${reply}\n${turn.text.trim()}` : turn.text.trim()
    }
    if (turn.finish !== 'tool-calls' || turn.toolCalls.length === 0) break
    messages.push({
      id: crypto.randomUUID(),
      role: 'assistant',
      source: { kind: 'model', provider: selection.provider, model: selection.model },
      content: [...textBlocks(turn.text.trim() ? turn.text : ''), ...turn.toolCalls.map((call) => ({
        type: 'tool-call',
        id: call.id,
        name: call.name,
        arguments: call.arguments,
      }))],
    })
    for (const call of turn.toolCalls) {
      executedTools = true
      usedTools.add(call.name)
      let resultText
      let isError = false
      try {
        const parsed = call.arguments ? JSON.parse(call.arguments) : {}
        if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
          throw new Error('tool arguments must be a JSON object')
        }
        const targetId = String(parsed.device_id || '').trim()
        const sameDevice = Boolean(deviceId && targetId === deviceId)
        if (sameDevice && (call.name === 'retro_exec'
          || call.name === 'retro_processes' || call.name === 'retro_diagnose')) {
          throw new Error('设备正在等待本条聊天回复，无法同时执行需要设备轮询的诊断任务；'
            + '请直接使用随消息附带的设备快照和 retro_status 回答。')
        }
        const remainingForTool = deadline - Date.now()
        const value = await executeBridgeTool(call.name, parsed, {
          signal: AbortSignal.timeout(Math.max(1000, remainingForTool)),
          // File delivery for the chatting device is queued; the device will
          // poll it immediately after this reply, avoiding a polling deadlock.
          queueOnly: sameDevice
            && (call.name === 'retro_push_file' || call.name === 'retro_download_to_device'),
        }, remainingForTool)
        resultText = boundedJson(value, 8000)
        toolDetails.push(makeToolDetail(call.name, parsed, value))
      } catch (error) {
        isError = true
        resultText = `TOOL_ERROR: ${error.message || error}`
        try {
          toolDetails.push(makeToolDetail(call.name, JSON.parse(call.arguments || '{}'), null,
            error.message || error))
        } catch {
          toolDetails.push(makeToolDetail(call.name, {}, null, error.message || error))
        }
        logError(ctx, `chat tool ${call.name} failed: ${error.message || error}`)
      }
      messages.push({
        id: crypto.randomUUID(),
        role: 'tool',
        source: { kind: 'tool', callId: call.id },
        toolCallId: call.id,
        isError,
        content: textBlocks(resultText),
      })
    }
  }
  if (!reply.trim()) {
    if (!executedTools) throw Object.assign(new Error('model returned an empty reply'), { code: 'EMPTY_REPLY' })
    // Mandatory post-tool summary: never end a tool turn with an empty reply.
    reply = forcedToolReply(toolDetails)
  }
  return {
    reply,
    provider: selection.provider,
    model: selection.model,
    tools: [...usedTools],
    tool_details: toolDetails,
  }
}

function startChatBridge(ctx) {
  const token = crypto.randomBytes(24).toString('hex')
  let descriptorWritten = token
  const server = http.createServer((request, response) => {
    const reply = (status, payload) => {
      const body = Buffer.from(JSON.stringify(payload), 'utf8')
      response.writeHead(status, {
        'Content-Type': 'application/json; charset=utf-8',
        'Content-Length': String(body.length),
        Connection: 'close',
      })
      response.end(body)
    }
    if (request.method !== 'POST' || request.url !== '/chat') {
      reply(404, { ok: false, error: 'NOT_FOUND' })
      return
    }
    if (String(request.headers['x-bridge-token'] || '') !== token) {
      reply(401, { ok: false, error: 'UNAUTHORIZED' })
      return
    }
    const chunks = []
    let size = 0
    request.on('data', (chunk) => {
      size += chunk.length
      if (size > 262144) {
        request.destroy()
        return
      }
      chunks.push(chunk)
    })
    request.on('end', () => {
      if (size > 262144) {
        reply(413, { ok: false, error: 'TEXT_TOO_LARGE' })
        return
      }
      let payload
      try {
        payload = JSON.parse(Buffer.concat(chunks).toString('utf8'))
      } catch {
        reply(400, { ok: false, error: 'JSON_INVALID' })
        return
      }
      const text = String(payload?.text || '').trim()
      if (!text) {
        reply(400, { ok: false, error: 'TEXT_REQUIRED' })
        return
      }
      const deviceId = typeof payload?.device_id === 'string' ? payload.device_id.trim() : ''
      const deviceSnapshot = payload?.device_snapshot && typeof payload.device_snapshot === 'object'
        && !Array.isArray(payload.device_snapshot)
        ? payload.device_snapshot
        : undefined
      const history = Array.isArray(payload?.history) ? payload.history : []
      generateReply(ctx, text, { deviceId, deviceSnapshot, history }).then(
        (result) => reply(200, {
          ok: true,
          reply: result.reply,
          provider: result.provider,
          model: result.model,
          tools: result.tools || [],
          tool_details: result.tool_details || [],
        }),
        (error) => {
          logError(ctx, `chat bridge failed: ${error.code || ''} ${error.message}`)
          reply(503, { ok: false, error: error.code || 'LLM_FAILED', message: String(error.message || error) })
        },
      )
    })
    request.on('error', () => {
      /* client disconnected */
    })
  })
  server.on('error', (error) => logError(ctx, `chat bridge server error: ${error.message}`))
  server.listen(0, '127.0.0.1', () => {
    const address = server.address()
    const port = typeof address === 'object' && address ? address.port : 0
    if (!port) {
      logError(ctx, 'chat bridge did not obtain a port')
      return
    }
    const descriptor = {
      version: 1,
      url: `http://127.0.0.1:${port}/chat`,
      token,
      pid: process.pid,
      updated_at: new Date().toISOString(),
      backend: 'dsh-native',
    }
    try {
      fs.mkdirSync(DATA_DIR, { recursive: true })
      fs.writeFileSync(BRIDGE_FILE, JSON.stringify(descriptor, null, 2), { mode: 0o600 })
      fs.chmodSync(BRIDGE_FILE, 0o600)
      descriptorWritten = token
      log(ctx, `chat bridge listening on 127.0.0.1:${port}`)
    } catch (error) {
      logError(ctx, `cannot write chat bridge descriptor: ${error.message}`)
    }
  })
  return {
    close() {
      try {
        server.close()
      } catch {
        /* ignore */
      }
      try {
        const existing = readJson(BRIDGE_FILE)
        if (existing?.token === descriptorWritten) fs.unlinkSync(BRIDGE_FILE)
      } catch {
        /* ignore */
      }
    },
  }
}

function spawnGui(ctx) {
  const script = path.join(REPO_ROOT, 'dsh98_plugin', 'plugin_gui.py')
  if (!fs.existsSync(script)) throw new Error(`management GUI not found at ${script}`)
  const child = spawn(
    PYTHON,
    [script, '--data-dir', DATA_DIR],
    {
      cwd: REPO_ROOT,
      env: { ...process.env, PYTHONPATH: REPO_ROOT, PYTHONIOENCODING: 'utf-8' },
      detached: true,
      stdio: 'ignore',
      windowsHide: true,
    },
  )
  child.on('error', (error) => logError(ctx, `management GUI spawn failed: ${error.message}`))
  child.unref()
}

function jsonResponse(response, status, payload) {
  const body = Buffer.from(JSON.stringify(payload), 'utf8')
  response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': String(body.length),
    'Cache-Control': 'no-store',
  })
  response.end(body)
}

function isLoopback(request) {
  const address = String(request.socket?.remoteAddress || '')
  return address === '127.0.0.1' || address === '::1' || address === '::ffff:127.0.0.1'
}

/**
 * Browser routes backing the sidebar entry. They are same-origin, loopback
 * only, and never expose device tokens or the IPC secret.
 */
function registerWebRoutes(ctx) {
  const web = ctx.get('webServer')
  if (!web) {
    logError(ctx, 'webServer service unavailable; the sidebar entry cannot reach the Host')
    return () => {}
  }
  const disposers = []
  disposers.push(web.register({
    kind: 'exact',
    path: '/dsh98/open-gui',
    handler: async (request, response) => {
      if (request.method !== 'POST') {
        jsonResponse(response, 405, { ok: false, error: 'METHOD_NOT_ALLOWED' })
        return
      }
      if (!isLoopback(request)) {
        jsonResponse(response, 403, { ok: false, error: 'LOOPBACK_ONLY' })
        return
      }
      try {
        spawnGui(ctx)
        jsonResponse(response, 200, { ok: true, action: 'opened' })
      } catch (error) {
        logError(ctx, `open-gui failed: ${error.message}`)
        jsonResponse(response, 500, { ok: false, error: String(error.message || error) })
      }
    },
  }))
  disposers.push(web.register({
    kind: 'exact',
    path: '/dsh98/status',
    handler: async (request, response) => {
      if (request.method !== 'GET') {
        jsonResponse(response, 405, { ok: false, error: 'METHOD_NOT_ALLOWED' })
        return
      }
      if (!isLoopback(request)) {
        jsonResponse(response, 403, { ok: false, error: 'LOOPBACK_ONLY' })
        return
      }
      try {
        await ensureDaemon()
        const [status, devices] = await Promise.all([
          ipc('GET', '/ipc/status'),
          ipc('GET', '/ipc/devices'),
        ])
        jsonResponse(response, 200, {
          ok: true,
          daemon: { pid: status.pid, http_port: status.http_port, udp_port: status.udp_port, uptime: status.uptime },
          devices: (devices.devices || []).map((device) => ({
            device_id: device.device_id,
            name: device.name,
            os: device.os,
            generation: device.generation,
            online: isOnline(device),
            last_seen: device.last_seen,
            revoked_at: device.revoked_at,
          })),
        })
      } catch (error) {
        jsonResponse(response, 503, { ok: false, error: String(error.message || error) })
      }
    },
  }))
  return () => {
    for (const dispose of disposers) {
      try {
        dispose()
      } catch {
        /* ignore */
      }
    }
  }
}

async function commandStatusText() {
  await ensureDaemon()
  const devices = await ipc('GET', '/ipc/devices')
  const status = await ipc('GET', '/ipc/status')
  const lines = (devices.devices || []).map((device) =>
    `- ${device.name} (${device.device_id}) ${device.generation} ${isOnline(device) ? '在线' : '离线'} caps=${(device.caps || []).join(',')}`)
  return [
    `DSH-98 daemon pid=${status.pid} http=${status.http_port} udp=${status.udp_port} uptime=${Math.round(status.uptime)}s`,
    lines.length ? `设备：\n${lines.join('\n')}` : '暂无已配对设备。',
    '使用 /dsh98 gui 打开管理界面，/dsh98 code 生成配对码。',
  ].join('\n')
}

async function resolveDeviceId(raw) {
  const explicit = String(raw || '').trim()
  if (explicit) return explicit
  const devices = (await ipc('GET', '/ipc/devices')).devices || []
  const alive = devices.filter((device) => !device.revoked_at)
  if (alive.length === 1) return alive[0].device_id
  if (alive.length === 0) throw new Error('暂无已配对设备，请先用 /dsh98 code 生成配对码')
  throw new Error(`存在多台设备，请指定 device_id：${alive.map((device) => device.device_id).join(', ')}`)
}

async function commandNewSession(raw) {
  await ensureDaemon()
  const deviceId = await resolveDeviceId(raw)
  const created = await ipc('POST', '/ipc/sessions', {
    json: { device_id: deviceId, action: 'new' },
  })
  const title = created?.session?.title || '新对话'
  return `已为设备 ${deviceId} 开启新对话：${created.session_id}（标题：${title}）。`
}

async function commandSessions(raw) {
  await ensureDaemon()
  const explicit = String(raw || '').trim()
  const query = explicit ? `?device_id=${encodeURIComponent(explicit)}` : ''
  const payload = await ipc('GET', `/ipc/sessions${query}`)
  const sessions = payload.sessions || []
  if (!sessions.length) {
    return explicit ? `设备 ${explicit} 暂无会话归档。` : '暂无会话归档。'
  }
  const lines = sessions.slice(0, 15).map((session) => {
    const active = session.is_active ? '[活跃] ' : ''
    const archived = session.archived ? ' [归档]' : ''
    return `- ${active}${session.title} (${session.session_id}) 轮数=${session.turn_count} 更新=${session.updated_at}${archived}`
  })
  const scope = explicit ? `设备 ${explicit}` : '全部设备'
  return [
    `${scope} 近期会话（${sessions.length} 条，最多显示 15 条）：`,
    ...lines,
    '使用 /dsh98 new <device_id> 开启新对话；管理界面「对话工作区」可切换、重命名、导出。',
  ].join('\n')
}

export function apply(ctx) {
  log(ctx, `loaded (repo=${REPO_ROOT}, data=${DATA_DIR})`)
  ensureDaemon(ctx).catch((error) => logError(ctx, `autostart failed: ${error.message}`))

  ctx.effect(() => ctx.tools.register(STATUS_TOOL))
  ctx.effect(() => ctx.tools.register(EXEC_TOOL))
  ctx.effect(() => ctx.tools.register(PUSH_TOOL))
  ctx.effect(() => ctx.tools.register(PROCESSES_TOOL))
  ctx.effect(() => ctx.tools.register(DIAGNOSE_TOOL))
  ctx.effect(() => ctx.tools.register(SESSION_CONTEXT_TOOL))

  ctx.effect(() => ctx.commands.register({
    name: 'dsh98',
    description: '管理 DSH-98 复古桥：status 查看状态，code 生成配对码，gui 打开管理界面，new 开启新对话，sessions 查看会话归档。',
    input: { hint: 'status | code | gui | new [device_id] | sessions [device_id]' },
    async handler(invocation) {
      const raw = String(invocation.rawInput || '').trim()
      const tokens = raw.split(/\s+/)
      const verb = (tokens[0] || '').toLowerCase()
      const rest = tokens.slice(1).join(' ').trim()
      try {
        if (verb === '' || verb === 'gui' || verb === 'ui') {
          spawnGui(ctx)
          return { kind: 'success', text: '已启动 DSH-98 管理界面。' }
        }
        if (verb === 'status') {
          return { kind: 'success', text: await commandStatusText() }
        }
        if (verb === 'code') {
          await ensureDaemon(ctx)
          const pairing = await ipc('POST', '/ipc/pairing/new', { json: {} })
          return {
            kind: 'success',
            text: `配对码：${pairing.code}（有效至 ${pairing.expires_at}）。请在 Win98/XP 客户端输入。`,
          }
        }
        if (verb === 'new') {
          return { kind: 'success', text: await commandNewSession(rest) }
        }
        if (verb === 'sessions' || verb === 'list') {
          return { kind: 'success', text: await commandSessions(rest) }
        }
        return {
          kind: 'error',
          text: '用法：/dsh98 [status|code|gui|new [device_id]|sessions [device_id]]',
        }
      } catch (error) {
        return { kind: 'error', text: `DSH-98 操作失败：${error.message}` }
      }
    },
  }))

  ctx.effect(() => {
    const bridge = startChatBridge(ctx)
    return () => bridge.close()
  })

  // The web carrier is usually activated after this plugin at a cold start.
  // Wait for it (do not treat a not-yet-mounted service as "unavailable"),
  // otherwise the sidebar route stays unregistered until the next restart.
  ctx.inject(['webServer'], (webCtx) => {
    webCtx.effect(() => registerWebRoutes(webCtx))
  })
}
