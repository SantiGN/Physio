/* Desde 900 px: la barra se compacta al bajar y las pestañas se esconden. Solo pone o
   quita dos clases en <body>; el resto lo hace el CSS. */
(function () {
  var cuerpo = document.body;
  var anterior = window.scrollY;
  var pendiente = false;

  function revisar() {
    pendiente = false;
    var y = window.scrollY;
    var delta = y - anterior;
    cuerpo.classList.toggle('barra-compacta', y > 24);
    if (y < 120 || delta < -4) {
      cuerpo.classList.remove('barra-menu-oculto');
    } else if (delta > 4) {
      cuerpo.classList.add('barra-menu-oculto');
    }
    if (Math.abs(delta) > 4) anterior = y;
  }

  window.addEventListener('scroll', function () {
    if (!pendiente) { pendiente = true; window.requestAnimationFrame(revisar); }
  }, { passive: true });
  revisar();
})();
