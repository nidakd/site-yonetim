"use strict";
// Adres kuralları. Electron'a bağlı değildir; test/unit.test.js burada yazanları denetler.

const DEFAULT_SERVER = "http://127.0.0.1:8010";
const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);
const PAGES = "uygulama:"; // uygulamanın kendi ekranları (hata, sunucu adresi)

function parse(value) {
  try {
    return new URL(value);
  } catch {
    return null;
  }
}

/** Yazılan adresi köken biçimine çevirir ("https://panel.ornek.com"). Uygun değilse hata fırlatır. */
function normalizeServer(input) {
  let text = String(input ?? "").trim();
  if (text && !/^[a-z][a-z0-9+.-]*:\/\//i.test(text)) {
    const host = parse(`http://${text}`)?.hostname;
    text = `${LOCAL_HOSTS.has(host) ? "http" : "https"}://${text}`;
  }
  const url = parse(text);
  if (!url || !url.hostname || !["http:", "https:"].includes(url.protocol)) {
    throw new Error("Adres anlaşılmadı. Örnek: https://panel.ornek.com");
  }
  if (url.username || url.password) throw new Error("Adrese kullanıcı adı ya da şifre yazılmaz.");
  if (url.protocol === "http:" && !LOCAL_HOSTS.has(url.hostname)) {
    throw new Error("Bu adres güvenli değil. https:// ile başlamalı.");
  }
  return url.origin;
}

/** Bir gezinme isteğine ne yapılacağı: "allow" (pencerede), "external" (tarayıcı/e-posta), "block". */
function decide(target, server) {
  const url = parse(target);
  if (!url) return "block";
  if (url.origin === server) return "allow";
  return ["http:", "https:", "mailto:"].includes(url.protocol) ? "external" : "block";
}

/** Sayfanın arka planda yapabileceği istekler: yalnızca kendi sunucusu ve sayfa içi veriler. */
function requestAllowed(target, server) {
  const url = parse(target);
  if (!url) return false;
  if ([PAGES, "data:", "blob:", "devtools:"].includes(url.protocol)) return true;
  const http = url.protocol.replace(/^ws/, "http");
  return ["http:", "https:"].includes(http) && `${http}//${url.host}` === server;
}

/** Web sayfasına verilen tek yetki: düğmeye basınca panoya yazı kopyalamak. */
function permissionAllowed(permission, origin, server) {
  return permission === "clipboard-sanitized-write" && parse(origin)?.origin === server;
}

module.exports = { DEFAULT_SERVER, PAGES, decide, normalizeServer, permissionAllowed, requestAllowed };
