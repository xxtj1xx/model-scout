// Optional local Pi provider. Reads active port and discovered local models from Scout's endpoint.json.
import { closeSync, constants, fstatSync, openSync, readFileSync } from "node:fs"
import { homedir } from "node:os"
import { isAbsolute, join } from "node:path"

function localEndpoint(root: string) {
  const endpoint = JSON.parse(readFileSync(join(root, "endpoint.json"), "utf8"))
  const port = endpoint?.port
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error()
  return { endpoint, baseUrl: "http://127.0.0.1:" + port + "/v1" }
}

function statusToken(file: string) {
  if (!isAbsolute(file)) throw new Error()
  const fd = openSync(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
  try {
    const st = fstatSync(fd)
    if (!st.isFile() || st.size > 128 || st.nlink !== 1 || st.uid !== process.getuid?.() || (st.mode & 0o077)) throw new Error()
    const key = readFileSync(fd, "utf8").trim()
    if (!/^ms_cap_[a-f0-9]{48}$/.test(key)) throw new Error()
    return key
  } finally { closeSync(fd) }
}

// Model names and filenames are external input displayed in a terminal.
function label(value: unknown) {
  return typeof value === "string"
    ? value.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, " ").trim().slice(0, 160)
    : ""
}

export default function (pi: any) {
  const state = process.env.XDG_STATE_HOME
  const root = join(state && isAbsolute(state) ? state : join(homedir(), ".local/state"), "model-scout", "api")
  const scoped = process.env.MODEL_SCOUT_STATUS_TOKEN_FILE
  let endpoint: any, apiKey: string, baseUrl: string
  try {
    const local = localEndpoint(root)
    endpoint = local.endpoint
    baseUrl = local.baseUrl
    apiKey = scoped !== undefined ? statusToken(scoped) : readFileSync(join(root, "key"), "utf8").trim()
  } catch { return }
  if (scoped === undefined && !/^[0-9a-f]{64}$/.test(apiKey)) return
  const models: any[] = [{
    id: "auto", name: "Scout Auto", input: ["text"], reasoning: false,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: 8192, maxTokens: 2048
  }]
  if (Array.isArray(endpoint?.models)) {
    for (const m of endpoint.models) {
      if (typeof m?.id !== "string" || !m.id || m.id === "auto") continue
      models.push({
        id: m.id, name: label(m.name) || label(m.id),
        input: ["text"], reasoning: false,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
        contextWindow: Number.isInteger(m.ctx) && m.ctx >= 2048 ? m.ctx : 4096,
        maxTokens: 2048
      })
    }
  }
  pi.registerCommand?.("scout-status", {
    description: "Show local review status for a Scout project ID",
    handler: async (args: string, ctx: any) => {
      const id = args.trim()
      if (!/^[a-f0-9]{16}$/.test(id)) return ctx.ui.notify("Enter the project ID from Work → Review", "warning")
      try {
        const response = await fetch(localEndpoint(root).baseUrl + "/projects/" + id + "/status", {
          headers: { Authorization: "Bearer " + apiKey }, redirect: "error", signal: AbortSignal.timeout(5000)
        })
        if (!response.ok) throw new Error()
        const { project, tasks } = await response.json() as any
        if (project !== id || !Array.isArray(tasks)) throw new Error()
        ctx.ui.notify(tasks.slice(0, 8).map((t: any) =>
          [label(t.status), label(t.jobStatus), label(t.model), label(t.check), label(t.outcome),
           t.files.slice(0, 8).map(label).join(", "), label(t.next)].filter(Boolean).join(" · ")
        ).join("\n") || "No reviews", "info")
      } catch { ctx.ui.notify("Scout project unavailable", "warning") }
    }
  })
  // An explicitly scoped client never needs to read the master key or offer chat.
  if (scoped !== undefined) return
  pi.registerProvider("model-scout-api", {
    name: "Scout Local API", api: "openai-completions",
    baseUrl, apiKey, models
  })
}
