// Tanıtım sitesi. JS kapalıyken bütün içerik okunur; burada yalnızca örnekler canlanır.
(() => {
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const lira = (n) => `${n.toLocaleString("tr-TR", { minimumFractionDigits: n % 1 ? 2 : 0 })} ₺`;
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

  // Üst çubuk ve telefon menüsü
  const head = $(".site-head");
  const stick = () => head.classList.toggle("stuck", scrollY > 8);
  addEventListener("scroll", stick, { passive: true });
  stick();
  document.addEventListener("click", (event) => {
    const menu = $(".site-menu[open]");
    if (menu && !menu.contains(event.target)) menu.open = false;
  });
  document.addEventListener("keydown", (event) => {
    const menu = event.key === "Escape" && $(".site-menu[open]");
    if (menu) { menu.open = false; $("summary", menu).focus(); }
  });

  // Apartman: gün ilerledikçe ödeyen dairelerin ışığı yanar
  const house = $("[data-house]");
  if (house) {
    const flats = $$(".win", house);
    const slider = $("[data-slider]", house);
    const dues = Number(house.dataset.dues);
    let frame;
    const show = (day) => {
      const paid = flats.filter((f) => Number(f.dataset.paid) && Number(f.dataset.paid) <= day);
      for (const f of flats) f.classList.toggle("on", paid.includes(f));
      const when = day === 0 ? "Ay başı" : day === 30 ? "Ay sonu" : `Ayın ${day}. günü`;
      $("[data-day]", house).textContent = when;
      $("[data-total]", house).textContent = lira(paid.length * dues);
      $("[data-note]", house).textContent = `${flats.length} daireden ${paid.length} tanesi ödedi. Işığı yanmayanlar borçlu.`;
      slider.setAttribute("aria-valuetext", `${when}: ${paid.length} daire ödedi`);
      flats.find((f) => f.ariaPressed === "true")?.setAttribute("aria-pressed", "false");
    };
    const stop = () => cancelAnimationFrame(frame);
    slider.addEventListener("input", () => { stop(); show(Number(slider.value)); });
    house.addEventListener("click", (event) => {
      const flat = event.target.closest(".win");
      if (!flat) return;
      stop();
      const day = Number(flat.dataset.paid);
      show(Number(slider.value));
      flat.setAttribute("aria-pressed", "true");
      $("[data-note]", house).textContent = flat.classList.contains("on")
        ? `Daire ${flat.dataset.no}: ${lira(dues)} aidatı ayın ${day}. günü ödedi.`
        : `Daire ${flat.dataset.no}: ${lira(dues)} borcu var.`;
    });
    show(30);
    if (!calm) {
      const length = 4200;
      let start;
      const play = (now) => {
        start ??= now;
        const day = Math.min(30, Math.floor(((now - start) / length) * 30));
        if (day !== Number(slider.value)) { slider.value = day; show(day); }
        if (day < 30) frame = requestAnimationFrame(play);
      };
      slider.value = 0;
      show(0);
      frame = requestAnimationFrame(play);
    }
  }

  // Ayın dört adımı: başlıklar sekmeye dönüşür
  const tour = $("[data-tour]");
  if (tour) {
    const tabs = $$(".tour-tab", tour);
    $(".tour-tabs", tour).setAttribute("role", "tablist");
    $(".tour-tabs", tour).setAttribute("aria-label", "Ayın dört adımı");
    const select = (tab, focus) => {
      for (const t of tabs) {
        const on = t === tab;
        t.setAttribute("aria-selected", on);
        t.tabIndex = on ? 0 : -1;
        document.getElementById(t.dataset.tab).hidden = !on;
      }
      if (focus) tab.focus();
    };
    tabs.forEach((tab, i) => {
      tab.id = `sekme-${i}`;
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-controls", tab.dataset.tab);
      const panel = document.getElementById(tab.dataset.tab);
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", tab.id);
      tab.addEventListener("click", () => select(tab));
      tab.addEventListener("keydown", (event) => {
        const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); select(tab); }
        if (step) { event.preventDefault(); select(tabs[(i + step + tabs.length) % tabs.length], true); }
      });
    });
    select(tabs[0]);
  }

  // Fiyat hesaplayıcı: kurallar apps/website/pricing.py içinden gelir
  const calc = $("[data-calc]");
  if (calc) {
    const data = JSON.parse(document.getElementById("fiyat-verisi").textContent);
    const [number, range, many] = ["[type=number]", "[type=range]", "[type=checkbox]"].map((s) => $(s, calc));
    const update = () => {
      const units = Math.min(5000, Math.max(1, Math.round(Number(number.value)) || 1));
      const plan = data.plans[many.checked ? "firma" : units <= data.apartmentMax ? "apartman" : "site"];
      const monthly = Math.max(plan.perUnit * units, plan.minimum) / 100;
      $("[data-units]", calc).textContent = `${units.toLocaleString("tr-TR")} daire`;
      $("[data-plan]", calc).textContent = plan.name;
      $("[data-monthly]", calc).textContent = lira(monthly);
      $("[data-yearly]", calc).textContent = lira(monthly * data.yearlyMonths);
    };
    range.addEventListener("input", () => { number.value = range.value; update(); });
    number.addEventListener("input", () => { range.value = number.value; update(); });
    many.addEventListener("change", update);
    update();
  }

  // Kayınca belirme ve özellikler sayfasında bulunulan bölüm
  const seen = new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) { e.target.classList.add("in"); seen.unobserve(e.target); }
  }, { rootMargin: "0px 0px -8% 0px" });
  $$(".rise").forEach((el) => seen.observe(el));
  const chips = $$(".chips a");
  if (chips.length) {
    const here = new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        for (const chip of chips) {
          const on = chip.hash === `#${e.target.id}`;
          chip.classList.toggle("now", on);
          if (on) { chip.setAttribute("aria-current", "true"); chip.closest("ul").scrollTo({ left: chip.offsetLeft - 40, behavior: calm ? "auto" : "smooth" }); }
          else chip.removeAttribute("aria-current");
        }
      }
    }, { rootMargin: "-35% 0px -60% 0px" });
    $$(".feature").forEach((el) => here.observe(el));
  }
})();
