// Exercise the real Pi extension using temporary fixture keys and an in-memory transport.
import assert from "node:assert/strict"
import { chmodSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, unlinkSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import plugin from "../model-scout-api.ts"

const state = mkdtempSync(join(tmpdir(), "scout-pi-"))
const root = join(state, "model-scout", "api")
const scopeFile = join(state, "scope")
const master = "b".repeat(64)
const scoped = "ms_cap_" + "a".repeat(48)
const id = "0123456789abcdef"
const endpoint = port => writeFileSync(join(root, "endpoint.json"), JSON.stringify({port}))
let output, calls = 0, handler, provider
const ctx = {ui: {notify(text, level) {output = {text, level}}}}
function start() {
  handler = provider = undefined
  plugin({
    registerCommand(name, cmd) {
      assert.equal(name, "scout-status")
      handler = cmd.handler
    },
    registerProvider(name, value) {provider = value}
  })
}

try {
  process.env.XDG_STATE_HOME = state
  delete process.env.MODEL_SCOUT_STATUS_TOKEN_FILE
  mkdirSync(root, {recursive:true})
  endpoint(5001)
  writeFileSync(join(root, "key"), master)
  start()
  assert.equal(provider.baseUrl, "http://127.0.0.1:5001/v1")
  let request
  globalThis.fetch = async (url, options) => {
    calls++
    request = {url, ...options}
    return {
      ok:true,
      json:async()=>({project:id,tasks:[{status:"passed", files:["lib/calc.py"], model:"Quick\u001b[2J\nTest",
                                      check:"Python tests", next:"Review changes", approval:"private"}]})
    }
  }
  await handler("../wrong",ctx)
  assert.equal(calls,0)
  endpoint(5002)
  await handler(id,ctx)
  assert.equal(calls,1)
  assert.equal(request.url,"http://127.0.0.1:5002/v1/projects/"+id+"/status")
  assert.equal(request.redirect,"error")
  assert.equal(request.headers.Authorization,"Bearer "+master)
  assert.equal(output.level,"info")
  assert.match(output.text,/lib\/calc\.py.*Review changes/)
  assert.doesNotMatch(output.text,/private|\n|\u001b/)

  process.env.MODEL_SCOUT_STATUS_TOKEN_FILE = scopeFile
  start()
  assert.equal(handler,undefined) // never fall back to the master key
  unlinkSync(join(root, "key"))
  writeFileSync(scopeFile,scoped,{mode:0o600})
  start()
  assert.equal(provider,undefined)
  await handler(id,ctx)
  assert.equal(request.headers.Authorization,"Bearer "+scoped)
  globalThis.fetch = async()=>({ok:false})
  await handler(id,ctx)
  assert.equal(output.level,"warning")
  assert.ok(!output.text.includes(scoped))
  chmodSync(scopeFile,0o644)
  start()
  assert.equal(handler,undefined)
  chmodSync(scopeFile,0o600)
  symlinkSync(scopeFile,scopeFile+"-link")
  process.env.MODEL_SCOUT_STATUS_TOKEN_FILE=scopeFile+"-link"
  start()
  assert.equal(handler,undefined)
  console.log("Pi extension passed · ordinary provider, status-only client, API restart and invalid inputs")
} finally {
  rmSync(state,{recursive:true,force:true})
}
