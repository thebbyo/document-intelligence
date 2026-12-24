// Records the walkthrough: the real app in a real browser, with captions.
//   docker compose up -d --build        (with an empty inbox)
//   npm i playwright && node docs/walkthrough/record.mjs http://localhost:8000 out/
import { chromium } from "playwright";

const [url = "http://localhost:8000", folder = "out"] = process.argv.slice(2);
const size = { width: 1280, height: 800 };
const browser = await chromium.launch({ channel: "chrome" });
const context = await browser.newContext({ viewport: size, recordVideo: { dir: folder, size } });
const page = await context.newPage();
const pause = (s) => page.waitForTimeout(s * 1000);

/** The caption bar and a visible pointer are drawn by this script; they are not part of the app. */
async function say(text, seconds = 3.2) {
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
  await pause(seconds);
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
await context.close();
await browser.close();
