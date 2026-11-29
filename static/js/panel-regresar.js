/* Botón "Regresar" del panel interno (templates/admin/base_site.html).
 *
 * Funciona como el botón "atrás" del navegador, pero SOLO dentro del panel:
 * cada clic vuelve a la página del panel abierta antes, con sus filtros y página.
 * Usa history.back() solo si se cumple todo esto:
 *   - la página anterior (document.referrer) es de ESTE sitio (mismo origen),
 *   - su ruta empieza con la del panel (data-panel, por ejemplo /panel-interno/),
 *   - no es la pantalla de entrar o salir del panel (data-excluir),
 *   - no es esta misma página, y hay una página anterior en el historial,
 *   - esta página NO llegó justo después de guardar o de una acción
 *     (data-recien-enviado): ahí "atrás" devolvería al formulario recién enviado.
 * Si algo no se cumple, el clic sigue el enlace normal (href), que el servidor
 * arma por niveles: detalle -> su lista con filtros; lista -> portada.
 * Sin JavaScript también se usa ese enlace.
 */
(function () {
  'use strict';

  var boton = document.querySelector('[data-panel-regresar]');
  if (!boton) {
    return;
  }

  // Si esta página llegó después de guardar, se anota en su entrada del historial.
  // history.state se conserva al volver a ella con "atrás" o al recargarla.
  if (boton.hasAttribute('data-recien-enviado')) {
    try {
      var estado = history.state && typeof history.state === 'object' ? history.state : {};
      estado.panelRecienEnviado = true;
      history.replaceState(estado, '');
    } catch (error) {
      // Sin historial disponible: se usa el enlace de respaldo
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
    // La misma página (por ejemplo, recargada) no cuenta como "la anterior"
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
