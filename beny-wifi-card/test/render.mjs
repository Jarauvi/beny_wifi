import puppeteer from "puppeteer-core";
import { fileURLToPath } from "url";
import path from "path";

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const page_ = `file://${path.join(root, "test", "preview.html")}`;

const browser = await puppeteer.launch({
  executablePath: "/usr/bin/chromium",
  headless: "new",
  args: ["--no-sandbox", "--disable-dev-shm-usage"],
});
const page = await browser.newPage();
page.on("console", (m) => console.log("[console]", m.type(), m.text()));
page.on("pageerror", (e) => console.log("[pageerror]", e.message));
await page.setViewport({ width: 520, height: 700 });
await page.goto(page_, { waitUntil: "networkidle0" });
await new Promise((r) => setTimeout(r, 500));
const el = await page.$("#wrap");
await el.screenshot({ path: path.join(root, "test", "preview.png") });
const info = await page.evaluate(() => {
  const svg = document.querySelector("beny-wifi-card")?.shadowRoot?.querySelector("svg");
  if (!svg) return { svg: false };
  const fo = svg.querySelector("foreignObject");
  return {
    svg: true,
    viewBox: svg.getAttribute("viewBox"),
    hasControls: !!fo,
    fo: fo ? { x: fo.getAttribute("x"), y: fo.getAttribute("y"), w: fo.getAttribute("width"), h: fo.getAttribute("height") } : null,
  };
});
console.log(JSON.stringify(info, null, 1));
await browser.close();
