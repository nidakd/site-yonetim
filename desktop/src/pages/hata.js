"use strict";
document.getElementById("adres").textContent = new URLSearchParams(location.search).get("adres") ?? "";
document.getElementById("yeniden").focus();
