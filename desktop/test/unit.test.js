"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const { decide, normalizeServer, permissionAllowed, requestAllowed } = require("../src/rules");
const { Settings } = require("../src/settings");

const SERVER = "https://panel.example.com";

test("sunucu adresi köken biçimine çevrilir", () => {
  assert.equal(normalizeServer(" panel.example.com/giris/?a=1 "), SERVER);
  assert.equal(normalizeServer("127.0.0.1:8010"), "http://127.0.0.1:8010");
  assert.equal(normalizeServer("http://localhost:8010/"), "http://localhost:8010");
  assert.equal(normalizeServer("http://[::1]:8010"), "http://[::1]:8010");
});

test("uygun olmayan sunucu adresi reddedilir", () => {
  for (const bad of [
    "",
    null,
    "http://panel.example.com",
    "http://127.0.0.1.example.com",
    "https://kisi:gizli@panel.example.com",
    "file:///etc/passwd",
    "javascript:alert(1)",
    "ftp://panel.example.com",
  ]) {
    assert.throws(() => normalizeServer(bad), Error, String(bad));
  }
});

test("pencerede yalnızca kendi sunucumuz açılır", () => {
  assert.equal(decide(`${SERVER}/panel/`, SERVER), "allow");
  for (const url of [
    "https://example.com/",
    "http://panel.example.com/",
    "https://panel.example.com:8443/",
    "https://panel.example.com.example.net/",
    "https://panel.example.com@example.net/",
    "mailto:a@example.test",
  ]) {
    assert.equal(decide(url, SERVER), "external", url);
  }
  for (const url of ["file:///etc/passwd", "javascript:alert(1)", "data:text/html,x", "smb://x/y", "uygulama://ekran/hata", "x"]) {
    assert.equal(decide(url, SERVER), "block", url);
  }
});

test("arka plan istekleri başka sunucuya gidemez", () => {
  assert.ok(requestAllowed(`${SERVER}/static/app.css`, SERVER));
  assert.ok(requestAllowed("wss://panel.example.com/ws", SERVER));
  assert.ok(!requestAllowed("https://example.com/x.js", SERVER));
  assert.ok(!requestAllowed("ws://panel.example.com/ws", SERVER));
  assert.ok(!requestAllowed("file:///etc/passwd", SERVER));
});

test("tek yetki kendi sunucumuzun panoya yazmasıdır", () => {
  assert.ok(permissionAllowed("clipboard-sanitized-write", `${SERVER}/`, SERVER));
  assert.ok(!permissionAllowed("clipboard-sanitized-write", "https://example.com/", SERVER));
  for (const name of ["clipboard-read", "media", "geolocation", "notifications", "openExternal", "fileSystem"]) {
    assert.ok(!permissionAllowed(name, SERVER, SERVER), name);
  }
});

test("ayar dosyası: yalnızca adres, bozuksa varsayılan", (t) => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "sy-"));
  t.after(() => fs.rmSync(folder, { recursive: true }));
  const settings = new Settings(folder);
  settings.setServer("panel.example.com");
  assert.deepEqual(JSON.parse(fs.readFileSync(settings.file, "utf8")), { server: SERVER });
  assert.equal(new Settings(folder).server, SERVER);
  assert.throws(() => settings.setServer("http://example.com"));
  assert.equal(new Settings(folder).server, SERVER);
  for (const broken of ["{", '{"server":"http://example.com"}', "null"]) {
    fs.writeFileSync(settings.file, broken);
    assert.equal(new Settings(folder).server, "http://127.0.0.1:8010");
  }
});
