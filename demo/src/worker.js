// Runs Pyodide (CPython in WebAssembly) off the main thread and answers one request at a time.
import { loadPyodide } from "./pyodide/pyodide.mjs";

let handle = null;

async function boot() {
  post({ type: "progress", text: "Loading the Python runtime" });
  const pyodide = await loadPyodide({ indexURL: new URL("./pyodide/", import.meta.url).href });
  post({ type: "progress", text: "Loading the queue rules" });
  const base = new URL("./py/", import.meta.url);
  const files = await (await fetch(new URL("manifest.json", base))).json();
  for (const file of files) {
    const text = await (await fetch(new URL(file, base))).text();
    const target = `/app/${file}`;
    pyodide.FS.mkdirTree(target.slice(0, target.lastIndexOf("/")));
    pyodide.FS.writeFile(target, text);
  }
  pyodide.runPython("import sys\nsys.path[:0] = ['/app', '/app/shim']");
  handle = pyodide.pyimport("clinicdemo.api").handle;
  post({ type: "ready" });
}

function post(message) {
  self.postMessage(message);
}

self.onmessage = (event) => {
  const { id, action, data, saved } = event.data;
  try {
    const reply = handle(JSON.stringify({ action, data, saved }));
    post({ type: "reply", id, reply });
  } catch (error) {
    post({ type: "reply", id, error: String(error && error.message ? error.message : error) });
  }
};

boot().catch((error) => post({ type: "fatal", error: String(error && error.message ? error.message : error) }));
