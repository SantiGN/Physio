// Calendario de Agendar cita y del perfil público. Mejora la página; NO consulta al servidor.
// Sin este archivo todo funciona: los días son enlaces que bajan a su sección y cada
// hora libre es un enlace a "Confirmar cita". Con este archivo se agrega:
//   - Elegir una hora (estado "Elegido") y la tarjeta debajo de la leyenda con el botón
//     "Agendar cita". Elegir NO mueve la página (nada de scrollIntoView en vertical).
//   - Agendar cita: flechas para mover la fila de días y el nombre del mes.
//   - Perfil: un día a la vez, con flechas para cambiar de día y para mover las horas.
(function () {
  var raiz = document.querySelector('[data-calendario]');
  if (!raiz) return;

  var barra = document.querySelector('[data-barra-cita]');
  var textoBarra = barra && barra.querySelector('[data-barra-texto]');
  var botonBarra = barra && barra.querySelector('[data-barra-boton]');
  var elegida = null;

  function lista(selector, dentro) {
    return Array.prototype.slice.call((dentro || raiz).querySelectorAll(selector));
  }

  // Hace aparecer un botón de flecha (empiezan ocultos: sin JavaScript no sirven)
  function activar(boton) {
    if (boton) boton.hidden = false;
  }

  // Desplaza una fila de lado; respeta "reducir movimiento" del sistema
  function desplazar(fila, direccion) {
    var suave = !(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    var paso = Math.max(fila.clientWidth * 0.8, 120) * direccion;
    if (fila.scrollBy) {
      fila.scrollBy({ left: paso, behavior: suave ? 'smooth' : 'auto' });
    } else {
      fila.scrollLeft += paso;
    }
  }

  // Deshabilita la flecha cuando ya no hay más para ese lado
  function revisarExtremos(fila, anterior, siguiente) {
    if (anterior) anterior.disabled = fila.scrollLeft <= 0;
    if (siguiente) siguiente.disabled = fila.scrollLeft + fila.clientWidth >= fila.scrollWidth - 1;
  }

  // ===== Tarjeta del horario elegido y estado "Elegido" =====
  var enlacesHora = lista('a.boton-hora');
  if (barra && textoBarra && botonBarra) {
    barra.hidden = false;

    enlacesHora.forEach(function (enlace) {
      enlace.addEventListener('click', function (evento) {
        evento.preventDefault(); // no sale de la página ni la mueve: solo elige
        elegir(enlace);
      });
    });

    // Mientras no haya hora elegida el botón no tiene href (no se puede tocar);
    // esto es por si acaso
    botonBarra.addEventListener('click', function (evento) {
      if (botonBarra.getAttribute('aria-disabled') === 'true') evento.preventDefault();
    });
  }

  function elegir(enlace) {
    if (elegida) {
      elegida.classList.remove('es-elegida');
      elegida.removeAttribute('aria-current');
    }
    elegida = enlace;
    enlace.classList.add('es-elegida');
    enlace.setAttribute('aria-current', 'true');
    textoBarra.textContent = enlace.getAttribute('data-etiqueta') || '';
    botonBarra.href = enlace.href; // el servidor vuelve a revisar esta hora
    botonBarra.removeAttribute('aria-disabled');
    botonBarra.removeAttribute('role');
    // En Agendar cita, el día de la hora elegida queda marcado en la fila de días
    var seccion = enlace.closest ? enlace.closest('.calendario-seccion') : null;
    if (seccion) marcarDia(seccion.id);
  }

  // ===== Agendar cita: fila de días =====
  var filaDias = raiz.querySelector('[data-calendario-dias]');
  var nombreMes = raiz.querySelector('[data-mes]');
  var chips = filaDias ? lista('.calendario-dia', filaDias) : [];

  function marcarDia(id) {
    chips.forEach(function (chip) {
      var es = chip.getAttribute('href') === '#' + id;
      chip.classList.toggle('es-dia-elegido', es);
      if (es) {
        chip.setAttribute('aria-current', 'date');
        if (nombreMes) nombreMes.textContent = chip.getAttribute('data-mes') || '';
        mostrarChip(chip);
      } else {
        chip.removeAttribute('aria-current');
      }
    });
  }

  // Hace visible el día dentro de SU fila moviéndola de lado. Antes se usaba
  // scrollIntoView, que también movía la página hacia arriba al elegir una hora.
  function mostrarChip(chip) {
    if (!filaDias) return;
    // Posición del día medida desde el inicio de la fila (sin importar cuánto se haya movido)
    var inicio = chip.getBoundingClientRect().left - filaDias.getBoundingClientRect().left
      + filaDias.scrollLeft;
    var fin = inicio + chip.offsetWidth;
    if (inicio < filaDias.scrollLeft) {
      filaDias.scrollLeft = inicio;
    } else if (fin > filaDias.scrollLeft + filaDias.clientWidth) {
      filaDias.scrollLeft = fin - filaDias.clientWidth;
    }
  }

  if (filaDias) {
    chips.forEach(function (chip) {
      chip.addEventListener('click', function () {
        marcarDia(chip.getAttribute('href').slice(1));
      });
    });
    var diasAnterior = raiz.querySelector('[data-dias-anterior]');
    var diasSiguiente = raiz.querySelector('[data-dias-siguiente]');
    if (diasAnterior && diasSiguiente) {
      activar(diasAnterior);
      activar(diasSiguiente);
      diasAnterior.addEventListener('click', function () { desplazar(filaDias, -1); });
      diasSiguiente.addEventListener('click', function () { desplazar(filaDias, 1); });
      filaDias.addEventListener('scroll', function () {
        revisarExtremos(filaDias, diasAnterior, diasSiguiente);
      });
      revisarExtremos(filaDias, diasAnterior, diasSiguiente);
    }
  }

  // ===== Perfil: un día a la vez =====
  var paneles = lista('[data-dia-panel]');
  if (paneles.length) {
    var titulo = raiz.querySelector('[data-dia-titulo]');
    var diaAnterior = raiz.querySelector('[data-dia-anterior]');
    var diaSiguiente = raiz.querySelector('[data-dia-siguiente]');
    var franjaAnterior = raiz.querySelector('[data-franja-anterior]');
    var franjaSiguiente = raiz.querySelector('[data-franja-siguiente]');
    var indice = 0;
    paneles.forEach(function (panel, i) { if (!panel.hidden) indice = i; });

    var panelActual = function () { return paneles[indice]; };

    var mostrarDia = function (nuevo) {
      indice = Math.max(0, Math.min(paneles.length - 1, nuevo));
      paneles.forEach(function (panel, i) { panel.hidden = i !== indice; });
      if (titulo) titulo.textContent = panelActual().getAttribute('data-titulo') || '';
      if (diaAnterior) diaAnterior.disabled = indice === 0;
      if (diaSiguiente) diaSiguiente.disabled = indice === paneles.length - 1;
      panelActual().scrollLeft = 0;
      revisarExtremos(panelActual(), franjaAnterior, franjaSiguiente);
    };

    [diaAnterior, diaSiguiente, franjaAnterior, franjaSiguiente].forEach(activar);
    if (diaAnterior) diaAnterior.addEventListener('click', function () { mostrarDia(indice - 1); });
    if (diaSiguiente) diaSiguiente.addEventListener('click', function () { mostrarDia(indice + 1); });
    if (franjaAnterior) franjaAnterior.addEventListener('click', function () { desplazar(panelActual(), -1); });
    if (franjaSiguiente) franjaSiguiente.addEventListener('click', function () { desplazar(panelActual(), 1); });
    paneles.forEach(function (panel) {
      panel.addEventListener('scroll', function () {
        if (panel === panelActual()) revisarExtremos(panel, franjaAnterior, franjaSiguiente);
      });
    });
    mostrarDia(indice);
    activarCuadroMes(function () { return panelActual().getAttribute('data-fecha'); },
      function (fecha) {
        for (var i = 0; i < paneles.length; i++) {
          if (paneles[i].getAttribute('data-fecha') === fecha) { mostrarDia(i); return; }
        }
      });
  }

  // ===== Perfil: cuadro del mes (<dialog>) =====
  // Se abre al tocar el título "Horarios del <día>". Los días que se pueden elegir
  // los decide el servidor (vienen como botones); aquí solo se muestran y se eligen.
  function activarCuadroMes(fechaActual, irAFecha) {
    var abrir = raiz.querySelector('[data-abrir-mes]');
    var dialogo = raiz.querySelector('[data-dialogo-mes]');
    // Navegador sin <dialog>: el título sigue siendo un enlace a "Ver más horarios"
    if (!abrir || !dialogo || typeof dialogo.showModal !== 'function') return;

    var meses = lista('[data-mes-panel]', dialogo);
    var nombreMesDialogo = dialogo.querySelector('[data-mes-nombre]');
    var mesAnterior = dialogo.querySelector('[data-mes-anterior]');
    var mesSiguiente = dialogo.querySelector('[data-mes-siguiente]');
    var cerrar = dialogo.querySelector('[data-cerrar-mes]');
    var diasLibres = lista('button[data-fecha]', dialogo);
    var mesVisible = 0;

    function mostrarMes(nuevo) {
      mesVisible = Math.max(0, Math.min(meses.length - 1, nuevo));
      meses.forEach(function (mes, i) { mes.hidden = i !== mesVisible; });
      if (nombreMesDialogo) nombreMesDialogo.textContent = meses[mesVisible].getAttribute('data-nombre') || '';
      // Con un solo mes no hay flechas; con dos, se apaga la del extremo
      var varios = meses.length > 1;
      mesAnterior.hidden = mesSiguiente.hidden = !varios;
      mesAnterior.disabled = mesVisible === 0;
      mesSiguiente.disabled = mesVisible === meses.length - 1;
    }

    function enfocar(elemento) {
      // preventScroll: abrir y cerrar el cuadro no mueve la página
      try { elemento.focus({ preventScroll: true }); } catch (e) { elemento.focus(); }
    }

    function abrirCuadro() {
      var actual = fechaActual();
      var elegido = null;
      diasLibres.forEach(function (boton) {
        var es = boton.getAttribute('data-fecha') === actual;
        boton.classList.toggle('es-dia-elegido', es);
        if (es) { boton.setAttribute('aria-current', 'date'); elegido = boton; }
        else { boton.removeAttribute('aria-current'); }
      });
      // Empieza en el mes del día que se está viendo
      var mesDelDia = 0;
      meses.forEach(function (mes, i) { if (elegido && mes.contains(elegido)) mesDelDia = i; });
      mostrarMes(mesDelDia);
      dialogo.showModal();
      var visibles = diasLibres.filter(function (b) { return meses[mesVisible].contains(b); });
      enfocar(elegido || visibles[0] || cerrar);
    }

    function cerrarCuadro() {
      if (dialogo.open) dialogo.close();
    }

    abrir.addEventListener('click', function (evento) {
      evento.preventDefault(); // con JavaScript abre el cuadro en vez de ir a Ver más horarios
      abrirCuadro();
    });
    // Al cerrar (X, Esc o tocando fuera) el foco regresa al título
    dialogo.addEventListener('close', function () { enfocar(abrir); });
    cerrar.addEventListener('click', cerrarCuadro);
    // Tocar fuera: el clic cae en el propio <dialog> (su fondo), no en la caja de adentro
    dialogo.addEventListener('click', function (evento) {
      if (evento.target === dialogo) cerrarCuadro();
    });
    // Si la flecha tocada se apaga, el foco pasa a la otra (no se pierde)
    mesAnterior.addEventListener('click', function () {
      mostrarMes(mesVisible - 1);
      if (mesAnterior.disabled) enfocar(mesSiguiente);
    });
    mesSiguiente.addEventListener('click', function () {
      mostrarMes(mesVisible + 1);
      if (mesSiguiente.disabled) enfocar(mesAnterior);
    });
    diasLibres.forEach(function (boton) {
      boton.addEventListener('click', function () {
        irAFecha(boton.getAttribute('data-fecha'));
        cerrarCuadro();
      });
    });
    mostrarMes(0);
  }
})();
