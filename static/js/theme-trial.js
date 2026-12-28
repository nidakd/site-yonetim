// Geçici: iki renk takımını aynı ekranda karşılaştırmak için. Yalnızca geliştirme sunucusunda yüklenir.
(() => {
  const KEY = "zilhane-renk";
  const THEMES = [["", "Adaçayı ve erik"], ["duman", "Taş ve duman mavisi"]];
  const root = document.documentElement;
  const read = () => { try { return localStorage.getItem(KEY) || ""; } catch { return ""; } };
  const apply = (name) => { if (name) root.dataset.theme = name; else delete root.dataset.theme; };
  apply(read());

  document.addEventListener("DOMContentLoaded", () => {
    const box = document.createElement("div");
    box.className = "no-print";
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", "Renk denemesi");
    box.style.cssText = "position:fixed;right:12px;bottom:76px;z-index:40;display:flex;gap:4px;padding:4px;border-radius:12px;background:#fff;box-shadow:0 2px 10px #0003;font-size:12px";
    const buttons = THEMES.map(([name, label]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      b.addEventListener("click", () => { apply(name); try { localStorage.setItem(KEY, name); } catch { /* kayıt kapalı */ } paint(); });
      box.append(b);
      return [name, b];
    });
    const paint = () => buttons.forEach(([name, b]) => {
      const on = name === (root.dataset.theme || "");
      b.setAttribute("aria-pressed", on);
      b.style.cssText = "padding:6px 10px;border-radius:9px;cursor:pointer;" + (on ? "background:#222;color:#fff" : "color:#222");
    });
    paint();
    document.body.append(box);
  });
})();
