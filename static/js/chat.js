/*
 * Chat (RF-09): mensajes nuevos sin recargar y contador de caracteres.
 *
 * La plantilla chat/conversacion.html le pasa los datos con atributos data-
 * en la sección [data-chat] (nada fijo aquí):
 *   data-url-nuevos    ruta 'chat_nuevos' de ESTA conversación
 *   data-ultimo        número del último mensaje que ya se ve en la página
 *   data-nombre-otro   nombre de la otra persona (el JSON no trae nombres)
 *
 * Funcionamiento:
 * 1. Cada 1.5 segundos, SOLO mientras la página está visible, pregunta al
 *    servidor por los mensajes con número mayor a data-ultimo.
 * 2. Si hay nuevos, los agrega al final con la misma forma que las burbujas
 *    de la plantilla. Se arman con createElement y textContent: nunca se
 *    inserta HTML, así un mensaje con "<script>" se ve como texto.
 * 3. Si la pestaña se oculta, deja de preguntar; al volver, pregunta de inmediato.
 * 4. Si el servidor responde con error (por ejemplo, la sesión venció), deja
 *    de preguntar. js/sesion.js se encarga de avisar de la sesión.
 * Estas consultas NO renuevan la sesión (usuarios/middleware.py).
 * Sin JavaScript todo funciona: recargar la página muestra los mensajes nuevos.
 */
(function () {
  'use strict';

  var INTERVALO_MS = 1500;

  // ----- Contador "900 / 1000" de la caja de texto: solo se ve desde data-desde -----
  var contador = document.getElementById('contador-mensaje');
  if (contador) {
    var caja = document.getElementById(contador.dataset.campo);
    var cuenta = contador.querySelector('[data-cuenta]');
    if (caja && cuenta) {
      var desde = parseInt(contador.dataset.desde, 10) || 0;
      var actualizar = function () {
        cuenta.textContent = caja.value.length;
        contador.hidden = caja.value.length < desde;
      };
      caja.addEventListener('input', actualizar);
      actualizar();
    }
  }

  // ----- Mensajes nuevos -----
  var seccion = document.querySelector('[data-chat]');
  if (!seccion) return; // conversación nueva: todavía no hay nada que consultar
  var lista = seccion.querySelector('[data-mensajes]');
  var datos = seccion.dataset;
  var ultimo = parseInt(datos.ultimo, 10) || 0;
  var temporizador = null;
  var detenido = false;
  var consultando = false;

  // Al abrir, la lista baja hasta el último mensaje
  lista.scrollTop = lista.scrollHeight;

  function estaAbajo() {
    return lista.scrollHeight - lista.scrollTop - lista.clientHeight < 80;
  }

  function burbuja(mensaje) {
    var item = document.createElement('li');
    item.className = 'chat-burbuja ' + (mensaje.mio ? 'chat-burbuja-mia' : 'chat-burbuja-otro');
    item.id = 'mensaje-' + mensaje.id;

    var texto = document.createElement('p');
    texto.className = 'chat-burbuja-texto';
    texto.textContent = mensaje.texto; // texto, nunca HTML (el CSS respeta los saltos de línea)

    var pie = document.createElement('p');
    pie.className = 'chat-burbuja-pie';
    var autor = document.createElement('span');
    autor.className = 'chat-burbuja-autor';
    autor.textContent = mensaje.mio ? 'Tú' : datos.nombreOtro;
    var hora = document.createElement('time');
    hora.textContent = mensaje.fecha;
    pie.appendChild(autor);
    pie.appendChild(document.createTextNode(' · '));
    pie.appendChild(hora);

    item.appendChild(texto);
    item.appendChild(pie);
    return item;
  }

  function agregar(respuesta) {
    var mensajes = (respuesta && respuesta.mensajes) || [];
    var bajar = estaAbajo();
    mensajes.forEach(function (mensaje) {
      if (mensaje.id <= ultimo || document.getElementById('mensaje-' + mensaje.id)) return;
      lista.appendChild(burbuja(mensaje));
      ultimo = mensaje.id;
    });
    if (mensajes.length && bajar) lista.scrollTop = lista.scrollHeight;
  }

  function detener() {
    detenido = true;
    clearTimeout(temporizador);
  }

  function programar() {
    clearTimeout(temporizador);
    if (!detenido && document.visibilityState === 'visible') {
      temporizador = setTimeout(consultar, INTERVALO_MS);
    }
  }

  function consultar() {
    if (detenido || consultando || document.visibilityState !== 'visible') return;
    consultando = true;
    var url = datos.urlNuevos + '?despues=' + encodeURIComponent(ultimo);
    fetch(url, { credentials: 'same-origin', cache: 'no-store',
                 headers: { 'Accept': 'application/json' } })
      .then(function (respuesta) {
        // Error del servidor, o redirect (la sesión venció y manda a otra página): paramos
        if (!respuesta.ok || respuesta.redirected) {
          detener();
          return null;
        }
        return respuesta.json();
      })
      .then(function (json) {
        consultando = false;
        if (json) agregar(json);
        programar();
      })
      // Sin internet por un momento (o respuesta que no es JSON): se intenta en la siguiente vuelta
      .catch(function () { consultando = false; programar(); });
  }

  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') {
      consultar(); // al volver a la pestaña, pregunta de inmediato
    } else {
      clearTimeout(temporizador);
    }
  });

  programar();
})();
