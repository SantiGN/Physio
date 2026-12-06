/* Cierre de sesión por inactividad sin recargar (RNF-12).
   Revisa un poco antes de que venza y pregunta al servidor, así se entera si otra pestaña
   renovó el tiempo. Al vencer manda a Sesión expirada con ?next= (el servidor lo valida).
   No guarda nada en el navegador ni pone datos personales en la dirección. */
(function () {
  'use strict';

  var datos = document.currentScript.dataset;
  var minutos = parseFloat(datos.minutos);
  if (!(minutos > 0)) return;

  var limiteMs = minutos * 60 * 1000;
  var avisoMs = Math.min(2 * 60 * 1000, limiteMs / 2);
  var MARGEN_MS = 1000;      // 1 s de más para no preguntar justo en el límite
  var REINTENTO_MS = 30000;  // si falla la red, se reintenta en 30 s
  var temporizador = null;
  var aviso = null;

  function programar(segundosRestantes) {
    clearTimeout(temporizador);
    var restanteMs = segundosRestantes * 1000;
    if (restanteMs > avisoMs) {
      ocultarAviso();
      temporizador = setTimeout(revisar, restanteMs - avisoMs);
    } else {
      mostrarAviso();
      temporizador = setTimeout(revisar, restanteMs + MARGEN_MS);
    }
  }

  function atender(estado) {
    if (estado && estado.activa) {
      programar(estado.segundos_restantes);
    } else {
      irASesionExpirada();
    }
  }

  function reintentar() {
    clearTimeout(temporizador);
    temporizador = setTimeout(revisar, REINTENTO_MS);
  }

  function leerJson(respuesta) {
    // 401 también trae JSON ({"activa": false}); otros errores se reintentan
    if (!respuesta.ok && respuesta.status !== 401) throw new Error(respuesta.status);
    return respuesta.json();
  }

  function revisar() {
    fetch(datos.urlEstado, { credentials: 'same-origin', cache: 'no-store' })
      .then(leerJson)
      .then(atender)
      .catch(reintentar);
  }

  function renovar() {
    fetch(datos.urlRenovar, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRFToken': datos.csrf },
    })
      .then(leerJson)
      .then(atender)
      .catch(reintentar);
  }

  function irASesionExpirada() {
    var actual = window.location.pathname + window.location.search;
    window.location.assign(datos.urlExpirada + '?next=' + encodeURIComponent(actual));
  }

  // Se arma con createElement y textContent: nunca se inserta HTML.

  function crearAviso() {
    var caja = document.createElement('div');
    caja.className = 'aviso-sesion';
    caja.setAttribute('role', 'alert');

    var texto = document.createElement('p');
    texto.textContent = 'Tu sesión se cerrará pronto por inactividad';

    var boton = document.createElement('button');
    boton.type = 'button';
    boton.className = 'aviso-sesion-boton'; // en css/sesion.css (sirve también en el panel)
    boton.textContent = 'Seguir conectado';
    boton.addEventListener('click', renovar);

    caja.appendChild(texto);
    caja.appendChild(boton);
    caja.hidden = true;
    document.body.appendChild(caja);
    return caja;
  }

  function mostrarAviso() {
    if (!aviso) aviso = crearAviso();
    aviso.hidden = false;
  }

  function ocultarAviso() {
    if (aviso) aviso.hidden = true;
  }

  programar(limiteMs / 1000);
})();
