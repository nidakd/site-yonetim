"use strict";
// Uygulamayı gerçekten açar; sahte bir sunucuya bağlar. Mac ve Windows'ta aynı test çalışır.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { after, before, test } = require("node:test");
const { _electron } = require("playwright-core");

const html = (title, body) => `<!doctype html><html lang="tr"><meta charset="utf-8"><title>${title}</title>${body}`;
const hits = [];
let server, other, base, otherBase, folder, app, page;

function listen(handler, port = 0) {
  return new Promise((resolve) => {
    const s = http.createServer(handler).listen(port, "127.0.0.1", () => resolve(s));
  });
}

function site(request, response) {
  if (request.url === "/excel") {
    response.setHeader("Content-Disposition", 'attachment; filename="rapor.xlsx"');
    return response.end("sahte-excel");
  }
  if (request.url === "/disari") return response.writeHead(302, { Location: `${otherBase}/` }).end();
  if (request.url === "/kapali") return response.writeHead(503).end("vekil");
  response.setHeader("Content-Type", "text/html");
  if (request.url === "/makbuz") return response.end(html("Makbuz", "<h1>Makbuz</h1>"));
  response.end(
    html(
      "Panel",
      `<h1>Panel</h1>
      <a id="excel" href="/excel">Excel</a> <a id="makbuz" href="/makbuz" target="_blank">Makbuz</a>
      <a id="dis" href="${otherBase}/dis">Dış</a> <a id="dis-yeni" href="${otherBase}/yeni" target="_blank">Dış yeni</a>
      <a id="yonlendir" href="/disari">Yönlendir</a> <a id="dosya" href="file:///etc/passwd">Dosya</a>
      <a id="ekran" href="uygulama://ekran/adres-degistir">Ekran</a> <a id="kapali" href="/kapali">Kapalı</a>
      <button id="kopyala" onclick="navigator.clipboard.writeText('davet-baglantisi').then(() => document.title = 'Kopyalandı')">K</button>`,
    ),
  );
}

const stop = (s) => new Promise((done) => (s.closeAllConnections(), s.close(done)));
const opened = () => app.evaluate(() => globalThis.disari);
// Engellenen gezinmede Playwright'ın click() işlevi hiç bitmeyen gezinmeyi bekler; bu yüzden sayfadan tıklanır.
const press = (id) => page.evaluate((selector) => document.querySelector(selector).click(), id);
const pause = (ms) => new Promise((done) => setTimeout(done, ms));
const home = async () => {
  await page.goto(base);
  await page.waitForSelector("h1");
};

before(async () => {
  other = await listen((request, response) => (hits.push(request.url), response.end("başka")));
  otherBase = `http://127.0.0.1:${other.address().port}`;
  server = await listen(site);
  base = `http://127.0.0.1:${server.address().port}`;
  folder = fs.mkdtempSync(path.join(os.tmpdir(), "sy-uygulama-"));
  fs.writeFileSync(path.join(folder, "ayarlar.json"), JSON.stringify({ server: base }));
  app = await _electron.launch({ args: [path.join(__dirname, ".."), `--user-data-dir=${folder}`] });
  await app.evaluate(({ dialog, shell }) => {
    globalThis.disari = [];
    globalThis.mesajlar = [];
    shell.openExternal = async (url) => void globalThis.disari.push(url);
    dialog.showMessageBox = async (...args) => (globalThis.mesajlar.push(args.at(-1).message), { response: 0 });
  });
  app.context().setDefaultTimeout(10_000);
  page = await app.firstWindow();
  await page.waitForURL(`${base}/`);
});

after(async () => {
  await app?.close();
  await Promise.all([server, other].map((s) => s?.listening && stop(s)));
  if (folder) fs.rmSync(folder, { recursive: true, force: true, maxRetries: 5 });
});

test("web sayfasında bilgisayar yetkisi yok", async () => {
  await home();
  const seen = await page.evaluate(() => [typeof require, typeof process, typeof window.sunucu]);
  assert.deepEqual(seen, ["undefined", "undefined", "undefined"]);
  const prefs = await app.evaluate(({ BrowserWindow }) => {
    const p = BrowserWindow.getAllWindows()[0].webContents.getLastWebPreferences();
    return [p.sandbox, p.contextIsolation, p.nodeIntegration, p.preload ?? null];
  });
  assert.deepEqual(prefs, [true, true, false, null]);
  const camera = await page.evaluate(() =>
    navigator.mediaDevices.getUserMedia({ video: true }).then(() => "açıldı", (e) => e.name),
  );
  assert.notEqual(camera, "açıldı");
});

test("dış bağlantı pencerede değil tarayıcıda açılır", async () => {
  await home();
  await press("#dis");
  await pause(200);
  await press("#dis-yeni");
  await pause(300);
  assert.deepEqual(await opened(), [`${otherBase}/dis`, `${otherBase}/yeni`]);
  assert.equal(page.url(), `${base}/`);
  assert.equal(app.windows().length, 1);
});

