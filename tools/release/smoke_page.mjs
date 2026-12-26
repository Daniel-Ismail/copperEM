// Talks to CopperEM's window over WebView2's debugging port 9333 (smoke_msix.ps1 opens it). Node 22, no packages.
//
//   node smoke_page.mjs wait <text>       until the window shows the text
//   node smoke_page.mjs link              until the window (the small one for KiCad, or the status bar) shows that a KiCad link was tried (or its error)
//   node smoke_page.mjs invoke <command>  runs one of the app's own commands and prints its answer
const [what, argument] = process.argv.slice(2)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function evaluate(expression) {
  const pages = await (await fetch('http://127.0.0.1:9333/json/list')).json()
  const page = pages.find((p) => p.type === 'page')
  if (!page) throw new Error('no window yet')
  const ws = new WebSocket(page.webSocketDebuggerUrl)
  try {
    return await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('no answer from the window')), 20_000)
      const end = (f, v) => { clearTimeout(timer); f(v) }
      ws.onerror = () => end(reject, new Error('cannot connect to the window'))
      ws.onopen = () => ws.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression, awaitPromise: true, returnByValue: true } }))
      ws.onmessage = (m) => {
        const { id, result } = JSON.parse(m.data)
        if (id !== 1) return
        if (result?.exceptionDetails) end(reject, new Error(result.exceptionDetails.exception?.description ?? JSON.stringify(result.exceptionDetails)))
        else end(resolve, result?.result?.value)
      }
    })
  } finally { ws.close() }
}

if (what === 'invoke') {
  console.log(await evaluate(`window.__TAURI_INTERNALS__.invoke(${JSON.stringify(argument)}).then(JSON.stringify, (e) => { throw new Error(String(e)) })`))
} else {
  let last
  for (const end = Date.now() + 90_000; ; await sleep(1000)) {
    try {
      if (what === 'wait') { if ((last = await evaluate('document.body.innerText')).includes(argument)) break }
      else {
        // a link that cannot connect goes back to "off" with the reason as the field's tooltip
        const [text, reason] = await evaluate(`(e => [e.textContent, e.title])(document.querySelector('[data-field="kicad"]'))`)
        last = `${text} (${reason})`
        if (!/^(KiCad link: off|Not linked)/.test(text) || reason) { console.log(last); break }
      }
    } catch (e) { last = String(e) }
    if (Date.now() > end) { console.error(`${what} "${argument ?? ''}" timed out. Last seen:\n${last}`); process.exit(1) }
  }
}
process.exit(0)
