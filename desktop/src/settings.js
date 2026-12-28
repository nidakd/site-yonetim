"use strict";
// Ayar dosyasında yalnızca sunucu adresi durur. Şifre, kod ya da oturum bilgisi yazılmaz.
const fs = require("node:fs");
const path = require("node:path");
const { DEFAULT_SERVER, normalizeServer } = require("./rules");

class Settings {
  constructor(folder) {
    this.file = path.join(folder, "ayarlar.json");
    this.server = DEFAULT_SERVER;
    try {
      this.server = normalizeServer(JSON.parse(fs.readFileSync(this.file, "utf8")).server);
    } catch {
      // dosya yok ya da bozuk: varsayılan adres
    }
  }

  setServer(input) {
    const server = normalizeServer(input);
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    fs.writeFileSync(this.file, JSON.stringify({ server }, null, 2));
    this.server = server;
  }
}

module.exports = { Settings };
