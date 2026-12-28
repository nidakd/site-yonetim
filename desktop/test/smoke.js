"use strict";
// Kurulmuş uygulamayı açar ve sunucuya gerçekten bağlandığını denetler:
//   node test/smoke.js <uygulama dosyası>
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const executable = process.argv[2];
const folder = fs.mkdtempSync(path.join(os.tmpdir(), "sy-deneme-"));
let child;

function finish(code, text) {
  console.log(text);
  child?.kill();
  setTimeout(() => process.exit(code), 500);
}

const server = http.createServer((request, response) => {
  response.end("<h1>Deneme</h1>");
  if (/Electron\//.test(request.headers["user-agent"] ?? "")) finish(0, "Tamam: uygulama açıldı ve sunucuya bağlandı.");
});
server.listen(0, "127.0.0.1", () => {
  const address = `http://127.0.0.1:${server.address().port}`;
  fs.writeFileSync(path.join(folder, "ayarlar.json"), JSON.stringify({ server: address }));
  child = spawn(executable, [`--user-data-dir=${folder}`], { stdio: "inherit" });
  child.on("error", (error) => finish(1, `Açılamadı: ${error.message}`));
});
setTimeout(() => finish(1, "Hata: 45 saniyede sunucuya bağlanmadı."), 45_000);
