// Lista de sugerencias propia para el campo "Nombre o especialidad".
// Las opciones ya vienen en el HTML, en dos grupos:
//   data-grupo="especialidad"  (de usuarios/especialidades.py)
//   data-grupo="nombre"        (especialistas verificados, en orden alfabético)
// Sin JavaScript la lista se queda oculta y el campo es un texto normal.
// El usuario puede ignorar la lista y escribir lo que quiera.
var MAX_NOMBRES = 8; // como mucho 8 nombres a la vez

document.querySelectorAll('[data-sugerencias]').forEach(function (caja) {
  var campo = caja.querySelector('[role="combobox"]');
  var lista = caja.querySelector('[role="listbox"]');
  if (!campo || !lista) return;
  var opciones = Array.prototype.slice.call(lista.querySelectorAll('[role="option"]'));
  var grupos = Array.prototype.slice.call(lista.querySelectorAll('[role="group"]'));
  var visibles = [];   // opciones que se ven ahora, en el orden de la pantalla
  var activa = -1;     // posición (en "visibles") de la opción resaltada

  // Quita acentos y mayúsculas: "Hernández" -> "hernandez"
  function normalizar(texto) {
    return texto.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
  }

  // ¿Aparecen TODAS las palabras escritas? Así "carlos soto" encuentra
  // "Carlos Hernández Soto", igual que la búsqueda del servidor.
  function coincide(texto, palabras) {
    var limpio = normalizar(texto);
    return palabras.every(function (palabra) { return limpio.indexOf(palabra) !== -1; });
  }

  function resaltar(posicion) {
    opciones.forEach(function (opcion) { opcion.setAttribute('aria-selected', 'false'); });
    activa = posicion;
    if (activa < 0) {
      campo.removeAttribute('aria-activedescendant');
      return;
    }
    var opcion = visibles[activa];
    opcion.setAttribute('aria-selected', 'true');
    // Le dice al lector de pantalla cuál opción está resaltada
    campo.setAttribute('aria-activedescendant', opcion.id);
    opcion.scrollIntoView({ block: 'nearest' });
  }

  function cerrar() {
    lista.hidden = true;
    campo.setAttribute('aria-expanded', 'false');
    resaltar(-1);
  }

  // Abre la lista con las opciones que coinciden con lo escrito.
  // Sin texto: solo las especialidades, sin encabezados.
  function abrir() {
    var buscado = normalizar(campo.value);
    var palabras = buscado ? buscado.split(/\s+/) : [];
    var nombres = 0;
    visibles = opciones.filter(function (opcion) {
      var mostrar;
      if (opcion.dataset.grupo === 'nombre') {
        mostrar = buscado !== '' && nombres < MAX_NOMBRES && coincide(opcion.textContent, palabras);
        if (mostrar) nombres++;
      } else {
        mostrar = coincide(opcion.textContent, palabras);
      }
      opcion.hidden = !mostrar;
      return mostrar;
    });

    // Cada grupo se oculta si no le quedó ninguna opción
    grupos.forEach(function (grupo) {
      grupo.hidden = !grupo.querySelector('[role="option"]:not([hidden])');
      var encabezado = grupo.querySelector('[data-encabezado]');
      if (encabezado) encabezado.hidden = buscado === '';
    });

    if (visibles.length === 0) {
      cerrar();
      return;
    }
    lista.hidden = false;
    campo.setAttribute('aria-expanded', 'true');
    resaltar(-1);
  }

  function elegir(opcion) {
    // Se escribe en el campo; al buscar funciona igual que si lo hubiera tecleado
    campo.value = opcion.textContent.trim();
    cerrar();
    campo.focus();
  }

  campo.addEventListener('focus', abrir);
  campo.addEventListener('click', function () { if (lista.hidden) abrir(); });
  campo.addEventListener('input', abrir);

  campo.addEventListener('keydown', function (evento) {
    var abierta = !lista.hidden;
    if (evento.key === 'ArrowDown') {
      evento.preventDefault();
      if (!abierta) { abrir(); if (lista.hidden) return; }
      resaltar(Math.min(activa + 1, visibles.length - 1));
    } else if (evento.key === 'ArrowUp') {
      evento.preventDefault();
      if (abierta) resaltar(Math.max(activa - 1, 0));
    } else if (evento.key === 'Enter') {
      // Con una opción resaltada, Enter la elige. Si no, envía la búsqueda normal.
      if (abierta && activa >= 0) {
        evento.preventDefault();
        elegir(visibles[activa]);
      }
    } else if (evento.key === 'Escape') {
      if (abierta) {
        evento.preventDefault(); // evita que el navegador borre el texto del campo
        cerrar();
      }
    } else if (evento.key === 'Tab') {
      cerrar();
    }
  });

  opciones.forEach(function (opcion) {
    // mousedown + preventDefault: el campo no pierde el foco al tocar una opción
    opcion.addEventListener('mousedown', function (evento) { evento.preventDefault(); });
    opcion.addEventListener('click', function () { elegir(opcion); });
    // Con el ratón encima también se resalta (y queda una sola opción resaltada)
    opcion.addEventListener('mousemove', function () {
      var posicion = visibles.indexOf(opcion);
      if (posicion !== activa) resaltar(posicion);
    });
  });

  // Tocar los encabezados no hace nada y no le quita el foco al campo
  lista.querySelectorAll('[data-encabezado]').forEach(function (encabezado) {
    encabezado.addEventListener('mousedown', function (evento) { evento.preventDefault(); });
  });

  // Clic o toque fuera del campo y de la lista: se cierra
  document.addEventListener('pointerdown', function (evento) {
    if (!caja.contains(evento.target)) cerrar();
  });
});
