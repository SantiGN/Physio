/* Chat (RF-09): mensajes nuevos sin recargar y contador de caracteres.
   Pregunta cada 1.5 s solo con la página visible y deja de preguntar si hay error (la
   sesión la avisa sesion.js). Los mensajes se arman con createElement y textContent:
   nunca se inserta HTML. Estas consultas no renuevan la sesión. */
(function () {
  'use strict';

  var INTERVALO_MS = 1500;

  // Contador: solo se ve desde data-desde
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

  var seccion = document.querySelector('[data-chat]');
  if (!seccion) return;
  var lista = seccion.querySelector('[data-mensajes]');
  var datos = seccion.dataset;
  var ultimo = parseInt(datos.ultimo, 10) || 0;
  var temporizador = null;
  var detenido = false;
  var consultando = false;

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
    texto.textContent = mensaje.texto; // texto, nunca HTML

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
        // Error o redirect (la sesión venció): se deja de preguntar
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
      // Sin internet o respuesta que no es JSON: se intenta en la siguiente vuelta
      .catch(function () { consultando = false; programar(); });
  }

  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') {
      consultar();
    } else {
      clearTimeout(temporizador);
    }
  });

  programar();
})();
