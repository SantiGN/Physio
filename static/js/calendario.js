// Calendario de Agendar cita y del perfil. No consulta al servidor.
// Sin este archivo todo funciona: cada hora libre es un enlace a "Confirmar cita".
// Elegir una hora no mueve la página (nada de scrollIntoView ni scrollTo).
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

  // Empiezan ocultos: sin JavaScript no sirven
  function activar(boton) {
    if (boton) boton.hidden = false;
  }

  // Respeta "reducir movimiento" del sistema
  function desplazar(fila, direccion) {
    var suave = !(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    var paso = Math.max(fila.clientWidth * 0.8, 120) * direccion;
    if (fila.scrollBy) {
      fila.scrollBy({ left: paso, behavior: suave ? 'smooth' : 'auto' });
    } else {
      fila.scrollLeft += paso;
    }
  }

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

  // Cuadro del mes (<dialog>). Los días que se pueden elegir los decide el servidor.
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
      evento.preventDefault();
      abrirCuadro();
    });
    // Al cerrar, el foco regresa al título
    dialogo.addEventListener('close', function () { enfocar(abrir); });
    cerrar.addEventListener('click', cerrarCuadro);
    // Tocar fuera: el clic cae en el propio <dialog>, no en la caja de adentro
    dialogo.addEventListener('click', function (evento) {
      if (evento.target === dialogo) cerrarCuadro();
    });
    // Si la flecha tocada se apaga, el foco pasa a la otra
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
