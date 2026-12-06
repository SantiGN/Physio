"""Códigos de descuento (RF-19, RF-20); las reglas están en promociones.py.

Marketing solo ve sus códigos y un número de usos, nunca pacientes, citas ni chats.
La negociación solo la ven el especialista dueño y la cuenta que lo creó; otro código
da 404. Todo cambio es por POST.
"""
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from .forms import AVISO_CODIGO_REPETIDO, CodigoDescuentoForm, PropuestaForm
from .models import CodigoDescuento, PropuestaCodigo, Usuario
from .promociones import (
    NoSePuedeNegociar, contar_usos, contraproponer, elegir_pestana, filtro_pestana,
    nueva_propuesta, pestanas_con_conteo, responder_contrapropuesta,
)
from .views import EspecialistaRequeridoMixin, es_especialista


def con_usos(codigos):
    """Agrega `usos` y precarga el historial. Solo un número."""
    return (codigos.annotate(usos=contar_usos())
            .prefetch_related('propuestas__autor'))


def url_pestana(ruta, pestana):
    return f'{reverse(ruta)}?pestana={pestana}'


class PestanasMixin:
    """Pestañas con conteo y los códigos de la elegida."""

    ruta = ''
    por_pagina = 20

    def mis_codigos(self):
        raise NotImplementedError

    def contexto_pestanas(self):
        hoy = timezone.localdate()
        pestana = elegir_pestana(self.request.GET.get('pestana', ''))
        mios = self.mis_codigos()
        codigos = (con_usos(mios.filter(filtro_pestana(pestana, hoy)))
                   .select_related('especialista__perfil_especialista')
                   .order_by('vigencia_inicio', 'pk'))
        return {
            'hoy': hoy,
            'pestana': pestana,
            'pestanas': pestanas_con_conteo(mios, pestana, reverse(self.ruta), hoy),
            'pagina': Paginator(codigos, self.por_pagina).get_page(self.request.GET.get('pagina')),
            # Anterior/Siguiente conservan la pestaña
            'filtros_url': f'pestana={pestana}',
        }


