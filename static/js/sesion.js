/*
 * Cierre de sesión por inactividad sin recargar la página (RNF-12).
 *
 * includes/sesion_script.html (usado por base.html y por el admin) carga este
 * archivo SOLO si hay sesión iniciada, y le pasa todo
 * con atributos data- en la etiqueta <script> (nada fijo aquí):
 *   data-minutos       minutos de inactividad permitidos (SESION_INACTIVIDAD_MINUTOS)
 *   data-url-estado    ruta 'sesion_estado'  -> {"activa": true/false, "segundos_restantes": N}
 *   data-url-renovar   ruta 'sesion_renovar' -> POST del botón "Seguir conectado"
 *   data-url-expirada  ruta 'sesion_expirada'
 *   data-csrf          token CSRF para el POST
 *
 * Funcionamiento:
 * 1. Al cargar, programa una revisión un poco antes de que venza la sesión
 *    (2 minutos antes, o a la mitad si el tiempo total es menor).
 * 2. En cada revisión pregunta al servidor cuánto falta. Así se entera si se
 *    usó otra pestaña (el tiempo se renovó) y quita el aviso.
 * 3. Si falta poco, muestra el aviso "Seguir conectado" y revisa otra vez al vencer.
 * 4. Si ya venció, manda a Sesión expirada con ?next=<página actual>
 *    (el servidor valida que next sea una ruta de este sitio).
 * No guarda nada en el navegador ni pone datos personales en la dirección.
 */
(function () {
  'use strict';

  var datos = document.currentScript.dataset;
  var minutos = parseFloat(datos.minutos);
  if (!(minutos > 0)) return;

  var limiteMs = minutos * 60 * 1000;
  var avisoMs = Math.min(2 * 60 * 1000, limiteMs / 2); // cuánto antes se avisa
  var MARGEN_MS = 1000;      // esperamos 1 s de más para no preguntar justo en el límite
  var REINTENTO_MS = 30000;  // si falla la red, volvemos a intentar en 30 s
  var temporizador = null;
  var aviso = null;

  // ----- Temporizador -----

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

  // ----- Aviso "Tu sesión se cerrará pronto" -----
  // Se arma con createElement y textContent: nunca insertamos HTML.

  function crearAviso() {
    var caja = document.createElement('div');
    caja.className = 'aviso-sesion';
    caja.setAttribute('role', 'alert');

    var texto = document.createElement('p');
    texto.textContent = 'Tu sesión se cerrará pronto por inactividad';

    var boton = document.createElement('button');
    boton.type = 'button';
    boton.className = 'aviso-sesion-boton'; // estilo en css/sesion.css (sirve también en el admin)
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
