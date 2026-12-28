"use strict";
const input = document.getElementById("adres");
const error = document.getElementById("hata");
window.sunucu.oku().then((adres) => {
  input.value = adres ?? "";
  input.select();
});
document.getElementById("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  error.textContent = await window.sunucu.yaz(input.value);
});
