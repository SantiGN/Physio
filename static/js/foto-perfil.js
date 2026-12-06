/* Vista previa de la foto antes de guardar. El servidor revisa el archivo de verdad. */
(function () {
  var raiz = document.querySelector('[data-foto-edicion]');
  if (!raiz) return;
  var entrada = raiz.querySelector('[data-foto-input]');
  var cuadro = raiz.querySelector('[data-foto-cuadro]');
  var guardar = raiz.querySelector('[data-foto-guardar]');
  var descartar = null;
  // Sin foto guardada, "Quitar foto" solo descarta la elegida.
  if (raiz.querySelector('[data-foto-form]').getAttribute('data-tiene-foto') === 'no') {
    descartar = document.createElement('button');
    descartar.type = 'button';
    descartar.className = 'boton boton-contorno-claro';
    descartar.textContent = 'Quitar foto';
    descartar.hidden = true;
    guardar.insertAdjacentElement('afterend', descartar);
  }
  var estado = raiz.querySelector('[data-foto-estado]');
  var original = cuadro.innerHTML;
  var direccion = null;

  guardar.hidden = true;

  function soltar() {
    if (direccion) { URL.revokeObjectURL(direccion); direccion = null; }
  }

  function restaurar(mensaje) {
    soltar();
    entrada.value = '';
    cuadro.innerHTML = original;
    guardar.hidden = true;
    if (descartar) descartar.hidden = true;
    estado.textContent = mensaje || '';
  }

  entrada.addEventListener('change', function () {
    var archivo = entrada.files && entrada.files[0];
    if (!archivo) { restaurar(''); return; }
    if (archivo.type !== 'image/jpeg' && archivo.type !== 'image/png') {
      restaurar('Elige una imagen JPG o PNG.'); return;
    }
    if (archivo.size > 5 * 1024 * 1024) {
      restaurar('La foto pesa más de 5 MB. Elige una más ligera.'); return;
    }
    soltar();
    direccion = URL.createObjectURL(archivo);
    var imagen = document.createElement('img');
    imagen.className = 'perfil-iniciales foto-perfil';
    imagen.src = direccion;
    imagen.alt = 'Vista previa de tu nueva foto';
    imagen.width = 96;
    imagen.height = 96;
    cuadro.replaceChildren(imagen);
    guardar.hidden = false;
    if (descartar) descartar.hidden = false;
    estado.textContent = 'Vista previa. Pulsa "Guardar foto" para usarla.';
  });

  if (descartar) {
    descartar.addEventListener('click', function () {
      restaurar('');
      entrada.focus(); // el botón se oculta: el foco pasa a "Cambiar foto"
    });
  }
})();
