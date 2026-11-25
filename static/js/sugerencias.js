// Lista de sugerencias propia para el campo de búsqueda.
// Las opciones ya vienen en el HTML, en tres grupos (solo de especialistas verificados):
//   data-grupo="especialidad"  Especialidades
//   data-grupo="nombre"        Especialistas (solo el nombre)
//   data-grupo="lugar"         Lugares (estado o municipio)
// Se muestran desde 2 letras, máximo 5 por grupo. Al elegir una se aplica el
// filtro correspondiente y se envía la búsqueda.
// Sin JavaScript la lista se queda oculta y el campo es un texto normal.
var MAX_POR_GRUPO = 5; // como mucho 5 sugerencias por grupo
var MIN_LETRAS = 2;    // se sugiere desde 2 letras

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

  // "CDMX" y "Ciudad de México" son lo mismo
  function palabrasDe(texto) {
    var limpio = ' ' + normalizar(texto).replace(/\s+/g, ' ') + ' ';
    limpio = limpio.replace(/ cdmx /g, ' ciudad de mexico ').trim();
    return limpio ? limpio.split(' ') : [];
  }

  // ¿Aparecen TODAS las palabras escritas?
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

  // Abre la lista con las opciones que coinciden con lo escrito (desde 2 letras)
  function abrir() {
    var buscado = normalizar(campo.value);
    var palabras = palabrasDe(campo.value);
    var cuenta = {};
    visibles = opciones.filter(function (opcion) {
      var grupo = opcion.dataset.grupo;
      var texto = opcion.dataset.buscar || opcion.textContent;
      var mostrar = buscado.length >= MIN_LETRAS && (cuenta[grupo] || 0) < MAX_POR_GRUPO &&
        coincide(texto, palabras);
      if (mostrar) cuenta[grupo] = (cuenta[grupo] || 0) + 1;
      opcion.hidden = !mostrar;
      return mostrar;
    });

    // Cada grupo (con su título) se oculta si no le quedó ninguna opción
    grupos.forEach(function (grupo) {
      grupo.hidden = !grupo.querySelector('[role="option"]:not([hidden])');
    });

    if (visibles.length === 0) {
      cerrar();
      return;
    }
    lista.hidden = false;
    campo.setAttribute('aria-expanded', 'true');
    resaltar(-1);
  }

  // Cambia un selector y avisa (así ubicacion.js actualiza la lista que sigue)
  function poner(id, valor) {
    var selector = document.getElementById(id);
    if (!selector) return;
    selector.value = valor;
    selector.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function elegir(opcion) {
    var grupo = opcion.dataset.grupo;
    if (grupo === 'nombre') {
      campo.value = opcion.textContent.trim();
    } else {
      // Especialidad o lugar: se aplica como filtro y el texto se limpia
      campo.value = '';
      if (grupo === 'especialidad') {
        poner('id_especialidad', opcion.dataset.especialidad);
      } else {
        poner('id_estado', opcion.dataset.estado);
        poner('id_ciudad', opcion.dataset.ciudad);
        poner('id_municipio', opcion.dataset.municipio);
      }
    }
    cerrar();
    if (campo.form) {
      if (campo.form.requestSubmit) campo.form.requestSubmit();
      else campo.form.submit();
    }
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
