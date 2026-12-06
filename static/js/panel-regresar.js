/* "Regresar" del panel: usa history.back() solo si la página anterior es del panel
   (mismo origen, sin entrar/salir), no es esta misma y esta no llegó justo después de
   guardar (volvería al formulario). Si no, sigue el enlace del servidor por niveles. */
(function () {
  'use strict';

  var boton = document.querySelector('[data-panel-regresar]');
  if (!boton) {
    return;
  }

  // history.state se conserva al volver con "atrás" o al recargar.
  if (boton.hasAttribute('data-recien-enviado')) {
    try {
      var estado = history.state && typeof history.state === 'object' ? history.state : {};
      estado.panelRecienEnviado = true;
      history.replaceState(estado, '');
    } catch (error) {
    }
  }

  function recienEnviado() {
    try {
      return Boolean(history.state && history.state.panelRecienEnviado);
    } catch (error) {
      return true;
    }
  }

  function anteriorEsDelPanel() {
    if (recienEnviado() || history.length < 2 || !document.referrer) {
      return false;
    }
    var anterior;
    try {
      anterior = new URL(document.referrer);
    } catch (error) {
      return false;
    }
    var panel = boton.getAttribute('data-panel') || '';
    var excluidas = (boton.getAttribute('data-excluir') || '').split(' ');
    if (anterior.origin !== window.location.origin || !panel ||
        anterior.pathname.indexOf(panel) !== 0 ||
        anterior.pathname.indexOf('..') !== -1 ||
        excluidas.indexOf(anterior.pathname) !== -1) {
      return false;
    }
    // Recargada no cuenta como "la anterior"
    return anterior.pathname + anterior.search !==
      window.location.pathname + window.location.search;
  }

  boton.addEventListener('click', function (evento) {
    if (anteriorEsDelPanel()) {
      evento.preventDefault();
      history.back();
    }
  });
})();
