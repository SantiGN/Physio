// Filtros en cascada del buscador: Estado -> Ciudad -> Municipio.
// Los lugares vienen en la página (json_script "datos-ubicaciones") como
// [estado, ciudad, municipio], solo de perfiles verificados. No hay rutas JSON.
// - Al cambiar el estado, la lista de ciudades muestra solo las de ese estado.
// - Al cambiar la ciudad, la lista de municipios muestra solo los de esa ciudad.
// Si lo elegido ya no está en la nueva lista, vuelve a "Todas"/"Todos".
// El servidor valida todo otra vez: esto solo ayuda a elegir.
(function () {
  'use strict';

  var datos = document.getElementById('datos-ubicaciones');
  var estado = document.getElementById('id_estado');
  var ciudad = document.getElementById('id_ciudad');
  var municipio = document.getElementById('id_municipio');
  if (!datos || !estado || !ciudad || !municipio) return;

  var ubicaciones = JSON.parse(datos.textContent);

  // Igual que normalizar_texto() en usuarios/models.py: sin acentos ni mayúsculas
  function normalizar(texto) {
    return (texto || '').normalize('NFD').replace(/[̀-ͯ]/g, '')
      .toLowerCase().split(/\s+/).filter(Boolean).join(' ');
  }

  function coincide(valor, elegido) {
    return !elegido || normalizar(valor) === normalizar(elegido);
  }

  // Sin vacíos ni repetidos, en orden alfabético (igual que el servidor)
  function sinRepetirEnOrden(valores) {
    var porClave = {};
    valores.forEach(function (valor) {
      var clave = normalizar(valor);
      if (clave && !(clave in porClave)) porClave[clave] = valor;
    });
    return Object.keys(porClave).sort().map(function (clave) { return porClave[clave]; });
  }

  // Cambia las opciones del selector y deja la primera ("Todas"/"Todos")
  function llenar(selector, valores) {
    var elegido = selector.value;
    while (selector.options.length > 1) selector.remove(1);
    valores.forEach(function (valor) {
      selector.add(new Option(valor, valor)); // new Option escribe texto, no HTML
    });
    selector.value = valores.indexOf(elegido) !== -1 ? elegido : '';
  }

  function actualizarMunicipios() {
    llenar(municipio, sinRepetirEnOrden(ubicaciones.filter(function (u) {
      return coincide(u[0], estado.value) && coincide(u[1], ciudad.value);
    }).map(function (u) { return u[2]; })));
  }

  function actualizarCiudades() {
    llenar(ciudad, sinRepetirEnOrden(ubicaciones.filter(function (u) {
      return coincide(u[0], estado.value);
    }).map(function (u) { return u[1]; })));
    actualizarMunicipios();
  }

  estado.addEventListener('change', actualizarCiudades);
  ciudad.addEventListener('change', actualizarMunicipios);
})();
