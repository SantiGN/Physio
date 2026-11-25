/* Barra superior en pantallas anchas (el CSS solo la usa desde 900 px):
   al bajar se compacta a una línea; las pestañas se esconden al bajar y vuelven al subir.
   Solo pone o quita dos clases en <body>; todo lo demás (animación, tamaños) lo hace el CSS. */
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
      cuerpo.classList.remove('barra-menu-oculto');   // arriba del todo o subiendo
    } else if (delta > 4) {
      cuerpo.classList.add('barra-menu-oculto');      // bajando
    }
    if (Math.abs(delta) > 4) anterior = y;
  }

  window.addEventListener('scroll', function () {
    if (!pendiente) { pendiente = true; window.requestAnimationFrame(revisar); }
  }, { passive: true });
  revisar();
})();
