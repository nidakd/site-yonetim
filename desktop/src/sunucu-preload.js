"use strict";
// Yalnızca "Sunucu adresi" penceresinde yüklenir; web sayfalarının açıldığı pencerelerde yoktur.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("sunucu", {
  oku: () => ipcRenderer.invoke("sunucu:oku"),
  yaz: (adres) => ipcRenderer.invoke("sunucu:yaz", String(adres)),
});