class MarketingRequeridoMixin(LoginRequiredMixin):
    """Solo rol marketing. Sin sesión: a Entrar. Otro rol: 403."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.rol != Usuario.Rol.MARKETING:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class PanelMarketingView(MarketingRequeridoMixin, PestanasMixin, TemplateView):
    """"Nuevo código" arriba y "Mis códigos" en pestañas."""

    template_name = 'promociones/panel_marketing.html'
    ruta = 'panel_marketing'

    def mis_codigos(self):
        return CodigoDescuento.objects.filter(creado_por=self.request.user)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.setdefault('form', CodigoDescuentoForm())
        contexto.update(self.contexto_pestanas(), lado='marketing')
        return contexto

    def post(self, request, *args, **kwargs):
        form = CodigoDescuentoForm(request.POST)
        if form.is_valid():
            codigo = form.save(commit=False)
            # Lo pone el servidor, nunca el formulario
            codigo.creado_por = request.user
            codigo.estado = CodigoDescuento.Estado.PROPUESTO
            try:
                with transaction.atomic():
                    codigo.save()
                    PropuestaCodigo.anotar(codigo, PropuestaCodigo.Tipo.CREADO, request.user)
            except IntegrityError:
                # Otro envío guardó el mismo código hace un instante (restricción única)
                form.add_error('codigo', AVISO_CODIGO_REPETIDO)
            else:
                messages.success(
                    request, f'Creaste el código {codigo.codigo}. Queda propuesto hasta que '
                             f'{codigo.especialista.get_full_name()} lo acepte.')
                return redirect(url_pestana('panel_marketing', 'propuestos'))
        return self.render_to_response(self.get_context_data(form=form))


class ProponerMixin(TemplateView):
    """"Proponer cambios" / "Enviar otra propuesta". Debe cambiar al menos un término."""

    template_name = 'promociones/proponer.html'
    ruta_lista = ''
    pestana_regreso = ''
    pestana_al_terminar = ''
    titulo = ''

    def codigo_del_usuario(self):
        raise NotImplementedError

    def se_puede(self, codigo, hoy):
        raise NotImplementedError

    def guardar(self, codigo, form, hoy):
        raise NotImplementedError

    def mensaje_listo(self, codigo):
        raise NotImplementedError

    def mostrar(self, codigo, form):
        return self.render_to_response(self.get_context_data(
            codigo=codigo, form=form, titulo=self.titulo,
            # Al cancelar, la lista se abre a la altura de las pestañas
            url_cancelar=f'{url_pestana(self.ruta_lista, self.pestana_regreso)}#codigos'))

    def no_se_puede(self):
        messages.info(self.request, 'Este código ya no se puede negociar: ya se aceptó, se '
                                    'rechazó, está esperando la otra respuesta o su vigencia '
                                    'terminó.')
        return redirect(reverse(self.ruta_lista))

    def get(self, request, *args, **kwargs):
        codigo = self.codigo_del_usuario()
        if not self.se_puede(codigo, timezone.localdate()):
            return self.no_se_puede()
        return self.mostrar(codigo, PropuestaForm(initial=codigo.terminos()))

    def post(self, request, *args, **kwargs):
        codigo = self.codigo_del_usuario()
        hoy = timezone.localdate()
        if not self.se_puede(codigo, hoy):
            return self.no_se_puede()
        form = PropuestaForm(request.POST, base=codigo.terminos())
        if not form.is_valid():
            return self.mostrar(codigo, form)
        try:
            codigo = self.guardar(codigo, form, hoy)
        except NoSePuedeNegociar:
            return self.no_se_puede()
        messages.success(request, self.mensaje_listo(codigo))
        return redirect(url_pestana(self.ruta_lista, self.pestana_al_terminar))


class NuevaPropuestaView(MarketingRequeridoMixin, ProponerMixin):
    """Marketing contesta con otra propuesta (vuelve a "propuesto")."""

    ruta_lista = 'panel_marketing'
    pestana_regreso = 'contrapropuestas'
    pestana_al_terminar = 'propuestos'
    titulo = 'Enviar otra propuesta'

    def codigo_del_usuario(self):
        return get_object_or_404(CodigoDescuento.objects.select_related('especialista'),
                                 pk=self.kwargs['pk'], creado_por=self.request.user)

    def se_puede(self, codigo, hoy):
        return codigo.marketing_puede_responder(hoy)

    def guardar(self, codigo, form, hoy):
        return nueva_propuesta(codigo, self.request.user, form.terminos(),
                               form.cleaned_data['nota'], hoy)

    def mensaje_listo(self, codigo):
        return (f'Enviaste otra propuesta del código {codigo.codigo}. Queda propuesto hasta '
                'que el especialista responda.')


ACCIONES_MARKETING = {
    'aceptar': (True, 'Aceptaste los cambios del código {codigo}. Ya está aceptado con '
                      'esos términos.', 'aceptados'),
    'rechazar': (False, 'Rechazaste la contrapropuesta del código {codigo}. Nadie podrá '
                        'usarlo.', 'rechazados'),
}


@require_POST
def responder_contrapropuesta_view(request, pk, accion):
    """"Aceptar cambios" y "Rechazar" de Marketing. Solo POST; un código ajeno da 404."""
    if not request.user.is_authenticated:
        return redirect_to_login(reverse('panel_marketing'))
    if request.user.rol != Usuario.Rol.MARKETING:
        raise PermissionDenied
    if accion not in ACCIONES_MARKETING:
        raise Http404
    codigo = get_object_or_404(CodigoDescuento, pk=pk, creado_por=request.user)
    aceptar, texto, pestana = ACCIONES_MARKETING[accion]
    try:
        responder_contrapropuesta(codigo, request.user, aceptar, timezone.localdate())
    except NoSePuedeNegociar as error:
        messages.info(request, str(error))
        return redirect('panel_marketing')
    messages.success(request, texto.format(codigo=codigo.codigo))
    return redirect(url_pestana('panel_marketing', pestana))


class MisPromocionesView(EspecialistaRequeridoMixin, PestanasMixin, TemplateView):
    """Códigos del especialista en pestañas."""

    template_name = 'promociones/mis_promociones.html'
    ruta = 'mis_promociones'

    def mis_codigos(self):
        return CodigoDescuento.objects.filter(especialista=self.request.user)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.update(self.contexto_pestanas(), lado='especialista')
        return contexto


class ContraproponerView(EspecialistaRequeridoMixin, ProponerMixin):
    """"Proponer cambios" del especialista."""

    ruta_lista = 'mis_promociones'
    pestana_regreso = 'propuestos'
    pestana_al_terminar = 'contrapropuestas'
    titulo = 'Proponer cambios'

    def codigo_del_usuario(self):
        return get_object_or_404(CodigoDescuento, pk=self.kwargs['pk'],
                                 especialista=self.request.user)

    def se_puede(self, codigo, hoy):
        return codigo.puede_responderse(hoy)

    def guardar(self, codigo, form, hoy):
        return contraproponer(codigo, self.request.user, form.terminos(),
                              form.cleaned_data['nota'], hoy)

    def mensaje_listo(self, codigo):
        return (f'Enviaste tu contrapropuesta del código {codigo.codigo}. Marketing la '
                'revisará.')


# acción -> (¿aceptar?, mensaje, pestaña a la que regresa)
ACCIONES_CODIGO = {
    'aceptar': (True, 'Aceptaste el código {codigo}. Tus pacientes ya pueden usarlo al '
                      'confirmar una cita contigo dentro de su vigencia.', 'aceptados'),
    'rechazar': (False, 'Rechazaste el código {codigo}. Nadie podrá usarlo.', 'rechazados'),
}


@require_POST
def responder_codigo(request, pk, accion):
    """Aceptar y Rechazar del especialista. Solo POST.

    El código se busca entre los suyos (otro da 404) y la acción es de una lista cerrada.
    """
    if not request.user.is_authenticated:
        return redirect_to_login(reverse('mis_promociones'))
    if not es_especialista(request.user):
        raise PermissionDenied
    if accion not in ACCIONES_CODIGO:
        raise Http404
    codigo = get_object_or_404(CodigoDescuento, pk=pk, especialista=request.user)
    aceptar, texto, pestana = ACCIONES_CODIGO[accion]
    if codigo.responder(aceptar, timezone.localdate(), autor=request.user):
        messages.success(request, texto.format(codigo=codigo.codigo))
        return redirect(url_pestana('mis_promociones', pestana))
    messages.info(request, 'Este código ya no se puede responder: ya lo respondiste '
                           'o su vigencia terminó.')
    return redirect('mis_promociones')
