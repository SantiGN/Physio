"""Ayuda (pública, sin sesión) y panel de Soporte.

Ayuda:
- Menú "¿Con qué necesitas ayuda?" con 5 opciones.
- "Olvidé mi usuario": manda el usuario por correo. Siempre muestra el mismo
  mensaje, exista o no la cuenta, para no revelar qué correos están registrados.
- Formulario de incidencia ("Cuéntanos qué pasó") y confirmación con folio.
- Límite: AYUDA_MAX_POR_HORA envíos (settings, ajustable desde el .env) por IP en una hora, por separado para
  incidencias y para "Olvidé mi usuario".

Soporte (solo rol soporte; otro rol: 403; sin sesión: a Entrar):
- Lista de incidencias por estado, detalle, cambiar estado con nota y
  "Escalar al administrador". Soporte NO ve chats ni documentos de verificación.
"""
from urllib.parse import urlencode

from .ip import obtener_ip
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import TemplateView

from .forms_ayuda import (
    CambiarEstadoForm, EscalarForm, IncidenciaForm, OlvideUsuarioForm, SeguimientoForm)
from . import doble_factor, limites, notificaciones
from .correo import enviar_correo
from .models import ImagenIncidencia, Incidencia, Usuario

# Envíos máximos por IP en una hora (incidencias, "Olvidé mi usuario" y seguimiento,
# cada uno con su propio contador): AYUDA_MAX_POR_HORA en config/settings.py, que se
# ajusta desde el .env (por defecto 5). Se lee en cada envío, no al arrancar.
AVISO_DEMASIADOS_ENVIOS = 'Hiciste demasiados envíos. Intenta de nuevo en una hora.'


def supero_limite_de_cuenta(usuario):
    """True si la cuenta con sesión ya envió INCIDENCIAS_POR_DIA incidencias en 24 horas.
    Sin sesión no aplica (para eso está el límite por IP)."""
    if not usuario.is_authenticated:
        return False
    suyas = Incidencia.objects.filter(reportante=usuario)
    return (limites.cuantos_recientes(suyas, 'fecha_creacion', limites.DIA)
            >= limites.INCIDENCIAS_POR_DIA)

# Opciones del menú que llevan al formulario: dirección -> (texto, tipo guardado).
# Lista cerrada: otra palabra en la dirección da 404.
CATEGORIAS = {
    'olvide-usuario': ('Olvidé mi usuario', Incidencia.Tipo.CUENTA),
    'no-puedo-entrar': ('No puedo iniciar sesión', Incidencia.Tipo.CUENTA),
    'fallo': ('Fallo de la aplicación', Incidencia.Tipo.FALLO),
    'otro': ('Otro', Incidencia.Tipo.OTRO),
}

# Clave de la sesión donde guardamos el folio para la pantalla de confirmación
CLAVE_FOLIO = 'ayuda_folio'


def supero_el_limite(request, nombre):
    """Suma un envío al contador de esta IP. True si ya pasó de AYUDA_MAX_POR_HORA.

    Igual que en Recuperar contraseña: se cuenta cada envío del formulario (sea
    válido o no), así nadie puede hacer intentos sin límite.
    """
    clave = f'{nombre}:{obtener_ip(request)}'
    cache.add(clave, 0, timeout=3600)  # crea el contador (1 hora) solo la primera vez
    return cache.incr(clave) > settings.AYUDA_MAX_POR_HORA


# ===== Ayuda (pública) =====

class MenuAyudaView(TemplateView):
    """"¿Con qué necesitas ayuda?". No pide sesión."""

    template_name = 'ayuda/menu.html'


class OlvideUsuarioView(View):
    """Pide el correo y, si hay una cuenta activa con él, le manda su usuario.

    Pase lo que pase, lleva a la misma pantalla con el mismo mensaje:
    así nadie puede usar esta página para averiguar qué correos están registrados.
    """

    template_name = 'ayuda/olvide_usuario.html'

    def get(self, request):
        return render(request, self.template_name, {'form': OlvideUsuarioForm()})

    def post(self, request):
        if supero_el_limite(request, 'olvide_usuario'):
            # Formulario sin revisar, con lo que escribió, y el aviso del límite
            form = OlvideUsuarioForm(initial={'email': request.POST.get('email', '')})
            return render(request, self.template_name,
                          {'form': form, 'aviso': AVISO_DEMASIADOS_ENVIOS}, status=429)
        form = OlvideUsuarioForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {'form': form}, status=400)

        usuario = Usuario.objects.filter(
            email__iexact=form.cleaned_data['email'], is_active=True).first()
        if usuario:
            contexto = {'usuario': usuario, 'NOMBRE_APP': settings.NOMBRE_APP}
            # enviar_correo (usuarios/correo.py): si el correo falla, la página no se cae
            # y el envío no hace la respuesta más lenta (no revela si la cuenta existe)
            enviar_correo(
                asunto=render_to_string('ayuda/usuario_asunto.txt', contexto).strip(),
                texto=render_to_string('ayuda/usuario_correo.txt', contexto),
                para=usuario.email, tipo='olvide_usuario')
        return redirect('olvide_usuario_enviado')


