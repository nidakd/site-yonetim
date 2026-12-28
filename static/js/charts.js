// Grafik ipucu: üzerine gelince, dokununca ya da klavyeyle odaklanınca değeri gösterir.
(() => {
  let tip;
  const show = (band) => {
    tip ??= document.body.appendChild(Object.assign(document.createElement("div"), { className: "viz-tip" }));
    tip.replaceChildren(
      ...band.dataset.tip.split("\n").map((line) => Object.assign(document.createElement("div"), { textContent: line })),
    );
    tip.hidden = false;
    const box = band.getBoundingClientRect();
    const left = box.left + box.width / 2 - tip.offsetWidth / 2;
    const above = box.top - tip.offsetHeight - 8;
    tip.style.left = `${Math.max(8, Math.min(left, innerWidth - tip.offsetWidth - 8))}px`;
    tip.style.top = `${above > 8 ? above : box.bottom + 8}px`;
  };
  const hide = () => { if (tip) tip.hidden = true; };
  const band = (event) => event.target.closest?.(".viz-band");
  document.addEventListener("pointerover", (e) => (band(e) ? show(band(e)) : hide()));
  document.addEventListener("focusin", (e) => (band(e) ? show(band(e)) : hide()));
  document.addEventListener("focusout", hide);
  document.addEventListener("scroll", hide, { passive: true, capture: true });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
})();
