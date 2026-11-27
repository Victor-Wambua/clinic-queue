// Builds demo/dist: the page, the self-hosted Pyodide runtime and the Python files it runs.
// The repository's own rule files are copied, not edited: they are what the demo executes.
import { createHash } from "node:crypto";
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "..");
const dist = join(here, "dist");
const pyodideDir = join(here, "node_modules", "pyodide");

if (!existsSync(pyodideDir)) {
  console.error("Run `npm ci` in demo/ first (it installs the pinned Pyodide runtime).");
  process.exit(1);
}

rmSync(dist, { recursive: true, force: true });
mkdirSync(dist, { recursive: true });

// 1. The page.
for (const f of ["index.html", "styles.css", "app.js", "worker.js"]) {
  cpSync(join(here, "src", f), join(dist, f));
}
cpSync(join(root, "clinic", "static", "clinic", "favicon.svg"), join(dist, "favicon.svg"));

// 2. Pyodide runtime (CPython compiled to WebAssembly), served from the same origin.
mkdirSync(join(dist, "pyodide"));
for (const f of ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]) {
  cpSync(join(pyodideDir, f), join(dist, "pyodide", f));
}

// 3. Python: the repository's real rules (unmodified), the demo engine, and the Django stand-in.
const py = join(dist, "py");
mkdirSync(join(py, "clinic", "services"), { recursive: true });
cpSync(join(root, "clinic", "__init__.py"), join(py, "clinic", "__init__.py"));
cpSync(join(root, "clinic", "domain.py"), join(py, "clinic", "domain.py"));
cpSync(join(root, "clinic", "services", "__init__.py"), join(py, "clinic", "services", "__init__.py"));
cpSync(join(root, "clinic", "services", "estimator.py"), join(py, "clinic", "services", "estimator.py"));
cpSync(join(here, "py", "clinicdemo"), join(py, "clinicdemo"), { recursive: true, filter: (s) => !s.includes("__pycache__") });
cpSync(join(here, "py", "shim"), join(py, "shim"), { recursive: true, filter: (s) => !s.includes("__pycache__") });

// 4. Notices for what is bundled.
const notices = `Third-party software served with this demo

Pyodide ${JSON.parse(readFileSync(join(pyodideDir, "package.json"), "utf8")).version}
  Licence: Mozilla Public License 2.0. Source and licence text: https://github.com/pyodide/pyodide
  Files: pyodide/pyodide.mjs, pyodide/pyodide.asm.mjs, pyodide/pyodide.asm.wasm, pyodide/pyodide-lock.json (unmodified).

CPython standard library (pyodide/python_stdlib.zip)
  Licence: Python Software Foundation License. https://docs.python.org/3/license.html

ClinicQueue (this repository), MIT licence
  py/clinic/domain.py and py/clinic/services/estimator.py are copied unmodified from the project.
  https://github.com/Victor-Wambua/clinic-queue
`;
writeFileSync(join(dist, "NOTICES.txt"), notices);

// 5. Manifests: the Python files to load, and the offline cache list with a content hash.
function walk(dir) {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}
const pyFiles = walk(py).map((p) => relative(py, p).split("\\").join("/")).sort();
writeFileSync(join(py, "manifest.json"), JSON.stringify(pyFiles));

const files = walk(dist).map((p) => relative(dist, p).split("\\").join("/")).filter((f) => f !== "sw.js").sort();
const hash = createHash("sha256");
for (const f of files) hash.update(f).update(readFileSync(join(dist, f)));
const version = hash.digest("hex").slice(0, 12);
const sw = readFileSync(join(here, "src", "sw.js"), "utf8")
  .replace("__VERSION__", version)
  .replace("__FILES__", JSON.stringify(["./", ...files]));
writeFileSync(join(dist, "sw.js"), sw);

const total = [...files, "sw.js"].reduce((n, f) => n + statSync(join(dist, f)).size, 0);
console.log(`demo/dist built: ${files.length + 1} files, ${(total / 1048576).toFixed(1)} MB, cache ${version}`);