class ReportarIncidenciaView(View):
    """"Cuéntanos qué pasó". Público: con o sin sesión (excepción de CLAUDE.md)."""

    template_name = 'ayuda/reportar.html'

    def dispatch(self, request, categoria, *args, **kwargs):
        if categoria not in CATEGORIAS:
            raise Http404
        self.categoria = categoria
        self.texto_categoria, self.tipo = CATEGORIAS[categoria]
        return super().dispatch(request, *args, **kwargs)

    def mostrar(self, form, status=200, aviso=''):
        return render(self.request, self.template_name, {
            'form': form,
            'aviso': aviso,
            'categoria': self.texto_categoria,
            'max_descripcion': Incidencia.MAX_DESCRIPCION,
        }, status=status)

    def get(self, request):
        return self.mostrar(IncidenciaForm(usuario=request.user))

    def form_sin_revisar(self):
        """Para los avisos de límite: no se revisa nada (ni se abren las fotos); se
        regresa lo que escribió. Las fotos se tienen que volver a elegir."""
        datos = self.request.POST
        return IncidenciaForm(usuario=self.request.user, initial={
            'descripcion': datos.get('descripcion', '')[:Incidencia.MAX_DESCRIPCION],
            'correo_contacto': datos.get('correo_contacto', '')[:254],
        })

    def post(self, request):
        if supero_el_limite(request, 'incidencia'):
            return self.mostrar(self.form_sin_revisar(), status=429,
                                aviso=AVISO_DEMASIADOS_ENVIOS)
        if supero_limite_de_cuenta(request.user):
            return self.mostrar(self.form_sin_revisar(), status=429,
                                aviso=limites.AVISO_INCIDENCIAS)
        form = IncidenciaForm(request.POST, request.FILES, usuario=request.user)
        if not form.is_valid():
            return self.mostrar(form, status=400)

        # La incidencia y sus fotos se guardan juntas: si algo falla, no queda nada a medias
        with transaction.atomic():
            if request.user.is_authenticated:
                # Aparta la cuenta y revisa otra vez: dos envíos a la vez no se cuelan
                Usuario.objects.select_for_update().get(pk=request.user.pk)
                if supero_limite_de_cuenta(request.user):
                    return self.mostrar(self.form_sin_revisar(), status=429,
                                        aviso=limites.AVISO_INCIDENCIAS)
            incidencia = form.save(commit=False)
            incidencia.tipo = self.tipo
            incidencia.reportante = request.user if request.user.is_authenticated else None
            incidencia.save()
            for imagen in form.cleaned_data['imagenes']:
                ImagenIncidencia.objects.create(incidencia=incidencia, archivo=imagen)
            notificaciones.incidencia_nueva(incidencia)  # aviso a Soporte, en la misma transacción

        # El folio viaja en la sesión (no en la dirección): nadie puede ver
        # la confirmación de otra persona cambiando un número.
        request.session[CLAVE_FOLIO] = incidencia.folio
        return redirect('incidencia_enviada')


@never_cache
def incidencia_enviada(request):
    """Confirmación con el folio. Se muestra una sola vez (se saca de la sesión)."""
    folio = request.session.pop(CLAVE_FOLIO, None)
    if not folio:
        return redirect('ayuda')
    return render(request, 'ayuda/enviada.html', {'folio': folio})


# ===== Seguimiento de reportes =====

AVISO_SIN_REPORTE = 'No encontramos un reporte con esos datos. Revisa el folio y el correo.'


