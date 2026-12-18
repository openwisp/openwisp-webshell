/* Keep checked-in browser assets and licenses in sync with Yarn dependencies. */
const {
  copyFileSync,
  existsSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
} = require("node:fs");
const path = require("node:path");
const { staticAssets } = require("../package.json");

const vendor = "openwisp_webshell/static/webshell/vendor";
const check = process.argv.includes("--check");
let stale = false;

function prepareAssets() {
  mkdirSync(path.dirname(vendor), { recursive: true });
  const temporary = mkdtempSync(`${vendor}-`);
  const staged = path.join(temporary, "vendor");
  try {
    mkdirSync(staged);
    for (const [destination, source] of Object.entries(staticAssets)) {
      const target = path.join(staged, destination);
      mkdirSync(path.dirname(target), { recursive: true });
      copyFileSync(path.join("node_modules", source), target);
    }
    // Replace the generated directory only after every copy succeeds. Files
    // removed from the manifest disappear without risking an incomplete refresh.
    rmSync(vendor, { recursive: true, force: true });
    renameSync(staged, vendor);
  } finally {
    rmSync(temporary, { recursive: true, force: true });
  }
}

function checkAssets() {
  for (const [destination, source] of Object.entries(staticAssets)) {
    const target = path.join(vendor, destination);
    const installed = path.join("node_modules", source);
    if (
      !existsSync(installed) ||
      !existsSync(target) ||
      !lstatSync(target).isFile() ||
      !readFileSync(target).equals(readFileSync(installed))
    ) {
      console.error(`Missing or stale asset: ${target}`);
      stale = true;
    }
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
  checkAssets();
  checkExtraFiles(vendor);
  if (stale) {
    console.error("Run yarn prepare-assets before committing.");
    process.exitCode = 1;
  }
} else {
  prepareAssets();
}
