"use strict";
const fs = require("node:fs");
const path = require("node:path");
const { app, BrowserWindow, dialog, ipcMain, Menu, protocol, session, shell } = require("electron");
const { buildMenu, contextMenu } = require("./menu");
const { PAGES, decide, permissionAllowed, requestAllowed } = require("./rules");
const { Settings } = require("./settings");

const RETRY = "uygulama://ekran/yeniden-dene";
const SETTINGS = "uygulama://ekran/adres-degistir";
const SCREENS = {
  "/baglaniyor": ["baglaniyor.html", "text/html"],
  "/hata": ["hata.html", "text/html"],
  "/hata.js": ["hata.js", "text/javascript"],
  "/sunucu": ["sunucu.html", "text/html"],
  "/sunucu.js": ["sunucu.js", "text/javascript"],
  "/ekran.css": ["ekran.css", "text/css"],
};
// Web sayfasına bilgisayar yetkisi verilmez: Node yok, köprü (preload) yok, kum havuzu açık.
const WEB = {
  sandbox: true,
  contextIsolation: true,
  nodeIntegration: false,
  webviewTag: false,
  spellcheck: false, // sözlük indirmek için başka sunucuya bağlanmasın
};
const WINDOW = { width: 1280, height: 860, minWidth: 420, minHeight: 500, backgroundColor: "#f7f8fa" };

let settings;
let mainWindow = null;
let settingsWindow = null;
const lastGood = new WeakMap(); // pencerede en son açılan sayfa; "Yeniden dene" oraya döner

const isScreen = (contents) => contents.getURL().startsWith(PAGES);

function openExternal(url) {
  if (decide(url, settings.server) === "external") shell.openExternal(url).catch(() => {});
}

function load(contents, url) {
  contents.loadURL(url).catch(() => {}); // hata "did-fail-load" içinde gösterilir
}

function showError(contents) {
  load(contents, `uygulama://ekran/hata?adres=${encodeURIComponent(settings.server)}`);
}

function openSettings() {
  if (settingsWindow) return settingsWindow.focus();
  settingsWindow = new BrowserWindow({
    width: 480,
    height: 330,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    title: "Sunucu adresi",
    backgroundColor: "#f7f8fa",
    webPreferences: { ...WEB, preload: path.join(__dirname, "sunucu-preload.js") },
  });
  settingsWindow.setMenuBarVisibility(false);
  settingsWindow.on("closed", () => (settingsWindow = null));
  load(settingsWindow.webContents, "uygulama://ekran/sunucu");
}

function createWindow() {
  mainWindow = new BrowserWindow({ ...WINDOW, title: "Site Yönetim", webPreferences: WEB });
  mainWindow.on("closed", () => (mainWindow = null));
  const { webContents } = mainWindow;
  webContents.loadURL("uygulama://ekran/baglaniyor").finally(() => load(webContents, settings.server));
}

/** Açılan her pencere (makbuz gibi yeni pencereler dahil) aynı kurallara uyar. */
function guard(contents) {
  const navigate = (event) => {
    if (isScreen(contents) && event.isMainFrame && contents !== settingsWindow?.webContents) {
      // Bu iki adres yalnızca uygulamanın kendi ekranından gelirse çalışır.
      if (event.url === RETRY || event.url === SETTINGS) {
        event.preventDefault();
        if (event.url === SETTINGS) openSettings();
        else load(contents, lastGood.get(contents) ?? settings.server);
        return;
      }
    }
    const action = decide(event.url, settings.server);
    if (action === "allow") return;
    event.preventDefault();
    if (action === "external" && event.isMainFrame) openExternal(event.url);
  };
  contents.on("will-frame-navigate", navigate);
  contents.on("will-redirect", (event) => {
    if (decide(event.url, settings.server) !== "allow") event.preventDefault();
  });
  contents.on("will-attach-webview", (event) => event.preventDefault());
  contents.setWindowOpenHandler(({ url }) => {
    if (decide(url, settings.server) !== "allow" || isScreen(contents)) {
      openExternal(url);
      return { action: "deny" };
    }
    return { action: "allow", overrideBrowserWindowOptions: { ...WINDOW, width: 980, webPreferences: WEB } };
  });
  contents.on("did-navigate", (_event, url, status) => {
    if (decide(url, settings.server) !== "allow") return;
    if (status >= 502 && status <= 504) showError(contents); // sunucunun önündeki vekil ayakta, uygulama kapalı
    else lastGood.set(contents, url);
  });
  contents.on("did-fail-load", (_event, code, _text, url, isMainFrame) => {
    const cancelled = code === -3; // indirme ya da yeni gezinme
    if (isMainFrame && !cancelled && !url.startsWith(PAGES)) showError(contents);
  });
  contents.on("context-menu", (_event, params) => contextMenu(params));
}

