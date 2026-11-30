/*
 * Pantalla de una conversación: mantiene la lista de mensajes en el último mensaje.
 *
 * Solo cuida DÓNDE está el scroll (nada de la lógica del chat: no consulta al servidor ni
 * toca los mensajes; eso es js/chat.js). Se carga solo en templates/chat/conversacion.html.
 *
 * Por qué hace falta: chat.js baja la lista al abrir, pero después pueden cambiar las
 * medidas (llega la tipografía Poppins y los textos se acomodan distinto, el cuadro de
 * escritura crece, en el teléfono sale el teclado...) y el último mensaje quedaría
 * medio escondido. Aquí, mientras la persona no haya subido a leer, la lista sigue al final.
 * Si sube a leer mensajes viejos, no la movemos.
 * Sin JavaScript la pantalla funciona igual (solo abre arriba en vez de abajo).
 */
(function () {
  'use strict';

  var lista = document.querySelector('[data-chat] [data-mensajes]');
  if (!lista) return; // conversación nueva: todavía no hay mensajes

  // ¿Está la lista al final? Empieza que sí: abre en el último mensaje.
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

  // Cuando termina de cargar la página y las tipografías, los textos pueden cambiar de alto
  window.addEventListener('load', siSigueAlFinal);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(siSigueAlFinal);

  // Si cambia el alto de la lista (el teclado del teléfono, el cuadro que crece al escribir,
  // girar el aparato), se queda al final solo si ya estaba ahí
  if ('ResizeObserver' in window) {
    new ResizeObserver(siSigueAlFinal).observe(lista);
  }
})();
