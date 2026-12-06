// Sin JavaScript el botón no se ve y el panel queda abierto.
(function () {
  'use strict';

  var boton = document.querySelector('[data-filtros-boton]');
  var panel = document.querySelector('[data-filtros-panel]');
  if (!boton || !panel) return;

  function mostrar(abierto) {
    panel.hidden = !abierto;
    boton.setAttribute('aria-expanded', abierto ? 'true' : 'false');
  }

  boton.hidden = false;
  mostrar(panel.dataset.abierto === '1');
  boton.addEventListener('click', function () {
    mostrar(panel.hidden);
  });
})();
