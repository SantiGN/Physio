/* Mantiene la lista de mensajes en el último mensaje (solo el scroll; la lógica está en
   chat.js). Hace falta porque las medidas cambian después de abrir (fuente, teclado del
   teléfono, cuadro que crece). Si la persona sube a leer, no se mueve. */
(function () {
  'use strict';

  var lista = document.querySelector('[data-chat] [data-mensajes]');
  if (!lista) return;

  var alFinal = true;

  function bajar() {
    lista.scrollTop = lista.scrollHeight;
  }

  lista.addEventListener('scroll', function () {
    alFinal = lista.scrollHeight - lista.scrollTop - lista.clientHeight < 40;
  }, { passive: true });

  function siSigueAlFinal() {
    if (alFinal) bajar();
  }

  // Al cargar la fuente los textos pueden cambiar de alto
  window.addEventListener('load', siSigueAlFinal);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(siSigueAlFinal);

  // Solo se queda al final si ya estaba ahí
  if ('ResizeObserver' in window) {
    new ResizeObserver(siSigueAlFinal).observe(lista);
  }
})();
