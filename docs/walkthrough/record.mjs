// Records the walkthrough: the real app in a real browser, with captions and a spoken version of them.
//   docker compose up -d --build        (with an empty inbox, and an AI provider set for the receipt scene)
//   npm i playwright && npx playwright install ffmpeg && node docs/walkthrough/record.mjs http://localhost:8000 out/ receipt.jpg
// The voice is the macOS "say" command, joined to the picture with ffmpeg. To use your own voice, record over
// walkthrough.mp4 while reading the captions: each stays on screen for as long as it takes to say.
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { chromium } from "playwright";

const [url = "http://localhost:8000", folder = "out", receipt] = process.argv.slice(2);
const VOICE = process.env.VOICE ?? "Daniel";
mkdirSync(folder, { recursive: true });
const clips = [];
function speak(text) {
  const file = `${folder}/${String(clips.length).padStart(2, "0")}.aiff`;
  execFileSync("say", ["-v", VOICE, "-r", "178", "-o", file, text]);
  const seconds = +execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", file]);
  return { file, seconds };
}
const size = { width: 1280, height: 800 };
const browser = await chromium.launch({ channel: "chrome" });
const context = await browser.newContext({ viewport: size, recordVideo: { dir: folder, size } });
const started = Date.now();
const page = await context.newPage();
const pause = (s) => page.waitForTimeout(s * 1000);

/** The caption bar and a visible pointer are drawn by this script; they are not part of the app. */
async function say(text, seconds = 3.2, spoken = text) {
  const clip = speak(spoken);
  await page.evaluate((t) => {
    let bar = document.getElementById("caption");
    if (!bar) {
      bar = document.body.appendChild(document.createElement("div"));
      bar.id = "caption";
      Object.assign(bar.style, { position: "fixed", insetInline: "0", bottom: "0", zIndex: 99, padding: "16px 28px", background: "#17191c", color: "#fff", font: "500 20px 'IBM Plex Sans', sans-serif", textAlign: "center", borderTop: "3px solid #ffe14a", pointerEvents: "none" });
      const dot = document.body.appendChild(document.createElement("div"));
      Object.assign(dot.style, { position: "fixed", zIndex: 100, width: "18px", height: "18px", margin: "-9px 0 0 -9px", borderRadius: "50%", background: "rgba(214,48,49,.75)", border: "2px solid #fff", pointerEvents: "none", left: "-50px" });
      document.addEventListener("mousemove", (e) => { dot.style.left = `${e.clientX}px`; dot.style.top = `${e.clientY}px`; });
    }
    bar.textContent = t;
  }, text);
  clips.push({ file: clip.file, at: Date.now() - started });
  await pause(Math.max(seconds, clip.seconds + 0.5));
}
async function click(target, wait = 0.6) {
  const at = typeof target === "string" ? page.locator(target).first() : target;
  await at.scrollIntoViewIfNeeded();
  const box = await at.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 18 });
  await pause(0.3);
  await page.mouse.down();
  await page.mouse.up();
  await pause(wait);
}
async function point(target, wait = 1.2) {
  const box = await page.locator(target).first().boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 18 });
  await pause(wait);
}
const field = (name) => `label.field:has(span:text-is("${name}"))`;
const nav = (name) => click(page.locator("header a, nav a").filter({ hasText: name }));

await page.goto(url);
await say("Document desk reads invoices from PDFs, scans, photos and spreadsheets", 3.5);
await say("The sample files cover each kind, with mistakes planted in them", 2.6);
await click("text=Try sample files");
await say("Five files are read in the background. Large files are shared between workers", 1);
await page.locator(".tag.done").nth(4).waitFor({ timeout: 90_000 });
await say("Done: 32 records from 21 pages and sheets. Three need a person", 3.6);

await click("text=phone-photo.jpg", 1.4);
await say("A tilted, shadowed phone photo. It was evened out, levelled and read by OCR", 3.4);
await point(field("Total"));
await say("Point at a field to see where the value came from on the page", 1.2);
for (const f of ["Supplier", "Invoice date", "Tax"]) await point(field(f), 0.9);

