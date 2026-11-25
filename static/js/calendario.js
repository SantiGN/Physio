// Calendario de Agendar cita y del perfil público. Mejora la página; NO consulta al servidor.
// Sin este archivo todo funciona: los días son enlaces que bajan a su sección y cada
// hora libre es un enlace a "Confirmar cita". Con este archivo se agrega:
//   - Elegir una hora (estado "Elegido") y la barra de abajo con el botón "Solicitar cita".
//   - Agendar cita: "<" y ">" saltan al primer día disponible del mes anterior o
//     siguiente (lo eligen, mueven la tira y cambian el nombre del mes).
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

  // ===== Barra de abajo y estado "Elegido" =====
  var enlacesHora = lista('a.boton-hora');
  if (barra && textoBarra && botonBarra) {
    barra.hidden = false;

    enlacesHora.forEach(function (enlace) {
      enlace.addEventListener('click', function (evento) {
        evento.preventDefault(); // no sale de la página: solo elige
        elegir(enlace);
      });
    });

    // Mientras no haya hora elegida, el botón no hace nada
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
    botonBarra.href = enlace.href;
    botonBarra.removeAttribute('aria-disabled');
    // En Agendar cita, el día de la hora elegida queda marcado en la fila de días
    var seccion = enlace.closest ? enlace.closest('.calendario-seccion') : null;
    if (seccion) marcarDia(seccion.id);
  }

  // ===== Agendar cita: fila de días =====
  var filaDias = raiz.querySelector('[data-calendario-dias]');
  var nombreMes = raiz.querySelector('[data-mes]');
  var chips = filaDias ? lista('.calendario-dia', filaDias) : [];
  var mesAnterior = raiz.querySelector('[data-dias-anterior]');
  var mesSiguiente = raiz.querySelector('[data-dias-siguiente]');
  var flechasMes = false; // se vuelve true cuando las flechas ya están activas

  function mesDe(chip) { return chip.getAttribute('data-mes') || ''; }

  // ¿El día tiene horarios? Atiende y su sección trae la lista de horas.
  function tieneHorarios(chip) {
    if (chip.classList.contains('dia-sin-atencion')) return false;
    var seccion = document.getElementById(chip.getAttribute('href').slice(1));
    return !!(seccion && seccion.querySelector('.calendario-horas'));
  }

  // Primer día disponible del mes vecino al del encabezado (direccion -1 o 1).
  // Solo cuenta lo que hay en la tira (el límite de 28 días). Sin día: null.
  function primerDiaDelMesVecino(direccion) {
    var actual = nombreMes ? nombreMes.textContent.trim() : '';
    var posiciones = chips.map(mesDe);
    var vecino = direccion < 0
      ? posiciones.indexOf(actual) - 1
      : posiciones.lastIndexOf(actual) + 1;
    if (posiciones.indexOf(actual) === -1 || vecino < 0 || vecino >= chips.length) return null;
    var mes = posiciones[vecino];
    return chips.filter(function (chip) {
      return mesDe(chip) === mes && tieneHorarios(chip);
    })[0] || null;
  }

  // Cada flecha se oculta si ese mes no tiene días disponibles
  // (en el mes actual, "<" no tiene a dónde ir).
  function revisarFlechasMes() {
    if (!flechasMes) return;
    mesAnterior.hidden = !primerDiaDelMesVecino(-1);
    mesSiguiente.hidden = !primerDiaDelMesVecino(1);
  }

  function sinMovimiento() {
    return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  }

  // Mueve solo la tira de días (de lado) para que el día elegido se vea; no mueve la página
  function verEnTira(chip) {
    var tira = filaDias.getBoundingClientRect();
    var caja = chip.getBoundingClientRect();
    var ajuste = 0;
    if (caja.left < tira.left) ajuste = caja.left - tira.left;
    else if (caja.right > tira.right) ajuste = caja.right - tira.right;
    if (ajuste) filaDias.scrollLeft += ajuste;
  }

  // Baja la página para que la sección del día quede arriba, con scroll suave
  function irASeccion(id) {
    var seccion = document.getElementById(id);
    if (!seccion) return;
    var margen = parseFloat(window.getComputedStyle(seccion).scrollMarginTop) || 0;
    var arriba = seccion.getBoundingClientRect().top + window.pageYOffset - margen;
    window.scrollTo({ top: Math.max(0, arriba), behavior: sinMovimiento() ? 'auto' : 'smooth' });
  }

  function marcarDia(id) {
    chips.forEach(function (chip) {
      var es = chip.getAttribute('href') === '#' + id;
      chip.classList.toggle('es-dia-elegido', es);
      if (es) {
        chip.setAttribute('aria-current', 'date');
        // Al tocar un día de otro mes, el encabezado cambia a ese mes
        if (nombreMes) nombreMes.textContent = mesDe(chip);
        revisarFlechasMes();
        verEnTira(chip);
      } else {
        chip.removeAttribute('aria-current');
      }
    });
  }

  // "<" y ">": saltan al primer día disponible del mes anterior o siguiente.
  // Lo seleccionan (igual que tocarlo: cambia el mes y baja a sus horarios) y
  // dejan ese día al inicio de la tira.
  function irAlMes(direccion) {
    var destino = primerDiaDelMesVecino(direccion);
    if (!destino) return;
    destino.click();
    var suave = !sinMovimiento();
    var izquierda = destino.getBoundingClientRect().left - filaDias.getBoundingClientRect().left;
    if (filaDias.scrollBy) filaDias.scrollBy({ left: izquierda, behavior: suave ? 'smooth' : 'auto' });
    else filaDias.scrollLeft += izquierda;
  }

  if (filaDias) {
    chips.forEach(function (chip) {
      chip.addEventListener('click', function (evento) {
        var id = chip.getAttribute('href').slice(1);
        evento.preventDefault(); // el salto lo hacemos nosotros, suave y sin que se encimen
        marcarDia(id);
        irASeccion(id);
      });
    });
    if (mesAnterior && mesSiguiente) {
      activar(mesAnterior);
      activar(mesSiguiente);
      flechasMes = true;
      mesAnterior.addEventListener('click', function () { irAlMes(-1); });
      mesSiguiente.addEventListener('click', function () { irAlMes(1); });
      revisarFlechasMes();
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
  }
})();
