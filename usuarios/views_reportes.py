"""Pantallas para reportar a un usuario (RF-18). Las reglas están en usuarios/reportes.py.

Rutas (usuarios/urls.py):
  /reportar/especialista/<perfil>/   menú "⋯ > Reportar" del perfil público   'reportar_especialista'
  /reportar/chat/<conversación>/     botón "!" de la conversación              'reportar_chat'

- Piden sesión: sin ella, Django manda a Entrar y luego regresa aquí.
- Aceptan hasta 3 fotos de evidencia (opcionales): la misma revisión y el mismo almacén
  privado que las fotos de Ayuda (forms_ayuda.ImagenesLimpiasField, ImagenIncidencia).
  Solo las ven Soporte y el administrador (views_ayuda.imagen_incidencia).
- El perfil debe ser público (verificado y activo) y la conversación, del
  usuario (si no, 404). A quién se reporta lo decide el servidor, nunca el formulario.
  /reportar/enviado/                 confirmación con el folio                  'reporte_enviado'
- Al enviar, el folio y el origen se guardan en la sesión y la confirmación
  los muestra una vez. "Regresar" vuelve al chat o al perfil (url_regreso).
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.decorators.cache import never_cache

from . import chat, reportes
from .forms_ayuda import ReporteUsuarioForm
from .models import Incidencia
from .views import perfiles_publicos

# Clave de la sesión con los datos de la confirmación: folio, origen y número
CLAVE_REPORTE = 'reporte_enviado'


def url_regreso(usuario, origen, pk):
    """A dónde lleva "Regresar": SOLO a uno de dos lugares (lista cerrada).

      'chat'   -> esa conversación, si el usuario participa en ella
      'perfil' -> ese perfil público, si sigue siendo público
    Cualquier otra cosa (origen desconocido, conversación ajena, perfil que ya
    no es público) lleva al inicio. La dirección siempre se arma con reverse(),
    nunca se toma una URL escrita por alguien.
    """
    if not isinstance(pk, int):
        return reverse('inicio')
    if origen == Incidencia.OrigenReporte.CHAT and chat.conversacion_de(usuario, pk):
        return reverse('chat_conversacion', args=[pk])
    if origen == Incidencia.OrigenReporte.PERFIL and perfiles_publicos().filter(pk=pk).exists():
        return reverse('perfil_especialista', args=[pk])
    return reverse('inicio')


class ReportarMixin(LoginRequiredMixin, View):
    """Lo común: mostrar el formulario y guardar. Cada ruta dice a quién se reporta."""

    template_name = 'reportes/reportar.html'
    conversacion = None

    def objetivo(self):
        """Debe llenar self.reportado, self.url_regresar y, si aplica, self.conversacion."""
        raise NotImplementedError

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.objetivo()
        return super().dispatch(request, *args, **kwargs)

    def mostrar(self, form, status=200):
        return render(self.request, self.template_name, {
            'form': form,
            'reportado': self.reportado,
            'desde_chat': self.conversacion is not None,
            'url_regresar': self.url_regresar,
            'max_descripcion': Incidencia.MAX_DESCRIPCION,
        }, status=status)

    def get(self, request, *args, **kwargs):
        try:
            reportes.revisar(request.user, self.reportado)  # aviso temprano
        except reportes.NoSePuedeReportar as aviso:
            messages.info(request, str(aviso))
            return redirect(self.url_regresar)
        return self.mostrar(ReporteUsuarioForm())

    def post(self, request, *args, **kwargs):
        # Antes de abrir ninguna foto con Pillow: si ya no puede reportar (límite del día o
        # reporte repetido) se responde sin revisar los archivos (así no se gasta trabajo).
        try:
            reportes.revisar(request.user, self.reportado)
        except reportes.NoSePuedeReportar as aviso:
            form = ReporteUsuarioForm(request.POST)  # sin FILES: no se revisan fotos
            form.is_valid()
            form.add_error(None, str(aviso))
            return self.mostrar(
                form, status=429 if isinstance(aviso, reportes.LimiteDeReportes) else 409)
        form = ReporteUsuarioForm(request.POST, request.FILES)
        if not form.is_valid():
            return self.mostrar(form, status=400)
        try:
            incidencia = reportes.reportar(
                request.user, self.reportado, form.cleaned_data['motivo'],
                form.cleaned_data['descripcion'], conversacion=self.conversacion,
                imagenes=form.cleaned_data['imagenes'])
        except reportes.LimiteDeReportes as aviso:
            form.add_error(None, str(aviso))
            return self.mostrar(form, status=429)
        except reportes.NoSePuedeReportar as aviso:
            form.add_error(None, str(aviso))
            return self.mostrar(form, status=409)
        # El folio y desde dónde se reportó van en la sesión (no en la dirección):
        # nadie puede ver la confirmación de otra persona cambiando un número, y
        # la confirmación los muestra una sola vez.
        request.session[CLAVE_REPORTE] = {
            'folio': incidencia.folio,
            'origen': incidencia.origen_reporte,
            'pk': self.origen_pk,
        }
        return redirect('reporte_enviado')


class ReportarEspecialistaView(ReportarMixin):
    """Desde el menú "⋯" del perfil público. Perfil no público: 404."""

    def objetivo(self):
        perfil = get_object_or_404(perfiles_publicos(), pk=self.kwargs['pk'])
        self.reportado = perfil.usuario
        self.origen_pk = perfil.pk
        self.url_regresar = url_regreso(self.request.user, Incidencia.OrigenReporte.PERFIL,
                                        perfil.pk)


class ReportarChatView(ReportarMixin):
    """Desde el botón "!" de una conversación: se reporta a la OTRA persona.

    Solo un participante puede hacerlo; cualquier otro recibe 404. La incidencia
    guarda la conversación para que el Administrador pueda revisarla.
    """

    def objetivo(self):
        conversacion = chat.conversacion_de(self.request.user, self.kwargs['pk'])
        if conversacion is None:
            raise Http404
        self.conversacion = conversacion
        self.reportado = conversacion.otro(self.request.user)
        self.origen_pk = conversacion.pk
        self.url_regresar = url_regreso(self.request.user, Incidencia.OrigenReporte.CHAT,
                                        conversacion.pk)


@never_cache
@login_required
def reporte_enviado(request):
    """"Recibimos tu reporte": folio y Regresar al chat o al perfil de donde se reportó.

    Los datos salen de la sesión y se borran al mostrarlos (se ve una sola vez).
    Sin datos (por ejemplo, al recargar), lleva al inicio.
    """
    datos = request.session.pop(CLAVE_REPORTE, None)
    if not isinstance(datos, dict) or not datos.get('folio'):
        return redirect('inicio')
    url = url_regreso(request.user, datos.get('origen'), datos.get('pk'))
    if url.startswith(reverse('chat')):
        texto = 'Regresar al chat'
    elif url == reverse('inicio'):
        texto = 'Ir al inicio'
    else:
        texto = 'Regresar al perfil'
    return render(request, 'reportes/enviado.html', {
        'folio': datos['folio'], 'url_regresar': url, 'texto_regresar': texto,
    })