class MisReportesView(LoginRequiredMixin, TemplateView):
    """Reportes que envió quien tiene la sesión iniciada. Nunca los de otra persona.

    Solo muestra folio, tipo, fecha y estado: las notas de Soporte no se ven.
    """

    template_name = 'ayuda/mis_reportes.html'
    por_pagina = 10

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        incidencias = Incidencia.objects.filter(reportante=self.request.user)
        contexto['pagina'] = Paginator(incidencias, self.por_pagina).get_page(
            self.request.GET.get('pagina'))
        return contexto


class SeguimientoReporteView(View):
    """Consulta pública (sin sesión) del estado de un reporte con folio + correo.

    - Si no coincide el par, siempre el mismo aviso: no se puede averiguar qué folios
      existen ni qué correos los enviaron.
    - Límite de AYUDA_MAX_POR_HORA consultas por IP.
    - Solo se muestran folio, tipo, fecha y estado (ni descripción ni notas).
    """

    template_name = 'ayuda/seguimiento.html'

    def get(self, request):
        return render(request, self.template_name, {'form': SeguimientoForm()})

    def post(self, request):
        if supero_el_limite(request, 'seguimiento'):
            form = SeguimientoForm(initial={'folio': request.POST.get('folio', '')})
            return render(request, self.template_name,
                          {'form': form, 'aviso': AVISO_DEMASIADOS_ENVIOS}, status=429)
        form = SeguimientoForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {'form': form}, status=400)
        incidencia = Incidencia.objects.filter(
            folio=form.cleaned_data['folio'].strip().upper(),
            correo_contacto__iexact=form.cleaned_data['correo']).first()
        if incidencia is None:
            return render(request, self.template_name,
                          {'form': form, 'aviso': AVISO_SIN_REPORTE}, status=404)
        return render(request, self.template_name,
                      {'form': SeguimientoForm(), 'incidencia': incidencia})


def puede_ver_incidencias(request):
    """Soporte, o un administrador (is_staff) con permiso para ver incidencias que ya
    escribió su código del doble factor en esta sesión (usuarios/doble_factor.py)."""
    usuario = request.user
    if not usuario.is_authenticated:
        return False
    return usuario.rol == Usuario.Rol.SOPORTE or (
        usuario.is_staff and usuario.has_perm('usuarios.view_incidencia')
        and doble_factor.verificado(request))


@never_cache
@login_required  # sin sesión: a Entrar con ?next= y luego regresa aquí
def imagen_incidencia(request, pk):
    """Sirve una imagen de una incidencia. Solo Soporte y el administrador.

    Cualquier otra persona (incluso quien la reportó) recibe 404, como si no
    existiera. Las imágenes NUNCA se sirven desde una carpeta pública. En el disco están
    cifradas: el almacén las descifra en memoria solo aquí (usuarios/almacen.py).
    """
    if not puede_ver_incidencias(request):
        raise Http404
    imagen = get_object_or_404(ImagenIncidencia, pk=pk)
    try:
        abierto = imagen.archivo.storage.open(imagen.archivo.name, 'rb')
    except (FileNotFoundError, ValueError):
        raise Http404
    tipo = 'image/png' if imagen.archivo.name.endswith('.png') else 'image/jpeg'
    respuesta = FileResponse(abierto, content_type=tipo)
    respuesta['Content-Disposition'] = 'inline'  # sin el nombre del archivo en disco
    respuesta['Cache-Control'] = 'private, no-store'
    respuesta['X-Content-Type-Options'] = 'nosniff'
    return respuesta


# ===== Panel de Soporte =====

class SoporteRequeridoMixin(LoginRequiredMixin):
    """Pantallas SOLO del rol soporte.

    - Sin sesión: a Entrar con ?next= (y luego regresa aquí).
    - Otro rol (paciente, especialista, administrador): 403.
    """

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.rol != Usuario.Rol.SOPORTE:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


# Pestañas de la lista: valor de ?estado= -> texto. '' = todas.
FILTROS_SOPORTE = [('', 'Todas')] + [(valor, texto) for valor, texto in Incidencia.Estado.choices]
# Filtro por tipo: valor de ?tipo= -> texto. '' = todos. "Reporte de usuario" (RF-18)
# muestra solo los reportes contra un usuario.
FILTROS_TIPO = [('', 'Todos los tipos')] + list(Incidencia.Tipo.choices)


def url_panel(estado, tipo):
    """/soporte/?estado=...&tipo=... solo con los filtros elegidos (valores de las listas)."""
    datos = {clave: valor for clave, valor in (('estado', estado), ('tipo', tipo)) if valor}
    return reverse('panel_soporte') + (f'?{urlencode(datos)}' if datos else '')


