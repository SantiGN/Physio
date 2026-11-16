// Botón con icono de ojo para mostrar u ocultar la contraseña.
// El botón empieza oculto: solo aparece si el navegador tiene JavaScript.
document.querySelectorAll('[data-mostrar-contrasena]').forEach(function (boton) {
  var campo = document.getElementById(boton.dataset.mostrarContrasena);
  if (!campo) return;
  var iconoMostrar = boton.querySelector('[data-icono="mostrar"]');
  var iconoOcultar = boton.querySelector('[data-icono="ocultar"]');

  boton.hidden = false;
  boton.addEventListener('click', function () {
    var ahoraVisible = campo.type === 'password'; // estaba oculta: la mostramos
    campo.type = ahoraVisible ? 'text' : 'password';
    iconoMostrar.hidden = ahoraVisible;
    iconoOcultar.hidden = !ahoraVisible;
    boton.setAttribute('aria-label', ahoraVisible ? 'Ocultar contraseña' : 'Mostrar contraseña');
    boton.setAttribute('aria-pressed', String(ahoraVisible));
  });
});
