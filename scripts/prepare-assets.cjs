/* Keep checked-in browser assets and licenses in sync with Yarn dependencies. */
const {
  copyFileSync,
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  readdirSync,
} = require("node:fs");
const path = require("node:path");
const { staticAssets } = require("../package.json");

const vendor = "openwisp_webshell/static/webshell/vendor";
const check = process.argv.includes("--check");
let stale = false;

for (const [destination, source] of Object.entries(staticAssets)) {
  const target = path.join(vendor, destination);
  const installed = path.join("node_modules", source);
  if (check) {
    if (
      !existsSync(installed) ||
      !existsSync(target) ||
      !lstatSync(target).isFile() ||
      !readFileSync(target).equals(readFileSync(installed))
    ) {
      console.error(`Missing or stale asset: ${target}`);
      stale = true;
    }
  } else {
    mkdirSync(path.dirname(target), { recursive: true });
    copyFileSync(installed, target);
  }
}

// Removed manifest entries must not leave obsolete libraries in distributions.
function checkExtraFiles(directory) {
  if (!existsSync(directory)) return;
  if (!lstatSync(directory).isDirectory()) {
    console.error(`Not an asset directory: ${directory}`);
    stale = true;
    return;
  }
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const name = path.join(directory, entry.name);
    if (entry.isDirectory()) {
      checkExtraFiles(name);
    } else if (
      !entry.isFile() ||
      !Object.hasOwn(
        staticAssets,
        path.relative(vendor, name).split(path.sep).join("/"),
      )
    ) {
      console.error(`Unexpected asset: ${name}`);
      stale = true;
    }
  }
}

if (check) {
  checkExtraFiles(vendor);
  if (stale) {
    console.error(
      "Run yarn prepare-assets and remove obsolete files before committing.",
    );
    process.exitCode = 1;
  }
}
