/* Stage only the browser assets and licenses needed by Python distributions. */
const { copyFileSync, mkdirSync } = require("node:fs");
const path = require("node:path");
const { staticAssets } = require("../package.json");

const vendor = "openwisp_webshell/static/webshell/vendor";
for (const [destination, source] of Object.entries(staticAssets)) {
  const target = path.join(vendor, destination);
  mkdirSync(path.dirname(target), { recursive: true });
  copyFileSync(path.join("node_modules", source), target);
}
