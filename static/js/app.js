// Küçük ortak davranışlar. JS çalışmazsa bütün formlar ve bağlantılar yine çalışır.
(() => {
  const root = document.documentElement;
  document.addEventListener("DOMContentLoaded", () => {
    document.body.append(Object.assign(document.createElement("div"), { className: "loading-bar" }));
  });

  // Kaydederken: düğme beklediğini gösterir, ikinci tıklama ikinci kayıt açmaz.
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented || form.method !== "post" || form.target === "_blank") return;
    if (form.dataset.sent) return event.preventDefault();
    form.dataset.sent = "1";
    event.submitter?.setAttribute("aria-busy", "true");
    root.classList.add("is-loading");
  });
  // Tarayıcının geri tuşuyla dönülen sayfa yeniden kullanılabilir olmalı.
  addEventListener("pageshow", () => {
    root.classList.remove("is-loading");
    for (const form of document.querySelectorAll("form[data-sent]")) delete form.dataset.sent;
    for (const button of document.querySelectorAll("[aria-busy]")) button.removeAttribute("aria-busy");
  });
  document.addEventListener("htmx:beforeRequest", () => root.classList.add("is-loading"));
  document.addEventListener("htmx:afterRequest", () => root.classList.remove("is-loading"));

  // data-open="kimlik": kapalı bölümü açar ve ilk alanına gider.
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-open]");
    const target = button && document.getElementById(button.dataset.open);
    if (!target) return;
    target.open = true;
    target.querySelector("input:not([type=hidden]), select, textarea")?.focus();
  });
})();
