// Filtros en cascada Estado -> Ciudad -> Municipio, con lugares que vienen en la página
// (json_script), sin rutas JSON. El servidor valida todo otra vez.
(function () {
  'use strict';

  var datos = document.getElementById('datos-ubicaciones');
  var estado = document.getElementById('id_estado');
  var ciudad = document.getElementById('id_ciudad');
  var municipio = document.getElementById('id_municipio');
  if (!datos || !estado || !ciudad || !municipio) return;

  var ubicaciones = JSON.parse(datos.textContent);

  // Igual que normalizar_texto() en usuarios/models.py
  function normalizar(texto) {
    return (texto || '').normalize('NFD').replace(/[̀-ͯ]/g, '')
      .toLowerCase().split(/\s+/).filter(Boolean).join(' ');
  }

  function coincide(valor, elegido) {
    return !elegido || normalizar(valor) === normalizar(elegido);
  }

  // Igual que el servidor
  function sinRepetirEnOrden(valores) {
    var porClave = {};
    valores.forEach(function (valor) {
      var clave = normalizar(valor);
      if (clave && !(clave in porClave)) porClave[clave] = valor;
    });
    return Object.keys(porClave).sort().map(function (clave) { return porClave[clave]; });
  }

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
