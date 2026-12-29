// Tanıtım sitesi. JS kapalıyken bütün içerik okunur; yalnızca örnek zil panosu tıklanmaz.
(() => {
  const screen = document.querySelector(".door-screen");
  document.addEventListener("click", (event) => {
    const bell = event.target.closest(".door-bell");
    if (bell && screen) {
      document.querySelector('.door-bell[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
      bell.setAttribute("aria-pressed", "true");
      const text = { no: `Daire ${bell.dataset.no}`, amount: bell.dataset.amount, note: bell.dataset.note };
      for (const part of screen.querySelectorAll("[data-screen]")) part.textContent = text[part.dataset.screen];
    }
    // Telefon menüsü dışarı tıklanınca kapanır.
    const menu = document.querySelector(".site-menu[open]");
    if (menu && !menu.contains(event.target)) menu.open = false;
  });
  document.addEventListener("keydown", (event) => {
    const menu = event.key === "Escape" && document.querySelector(".site-menu[open]");
    if (menu) { menu.open = false; menu.querySelector("summary").focus(); }
  });
})();
