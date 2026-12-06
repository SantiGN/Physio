// Contador de la descripción y nombres de las fotos elegidas. Sin JavaScript
// maxlength limita el texto y el servidor revisa las fotos.
(function () {
  'use strict';

  var contador = document.getElementById('contador-descripcion');
  if (contador) {
    var caja = document.getElementById(contador.dataset.campo);
    var cuenta = contador.querySelector('[data-cuenta]');
    if (caja && cuenta) {
      var actualizar = function () { cuenta.textContent = caja.value.length; };
      caja.addEventListener('input', actualizar);
      actualizar();
    }
  }

  var MAX_FOTOS = 3;
  var entrada = document.querySelector('input[type="file"][name="imagenes"]');
  var lista = document.getElementById('lista-fotos');
  if (entrada && lista) {
    entrada.addEventListener('change', function () {
      var nombres = Array.prototype.map.call(entrada.files, function (f) { return f.name; });
      if (nombres.length === 0) {
        lista.textContent = 'Solo JPG o PNG.';
      } else if (nombres.length > MAX_FOTOS) {
        lista.textContent = 'Elegiste ' + nombres.length + ' fotos: puedes adjuntar hasta ' + MAX_FOTOS + '.';
      } else {
        // textContent: el nombre del archivo nunca se trata como HTML
        lista.textContent = 'Fotos elegidas: ' + nombres.join(', ');
      }
    });
  }
})();
