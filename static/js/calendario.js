// Calendario del perfil público: convierte la lista de días en pestañas.
// Sin JavaScript se ve la lista completa (que se desplaza) y todo funciona igual:
// cada hora es un enlace normal. Este archivo NO consulta al servidor.
(function () {
  var barra = document.querySelector('[data-calendario-dias]');
  var lista = document.querySelector('[data-calendario-lista]');
  if (!barra || !lista) return;

  var pestanas = Array.prototype.slice.call(barra.querySelectorAll('.calendario-dia'));
  if (!pestanas.length) return;

  // Roles para lectores de pantalla: una lista de pestañas con sus paneles
  barra.setAttribute('role', 'tablist');
  barra.setAttribute('aria-label', 'Días disponibles');
  pestanas.forEach(function (pestana) {
    var panel = document.getElementById(pestana.dataset.panel);
    pestana.setAttribute('role', 'tab');
    pestana.setAttribute('aria-controls', panel.id);
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', pestana.id);
    pestana.addEventListener('click', function () { elegir(pestana, false); });
  });

  function elegir(elegida, enfocar) {
    pestanas.forEach(function (pestana) {
      var activa = pestana === elegida;
      pestana.setAttribute('aria-selected', activa ? 'true' : 'false');
      pestana.tabIndex = activa ? 0 : -1; // Tab entra a la pestaña elegida; las flechas cambian
      document.getElementById(pestana.dataset.panel).hidden = !activa;
    });
    // Que la pestaña elegida se vea dentro de la barra que se desliza
    elegida.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    if (enfocar) elegida.focus();
  }

  // Flechas izquierda/derecha, Inicio y Fin para moverse entre días con el teclado
  barra.addEventListener('keydown', function (evento) {
    var actual = pestanas.indexOf(document.activeElement);
    if (actual < 0) return;
    var siguiente = {
      ArrowRight: Math.min(actual + 1, pestanas.length - 1),
      ArrowLeft: Math.max(actual - 1, 0),
      Home: 0,
      End: pestanas.length - 1
    }[evento.key];
    if (siguiente === undefined) return;
    evento.preventDefault();
    elegir(pestanas[siguiente], true);
  });

  barra.hidden = false;
  lista.classList.add('con-pestanas');
  // Al cargar no movemos la página: solo marcamos el primer día
  pestanas.forEach(function (pestana, i) {
    var activa = i === 0;
    pestana.setAttribute('aria-selected', activa ? 'true' : 'false');
    pestana.tabIndex = activa ? 0 : -1;
    document.getElementById(pestana.dataset.panel).hidden = !activa;
  });
})();
