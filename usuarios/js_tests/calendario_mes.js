// Prueba de las flechas de mes de static/js/calendario.js con un "documento" falso.
// Se ejecuta con: node usuarios/js_tests/calendario_mes.js  (también la corre Django).
// Sale con código distinto de 0 si algo falla.
var fs = require('fs');
var path = require('path');
var assert = require('assert');

var codigo = fs.readFileSync(path.join(__dirname, '..', '..', 'static', 'js', 'calendario.js'), 'utf8');

function elemento(atributos) {
  var attrs = atributos || {};
  var clases = (attrs.class || '').split(' ').filter(Boolean);
  var oyentes = {};
  var el = {
    hidden: !!attrs.hidden, disabled: false, textContent: attrs.texto || '',
    hijos: {}, izquierda: attrs.izquierda || 0, vistaIzq: 0,
    classList: {
      contains: function (c) { return clases.indexOf(c) !== -1; },
      toggle: function (c, forzar) {
        var i = clases.indexOf(c);
        if (forzar && i === -1) clases.push(c);
        if (!forzar && i !== -1) clases.splice(i, 1);
      },
      add: function (c) { if (clases.indexOf(c) === -1) clases.push(c); },
      remove: function (c) { var i = clases.indexOf(c); if (i !== -1) clases.splice(i, 1); }
    },
    getAttribute: function (n) { return n in attrs ? attrs[n] : null; },
    setAttribute: function (n, v) { attrs[n] = v; },
    removeAttribute: function (n) { delete attrs[n]; },
    addEventListener: function (tipo, f) { (oyentes[tipo] = oyentes[tipo] || []).push(f); },
    click: function () { (oyentes.click || []).forEach(function (f) { f({ preventDefault: function () {} }); }); },
    scrollIntoView: function () {},
    getBoundingClientRect: function () { return { left: el.izquierda - el.vistaIzq, top: attrs.arriba || 0 }; },
    querySelector: function (sel) { return el.hijos[sel] || null; },
    querySelectorAll: function (sel) { return el.hijos[sel] || []; },
    clientWidth: 300, scrollWidth: 2000, scrollLeft: 0
  };
  return el;
}

// dias: [[numero, mes, atiende], ...]. Devuelve la página falsa ya con el script cargado.
function pagina(dias) {
  var raiz = elemento();
  var fila = elemento();
  var anterior = elemento({ hidden: true });
  var siguiente = elemento({ hidden: true });
  var encabezado = elemento({ texto: dias[0][1] });
  var secciones = {};
  var chips = dias.map(function (d, i) {
    var id = 'dia-' + i;
    var chip = elemento({ class: 'calendario-dia' + (d[2] ? '' : ' dia-sin-atencion'),
                          href: '#' + id, 'data-mes': d[1], izquierda: i * 60 });
    var seccion = elemento({ arriba: 500 + i * 300 });
    if (d[2]) seccion.hijos['.calendario-horas'] = elemento();
    secciones[id] = seccion;
    return chip;
  });
  fila.hijos['.calendario-dia'] = chips;
  fila.scrollBy = function (o) {
    chips.forEach(function (c) { c.vistaIzq += o.left; });
    fila.scrollLeft += o.left;
  };
  raiz.hijos['[data-calendario-dias]'] = fila;
  raiz.hijos['[data-mes]'] = encabezado;
  raiz.hijos['[data-dias-anterior]'] = anterior;
  raiz.hijos['[data-dias-siguiente]'] = siguiente;
  var documento = {
    querySelector: function (sel) { return sel === '[data-calendario]' ? raiz : null; },
    getElementById: function (id) { return secciones[id] || null; }
  };
  // "Ventana" falsa: la página está desplazada 100 px y cada sección tiene 12 px de margen
  var ventana = {
    pageYOffset: 100, saltos: [],
    getComputedStyle: function () { return { scrollMarginTop: '12px' }; },
    scrollTo: function (o) { ventana.saltos.push(o.top); }
  };
  new Function('document', 'window', codigo)(documento, ventana);
  return { ventana: ventana, chips: chips, fila: fila, anterior: anterior, siguiente: siguiente, mes: encabezado };
}

function rango(desde, hasta, mes, atiende) {
  var r = [];
  for (var n = desde; n <= hasta; n++) r.push([n, mes, atiende(n)]);
  return r;
}
function todos() { return true; }
function elegido(p) {
  return p.chips.filter(function (c) { return c.classList.contains('es-dia-elegido'); });
}

// 1) Mes actual (noviembre 24-30) y diciembre 1-21 con atención todos los días salvo el 1 y el 2
var dias = rango(24, 30, 'noviembre', todos).concat(
  rango(1, 21, 'diciembre', function (n) { return n > 2; }));
var p = pagina(dias);
assert.strictEqual(p.mes.textContent, 'noviembre');
assert.strictEqual(p.anterior.hidden, true, 'en el mes actual "<" está oculta');
assert.strictEqual(p.siguiente.hidden, false, '">" visible si el mes siguiente tiene días');

// 2) ">" salta al primer día DISPONIBLE de diciembre (el 3), lo elige y cambia el mes
p.siguiente.click();
assert.strictEqual(p.mes.textContent, 'diciembre');
assert.strictEqual(elegido(p).length, 1);
assert.strictEqual(elegido(p)[0], p.chips[7 + 2], 'se eligió el 3 de diciembre');
assert.strictEqual(p.chips[9].getBoundingClientRect().left, 0, 'la tira lo deja al inicio');
assert.strictEqual(p.anterior.hidden, false, '"<" aparece al estar en diciembre');
assert.strictEqual(p.siguiente.hidden, true, 'no hay un mes después de diciembre');

// 2b) Al elegir el día, la página baja para dejar su sección arriba (top 500 + 300 * 9, menos
//     el margen de 12 px, más los 100 px que ya estaba desplazada)
assert.deepStrictEqual(p.ventana.saltos, [500 + 300 * 9 + 100 - 12], 'la sección del día queda arriba');

// 3) "<" regresa al primer día disponible de noviembre (el 24)
p.anterior.click();
assert.strictEqual(p.mes.textContent, 'noviembre');
assert.strictEqual(elegido(p)[0], p.chips[0]);
assert.strictEqual(p.anterior.hidden, true);
assert.strictEqual(p.siguiente.hidden, false);

// 4) Tocar un día de otro mes cambia el encabezado
var antes = p.ventana.saltos.length;
p.chips[12].click();
assert.strictEqual(p.ventana.saltos.length, antes + 1, 'tocar un día también baja a su sección');
assert.strictEqual(p.mes.textContent, 'diciembre');
p.chips[3].click();
assert.strictEqual(p.mes.textContent, 'noviembre');

// 5) Si el mes siguiente no tiene días disponibles, ">" queda oculta
var sinDic = pagina(rango(24, 30, 'noviembre', todos).concat(
  rango(1, 21, 'diciembre', function () { return false; })));
assert.strictEqual(sinDic.siguiente.hidden, true);
assert.strictEqual(sinDic.anterior.hidden, true);

console.log('calendario_mes: ok');
