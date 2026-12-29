/* Fondo y vidrio de este dispositivo, puestos antes de dibujar la página: si esperara a los módulos, al abrir se
   vería un instante el otro fondo. Las opciones están en look.js. */
(function () {
  function get(k) { try { return JSON.parse(localStorage.getItem("hmi." + k)); } catch (e) { return null; } }
  var d = document.documentElement.dataset, bg = get("bg"), glass = get("glass"), slow = false;
  try { slow = sessionStorage.getItem("hmi.slow") === "1"; } catch (e) { /* sin almacenamiento */ }
  d.bg = ["tron", "codigo", "ciudad", "nada"].indexOf(bg) < 0 ? "tron" : bg;
  d.glass = glass === "full" || glass === "simple" ? glass : slow ? "simple" : "full";
})();
