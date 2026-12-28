"use strict";
const { app, BrowserWindow, clipboard, dialog, Menu } = require("electron");

const mac = process.platform === "darwin";
// Uygulama arkadayken menüye basılırsa Electron pencereyi vermez.
const target = (window) => window ?? BrowserWindow.getFocusedWindow() ?? BrowserWindow.getAllWindows()[0];
const separator = { type: "separator" };

function buildMenu({ openSettings, savePdf, server }) {
  const contents = (window) => target(window)?.webContents;
  const about = {
    label: "Site Yönetim hakkında",
    click: () =>
      dialog.showMessageBox({
        type: "info",
        message: "Site Yönetim",
        detail: `Sürüm ${app.getVersion()}\nSunucu: ${server()}`,
        buttons: ["Tamam"],
      }),
  };
  const address = { label: "Sunucu adresi…", id: "sunucu-adresi", click: openSettings };
  const history = (step) => (_item, window) => {
    const nav = contents(window)?.navigationHistory;
    if (step < 0 && nav?.canGoBack()) nav.goBack();
    if (step > 0 && nav?.canGoForward()) nav.goForward();
  };
  return Menu.buildFromTemplate([
    ...(mac
      ? [
          {
            label: app.name,
            submenu: [
              about,
              separator,
              address,
              separator,
              { role: "hide", label: "Site Yönetim'i gizle" },
              { role: "hideOthers", label: "Diğerlerini gizle" },
              { role: "unhide", label: "Tümünü göster" },
              separator,
              { role: "quit", label: "Site Yönetim'den çık" },
            ],
          },
        ]
      : []),
    {
      label: "Dosya",
      submenu: [
        { label: "Yazdır…", accelerator: "CmdOrCtrl+P", click: (_i, window) => contents(window)?.print() },
        { label: "PDF olarak kaydet…", accelerator: "CmdOrCtrl+Shift+P", click: (_i, window) => savePdf(target(window)) },
        separator,
        { role: "close", label: "Pencereyi kapat" },
        ...(mac ? [] : [{ role: "quit", label: "Çık" }]),
      ],
    },
    {
      label: "Düzen",
      submenu: [
        { role: "undo", label: "Geri al" },
        { role: "redo", label: "Yinele" },
        separator,
        { role: "cut", label: "Kes" },
        { role: "copy", label: "Kopyala" },
        { role: "paste", label: "Yapıştır" },
        { role: "selectAll", label: "Tümünü seç" },
      ],
    },
    {
      label: "Görünüm",
      submenu: [
        { label: "Geri", accelerator: mac ? "Cmd+[" : "Alt+Left", click: history(-1) },
        { label: "İleri", accelerator: mac ? "Cmd+]" : "Alt+Right", click: history(1) },
        { role: "reload", label: "Yenile" },
        separator,
        { role: "zoomIn", label: "Yakınlaştır" },
        { role: "zoomOut", label: "Uzaklaştır" },
        { role: "resetZoom", label: "Gerçek boyut" },
        separator,
        { role: "togglefullscreen", label: "Tam ekran" },
      ],
    },
    {
      label: "Pencere",
      role: "window",
      submenu: [
        { role: "minimize", label: "Küçült" },
        { role: "zoom", label: "Büyüt" },
      ],
    },
    ...(mac ? [] : [{ label: "Yardım", submenu: [address, separator, about] }]),
  ]);
}

function contextMenu(params) {
  const { editFlags, isEditable, linkURL, selectionText } = params;
  const items = [];
  if (/^https?:/.test(linkURL)) {
    items.push({ label: "Bağlantıyı kopyala", click: () => clipboard.writeText(linkURL) });
  }
  if (isEditable) items.push({ role: "cut", label: "Kes", enabled: editFlags.canCut });
  if (isEditable || selectionText.trim()) items.push({ role: "copy", label: "Kopyala", enabled: editFlags.canCopy });
  if (isEditable) items.push({ role: "paste", label: "Yapıştır", enabled: editFlags.canPaste });
  if (items.length) Menu.buildFromTemplate(items).popup();
}

module.exports = { buildMenu, contextMenu };
