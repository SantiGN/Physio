// Muestra la caja "Escribe tu especialidad" solo cuando se elige "Otra".
// Sin JavaScript la caja siempre se ve y el servidor valida todo igual.
document.querySelectorAll('select[data-especialidad]').forEach(function (selector) {
  var texto = document.getElementById(selector.dataset.especialidad);
  if (!texto) return;
  var caja = texto.closest('.campo');

  function actualizar() {
    var esOtra = selector.value === 'otra';
    caja.hidden = !esOtra;
    texto.required = esOtra;
  }

  selector.addEventListener('change', function () {
    actualizar();
    if (selector.value === 'otra') texto.focus(); // lleva el cursor a la caja
  });
  actualizar();
});