function hardenSession(ses) {
  ses.setPermissionRequestHandler((contents, permission, done, details) =>
    done(permissionAllowed(permission, details.requestingUrl ?? contents.getURL(), settings.server)),
  );
  ses.setPermissionCheckHandler((_contents, permission, origin) =>
    permissionAllowed(permission, origin, settings.server),
  );
  ses.setDevicePermissionHandler(() => false);
  ses.webRequest.onBeforeRequest((details, done) =>
    done({ cancel: !requestAllowed(details.url, settings.server) }),
  );
  ses.on("will-download", (_event, item, contents) => {
    const name = path.basename(item.getFilename());
    item.setSaveDialogOptions({
      title: "Dosyayı kaydet",
      defaultPath: path.join(app.getPath("downloads"), name),
    });
    item.once("done", (_done, state) => {
      if (state === "cancelled") return;
      const parent = BrowserWindow.fromWebContents(contents) ?? mainWindow;
      if (!parent) return;
      if (state !== "completed") {
        dialog.showMessageBox(parent, { type: "error", message: "Dosya indirilemedi.", buttons: ["Tamam"] });
        return;
      }
      const file = item.getSavePath();
      dialog
        .showMessageBox(parent, {
          type: "info",
          message: `${path.basename(file)} kaydedildi.`,
          buttons: ["Tamam", "Klasörde göster"],
          defaultId: 0,
          cancelId: 0,
        })
        .then(({ response }) => response === 1 && shell.showItemInFolder(file));
    });
  });
}

function serveScreens() {
  protocol.handle("uygulama", (request) => {
    const { host, pathname } = new URL(request.url);
    const screen = host === "ekran" ? SCREENS[pathname] : undefined;
    if (!screen) return new Response("", { status: 404 });
    return new Response(fs.readFileSync(path.join(__dirname, "pages", screen[0])), {
      headers: {
        "Content-Type": `${screen[1]}; charset=utf-8`,
        "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; base-uri 'none'",
      },
    });
  });
}

async function savePdf(window) {
  if (!window || isScreen(window.webContents)) return;
  const title = window.webContents.getTitle().replace(/[\\/:*?"<>|]+/g, " ").trim() || "sayfa";
  const { canceled, filePath } = await dialog.showSaveDialog(window, {
    title: "PDF olarak kaydet",
    defaultPath: path.join(app.getPath("downloads"), `${title}.pdf`),
    filters: [{ name: "PDF", extensions: ["pdf"] }],
  });
  if (canceled || !filePath) return;
  try {
    const pdf = await window.webContents.printToPDF({ preferCSSPageSize: true, printBackground: true });
    await fs.promises.writeFile(filePath, pdf);
  } catch {
    dialog.showMessageBox(window, { type: "error", message: "PDF kaydedilemedi.", buttons: ["Tamam"] });
  }
}

const fromSettings = (event) => settingsWindow !== null && event.sender === settingsWindow.webContents;

ipcMain.handle("sunucu:oku", (event) => (fromSettings(event) ? settings.server : null));
ipcMain.handle("sunucu:yaz", (event, value) => {
  if (!fromSettings(event)) return "";
  try {
    settings.setServer(value);
  } catch (error) {
    return error.message;
  }
  // Eski sunucunun açık pencereleri kapanır, ana pencere yeni adrese gider.
  for (const window of BrowserWindow.getAllWindows()) {
    if (window !== mainWindow && window !== settingsWindow) window.destroy();
  }
  if (mainWindow) {
    lastGood.delete(mainWindow.webContents);
    load(mainWindow.webContents, settings.server);
  } else {
    createWindow();
  }
  setImmediate(() => settingsWindow?.close());
  return "";
});

protocol.registerSchemesAsPrivileged([{ scheme: "uygulama", privileges: { standard: true, secure: true } }]);

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("web-contents-created", (_event, contents) => guard(contents));
  app.on("select-client-certificate", (event, _contents, _url, _list, done) => {
    event.preventDefault();
    done();
  });
  app.on("second-instance", () => {
    if (!mainWindow) return createWindow();
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  });
  app.on("window-all-closed", () => process.platform !== "darwin" && app.quit());
  app.whenReady().then(() => {
    settings = new Settings(app.getPath("userData"));
    serveScreens();
    hardenSession(session.defaultSession);
    Menu.setApplicationMenu(buildMenu({ openSettings, savePdf, server: () => settings.server }));
    createWindow();
    app.on("activate", () => mainWindow ?? createWindow());
  });
}