test("dosya, uygulama ekranı ve dışarı yönlendirme engellenir", async () => {
  await home();
  const before = (await opened()).length;
  for (const id of ["#dosya", "#ekran", "#yonlendir"]) {
    await press(id);
    await pause(200);
  }
  const fetched = await page.evaluate((url) => fetch(url, { mode: "no-cors" }).then(() => "gitti", () => "engellendi"), otherBase);
  await pause(300);
  assert.equal(fetched, "engellendi");
  assert.equal(page.url(), `${base}/`);
  assert.equal(app.windows().length, 1);
  assert.equal((await opened()).length, before);
  assert.deepEqual(hits, []);
});

test("davet bağlantısı kopyalanır", async () => {
  await home();
  const old = await app.evaluate(({ clipboard }) => clipboard.readText());
  await page.click("#kopyala");
  await page.waitForFunction(() => document.title === "Kopyalandı");
  assert.equal(await app.evaluate(({ clipboard }) => clipboard.readText()), "davet-baglantisi");
  await app.evaluate(({ clipboard }, text) => clipboard.writeText(text), old);
});

test("Excel iner", async () => {
  await home();
  const target = path.join(folder, "inen.xlsx");
  await app.evaluate(({ session }, file) => {
    session.defaultSession.once("will-download", (_event, item) => item.setSavePath(file));
  }, target);
  await page.click("#excel");
  for (let i = 0; i < 50 && !(await app.evaluate(() => globalThis.mesajlar.length)); i++) await pause(100);
  assert.equal(fs.readFileSync(target, "utf8"), "sahte-excel");
  assert.deepEqual(await app.evaluate(() => globalThis.mesajlar), ["inen.xlsx kaydedildi."]);
});

test("makbuz yeni pencerede açılır ve PDF kaydedilir", async () => {
  await home();
  const [receipt] = await Promise.all([app.waitForEvent("window"), page.click("#makbuz")]);
  await receipt.waitForSelector("h1");
  const target = path.join(folder, "makbuz.pdf");
  await app.evaluate(({ BrowserWindow, dialog, Menu }, file) => {
    dialog.showSaveDialog = async () => ({ canceled: false, filePath: file });
    const window = BrowserWindow.getAllWindows().find((w) => w.getTitle() === "Makbuz");
    const file_ = Menu.getApplicationMenu().items.find((i) => i.label === "Dosya");
    file_.submenu.items.find((i) => i.label.startsWith("PDF")).click(undefined, window);
  }, target);
  for (let i = 0; i < 50 && !fs.existsSync(target); i++) await pause(100);
  await pause(100);
  assert.equal(fs.readFileSync(target).subarray(0, 5).toString(), "%PDF-");
  await receipt.close();
});

test("sunucu kapanınca hata ekranı çıkar, yeniden deneyince döner", async () => {
  await page.goto(`${base}/makbuz`);
  const port = server.address().port;
  await stop(server);
  await page.reload().catch(() => {});
  await page.waitForSelector("text=Sunucuya ulaşılamıyor");
  assert.equal(await page.textContent("#adres"), base);
  await page.click("#yeniden");
  await pause(300);
  await page.waitForSelector("text=Sunucuya ulaşılamıyor");
  server = await listen(site, port);
  await page.click("#yeniden");
  await page.waitForURL(`${base}/makbuz`);
});

test("sunucu bakımdaysa (503) hata ekranı çıkar", async () => {
  await home();
  await page.click("#kapali");
  await page.waitForSelector("text=Sunucuya ulaşılamıyor");
});

test("sunucu adresi değişir; güvensiz adres kabul edilmez", async () => {
  await home();
  const second = await listen((_request, response) => {
    response.setHeader("Content-Type", "text/html");
    response.end(html("İkinci", "<h1>İkinci sunucu</h1>"));
  });
  const address = `127.0.0.1:${second.address().port}`;
  const [dialogPage] = await Promise.all([
    app.waitForEvent("window"),
    app.evaluate(({ Menu }) => Menu.getApplicationMenu().getMenuItemById("sunucu-adresi").click()),
  ]);
  await dialogPage.waitForFunction((value) => document.getElementById("adres").value === value, base);
  await dialogPage.fill("#adres", "http://example.com");
  await dialogPage.click("button");
  await dialogPage.waitForSelector("text=https:// ile başlamalı");
  await dialogPage.fill("#adres", address);
  await dialogPage.click("button", { noWaitAfter: true });
  await page.waitForSelector("text=İkinci sunucu");
  assert.equal(JSON.parse(fs.readFileSync(path.join(folder, "ayarlar.json"), "utf8")).server, `http://${address}`);
  await stop(second);
});
