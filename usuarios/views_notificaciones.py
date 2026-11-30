"""Página "Notificaciones" (RF-12). Las reglas están en usuarios/notificaciones.py.

Rutas (usuarios/urls.py):
  /notificaciones/                 la lista, la más nueva primero       'notificaciones'
  /notificaciones/<n>/             abre un aviso: lo marca como leído
                                   y lleva a lo que corresponde        'abrir_notificacion'
  /notificaciones/marcar-leidas/   "Marcar todas como leídas" (POST)   'marcar_notificaciones'

Seguridad:
- Todas piden sesión. Sin sesión, Django manda a Entrar y luego regresa aquí.
- Cada quien ve y abre SOLO sus avisos: el de otra persona da 404 (se busca
  con usuario=request.user, igual que si no existiera).
- "Marcar todas como leídas" es solo POST con token CSRF.
- El enlace de cada aviso lo arma el servidor (notificaciones.enlace_de), nunca
  viene de la dirección ni de la base como texto.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import redirect_to_login
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import TemplateView

from . import notificaciones
from .models import Notificacion

POR_PAGINA = 20


def mis_notificaciones(usuario):
    return Notificacion.objects.filter(usuario=usuario)


@method_decorator(never_cache, name='dispatch')
class NotificacionesView(LoginRequiredMixin, TemplateView):
    """La lista de avisos del usuario, 20 por página. Las no leídas llevan la
    etiqueta "Nueva" y un borde grueso (no solo color)."""

    template_name = 'notificaciones/lista.html'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        usuario = self.request.user
        avisos = mis_notificaciones(usuario).select_related('usuario', 'codigo')
        pagina = Paginator(avisos, POR_PAGINA).get_page(self.request.GET.get('pagina'))
        contexto.update(
            pagina=pagina,
            avisos=[{'aviso': aviso,
                     'url': reverse('abrir_notificacion', args=[aviso.pk])}
                    for aviso in pagina],
            hay_sin_leer=mis_notificaciones(usuario).filter(leida=False).exists(),
        )
        return contexto


@login_required
@require_GET
def abrir_notificacion(request, pk):
    """Marca el aviso como leído y lleva a lo que corresponde (cita, chat, perfil...).

    Solo los avisos de request.user: el de otra persona da 404.
    Marcar como leído al abrir es como abrir una conversación del chat: solo
    cambia un aviso propio y no borra nada.
    """
    aviso = get_object_or_404(Notificacion.objects.select_related('usuario', 'codigo'),
                              pk=pk, usuario=request.user)
    if not aviso.leida:
        Notificacion.objects.filter(pk=aviso.pk).update(leida=True)
    return redirect(notificaciones.enlace_de(aviso))


@require_POST
def marcar_todas_leidas(request):
    """Botón "Marcar todas como leídas". Solo POST (con token CSRF) y solo las suyas."""
    if not request.user.is_authenticated:
        return redirect_to_login(reverse('notificaciones'))
    cambiadas = mis_notificaciones(request.user).filter(leida=False).update(leida=True)
    if cambiadas:
        messages.success(request, 'Marcaste todas tus notificaciones como leídas.')
    return redirect('notificaciones')