if (receipt) {
  await nav("Inbox");
  await say("Now a harder one: a real till receipt, photographed in the hand. The rules alone read these poorly", 2);
  await page.locator('input[type="file"]').first().setInputFiles(receipt);
  await page.locator(".tag.done").nth(5).waitFor({ timeout: 90_000 });
  await say("The rules were unsure, so Claude was asked for a second reading", 2);
  await click(`text=${receipt.split("/").at(-1)}`, 1.4);
  for (const f of ["Subtotal", "Tax", "Total"]) await point(field(f), 0.9);
  await say("The model may only copy. Code looks every value up on the page, and drops what is not there", 2);
  await click("summary:has-text('History')");
  await say("The history shows that AI checked this record. A person still has the last word", 2);
}

await nav("Review");
await say("The review list holds only what needs a person, grouped by problem", 3.2);
await click("text=NW39/00205", 1.4);
await say("This total does not match its own lines. The app says so and suggests a value", 3.8);
await click(".issues button");
await say("The suggestion is only filled in when a person presses it", 2.4);
await click("text=Save changes", 1);
await click("button:text-is('Approve')", 1);
await click("summary:has-text('History')");
await say("Saved, checked again and approved. Every change is kept with its old value", 3.6);

await nav("Review");
await click("text=NW73/00202", 1.2);
await say("The same invoice was filed twice in one 13-page PDF. That would be paid twice", 3.8);

await nav("Review");
await click("text=INV-2026-0203", 1.2);
await point(field("Supplier"));
await say("Spreadsheets work the same way: the value points to its cell", 3.4);

await nav("Cross-check");
await say("Cross-check compares two sets, such as the PDFs against the Excel register", 2.8);
await click('[aria-label="Set for invoice-bundle.pdf"] button >> nth=0');
await click('[aria-label="Set for purchase-register.xlsx"] button >> nth=1');
await click("text=Compare A with B", 1);
await say("One amount differs, one number was mistyped, and some invoices are on one side only", 4.6);

await nav("Cross-check");
await click('[aria-label="Set for invoice-bundle.pdf"] button >> nth=0');
await click('[aria-label="Set for supplier-copies.pdf"] button >> nth=1');
await click("text=Compare A with B", 1);
await click("button[aria-pressed]:has-text('Different')", 0.8);
await say("PDF against PDF goes down to the lines. Every total agrees here, but a quantity was halved and its price doubled", 3);

await nav("Search");
await click("text=cleaning and hygiene products", 1.4);
await say("Search by meaning: these words are not in any document. Hand sanitiser is", 3.8);
await click("tbody a >> nth=0", 1.4);
await say("The first result, with its lines", 2.4);

await nav("Inbox");
await page.evaluate(() => {
  const data = new DataTransfer();
  data.setData("text/plain", "Acme Ltd\nInvoice No: PT-9001\nInvoice Date: 3 March 2025\nBill To: Beta Corp\nSubtotal: 100.00\nVAT (20%): 20.00\nTotal: GBP 120.00");
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
});
await say("Paste works anywhere too. This is the text of an email", 2.6);
await click("a:has-text('Pasted text')", 1.2);
await say("Read, checked and searchable like any other file", 2.8);
await page.goto(`${url}/api/docs`);
await page.locator(".opblock").first().waitFor();
await say("Everything in the app is also available through the API", 3);
await say("Two hundred and fifty tests, measured accuracy, and one command to start it. Thank you for watching", 2);
await context.close();
const picture = await page.video().path();
await browser.close();

writeFileSync(`${folder}/clips.json`, JSON.stringify(clips, null, 1));
const sound = clips.map((c, n) => `[${n + 1}:a]aresample=44100,adelay=${c.at}:all=1[a${n}]`).join(";");
const mix = `${clips.map((_, n) => `[a${n}]`).join("")}amix=inputs=${clips.length}:normalize=0[out]`;
execFileSync("ffmpeg", ["-y", "-v", "error", "-i", picture, ...clips.flatMap((c) => ["-i", c.file]),
  "-filter_complex", `${sound};${mix}`, "-map", "0:v", "-map", "[out]",
  "-c:v", "libx264", "-crf", "26", "-preset", "slow", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
  `${folder}/walkthrough.mp4`]);