class PanelSoporteView(SoporteRequeridoMixin, TemplateView):
    """Lista de incidencias, de la más nueva a la más vieja, 20 por página.

    Se filtra por estado (?estado=) y por tipo (?tipo=). Los dos filtros se
    combinan. Un valor que no está en la lista se ignora.
    """

    template_name = 'ayuda/soporte_lista.html'
    por_pagina = 20

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        estado = self.request.GET.get('estado', '')
        if estado not in Incidencia.Estado.values:
            estado = ''  # valor desconocido: se muestran todas
        tipo = self.request.GET.get('tipo', '')
        if tipo not in Incidencia.Tipo.values:
            tipo = ''
        incidencias = Incidencia.objects.select_related('atendida_por', 'usuario_reportado')
        if estado:
            incidencias = incidencias.filter(estado=estado)
        if tipo:
            incidencias = incidencias.filter(tipo=tipo)
        pagina = Paginator(incidencias, self.por_pagina).get_page(self.request.GET.get('pagina'))
        contexto.update(
            filtros=[(texto, url_panel(valor, tipo), valor == estado)
                     for valor, texto in FILTROS_SOPORTE],
            filtros_tipo=[(texto, url_panel(estado, valor), valor == tipo)
                          for valor, texto in FILTROS_TIPO],
            estado=estado, tipo=tipo, pagina=pagina,
            # Para que Anterior/Siguiente conserven los filtros (solo valores de las listas)
            filtros_url=urlencode({k: v for k, v in (('estado', estado), ('tipo', tipo)) if v}),
        )
        return contexto


class DetalleIncidenciaView(SoporteRequeridoMixin, View):
    """Detalle de una incidencia con los formularios para cambiar el estado y escalar."""

    template_name = 'ayuda/soporte_detalle.html'

    def mostrar(self, incidencia, estado_form=None, escalar_form=None, status=200):
        return render(self.request, self.template_name, {
            'incidencia': incidencia,
            'imagenes': incidencia.imagenes.all(),
            'estado_form': estado_form or CambiarEstadoForm(),
            # prefix: los dos formularios tienen "nota"; así sus id no se repiten
            'escalar_form': escalar_form or EscalarForm(prefix=EscalarIncidenciaView.prefijo),
        }, status=status)

    def get(self, request, pk):
        incidencia = get_object_or_404(
            Incidencia.objects.select_related('reportante', 'atendida_por', 'usuario_reportado'),
            pk=pk)
        return self.mostrar(incidencia)


class CambiarEstadoIncidenciaView(DetalleIncidenciaView):
    """POST del formulario "Cambiar estado" (en atención o resuelta, con nota)."""

    http_method_names = ['post']
    form_class = CambiarEstadoForm
    prefijo = None

    def nuevo_estado(self, form):
        return form.cleaned_data['estado']

    def mensaje_listo(self, incidencia):
        return f'La incidencia {incidencia.folio} quedó {incidencia.get_estado_display().lower()}.'

    def post(self, request, pk):
        incidencia = get_object_or_404(Incidencia, pk=pk)
        form = self.form_class(request.POST, prefix=self.prefijo)
        if not form.is_valid():
            if self.form_class is EscalarForm:
                return self.mostrar(incidencia, escalar_form=form, status=400)
            return self.mostrar(incidencia, estado_form=form, status=400)
        # Cambiar el estado y, si quedó escalada, avisar a los administradores van juntos
        with transaction.atomic():
            cambio = incidencia.cambiar_estado(self.nuevo_estado(form), request.user,
                                               form.cleaned_data['nota'])
            if cambio and incidencia.estado == Incidencia.Estado.ESCALADA:
                notificaciones.incidencia_escalada(incidencia)
        if cambio:
            messages.success(request, self.mensaje_listo(incidencia))
        else:
            messages.info(request, 'Esta incidencia ya está escalada o resuelta: '
                                   'Soporte ya no puede cambiarla.')
        return redirect('detalle_incidencia', pk=incidencia.pk)


class EscalarIncidenciaView(CambiarEstadoIncidenciaView):
    """POST del botón "Escalar al administrador": el estado pasa a escalada."""

    form_class = EscalarForm
    prefijo = 'escalar'

    def nuevo_estado(self, form):
        return Incidencia.Estado.ESCALADA

    def mensaje_listo(self, incidencia):
        return f'Escalaste la incidencia {incidencia.folio} al administrador.'
