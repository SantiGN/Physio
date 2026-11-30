"""Pantallas del doble factor del panel interno (usuarios/doble_factor.py).

- Activar: código QR para la app de autenticación y confirmar con el primer código.
- Verificar: después de entrar con contraseña, el código de 6 dígitos (o uno de respaldo).
- Códigos de respaldo: se muestran UNA sola vez (al activar o al pedir nuevos).
Solo para cuentas de staff o superusuario; cualquier otra cuenta recibe 404 y quien no
tiene sesión va a Entrar. Todas las respuestas llevan never_cache (no se guardan en el
navegador: el QR y los códigos son secretos).
"""
import logging
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.decorators.cache import never_cache

from . import doble_factor
from .almacen import cifrar, descifrar
from .registro_seguridad import registrar

AVISO_CODIGO_INCORRECTO = 'El código no es correcto o ya se usó. Escribe el que muestra ahora tu app.'
AVISO_DEMASIADOS = ('Hiciste demasiados intentos. Espera 15 minutos o usa un código de '
                    'respaldo cuando termine la espera.')


class CodigoForm(forms.Form):
    codigo = forms.CharField(
        label='Código', max_length=20, strip=True,
        error_messages={'required': 'Escribe el código.'},
        widget=forms.TextInput(attrs={'autocomplete': 'one-time-code', 'autofocus': True,
                                      'spellcheck': 'false', 'autocapitalize': 'characters'}))


def formulario_bloqueado():
    """Formulario vacío con el aviso del límite. No se revisa el código que llegó."""
    form = CodigoForm()
    form.cleaned_data = {}  # add_error lo necesita y un formulario vacío no lo tiene
    form.add_error(None, AVISO_DEMASIADOS)
    return form


def destino_seguro(request):
    """?next= solo si apunta dentro del panel interno; si no, la portada del panel."""
    panel = reverse('admin:index')
    siguiente = request.POST.get('next') or request.GET.get('next') or ''
    if (siguiente.startswith(panel) and '..' not in siguiente
            and url_has_allowed_host_and_scheme(siguiente, allowed_hosts={request.get_host()},
                                                require_https=request.is_secure())):
        return siguiente
    return panel


def con_next(nombre_ruta, request):
    siguiente = destino_seguro(request)
    return reverse(nombre_ruta) + '?' + urlencode({'next': siguiente})


@method_decorator([never_cache, login_required], name='dispatch')
class SoloStaffMixin(View):
    """Sin sesión: a Entrar. Con sesión pero sin acceso al panel: 404."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not doble_factor.lo_necesita(request.user):
            raise Http404
        return super().dispatch(request, *args, **kwargs)


class ActivarView(SoloStaffMixin):
    template_name = 'doble_factor/activar.html'

    def secreto_pendiente(self):
        """La semilla nueva vive CIFRADA en la sesión hasta que se confirma el primer código.
        Recargar la página muestra el mismo QR (no cambia a media configuración)."""
        guardado = self.request.session.get(doble_factor.CLAVE_SECRETO_PENDIENTE)
        if guardado:
            return descifrar(guardado.encode()).decode()
        secreto = doble_factor.nuevo_secreto()
        self.request.session[doble_factor.CLAVE_SECRETO_PENDIENTE] = cifrar(secreto.encode()).decode()
        return secreto

    def mostrar(self, form, status=200):
        secreto = self.secreto_pendiente()
        return render(self.request, self.template_name, {
            'form': form,
            'qr': doble_factor.qr_en_linea(doble_factor.uri_para_la_app(self.request.user, secreto)),
            'secreto': doble_factor.secreto_legible(secreto),
            'next': destino_seguro(self.request),
        }, status=status)

    def dispatch(self, request, *args, **kwargs):
        if (request.user.is_authenticated and doble_factor.lo_necesita(request.user)
                and doble_factor.tiene_doble_factor(request.user)):
            return redirect(con_next('doble_factor_verificar', request))
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        return self.mostrar(CodigoForm())

    def post(self, request):
        usuario = request.user
        if doble_factor.bloqueado(usuario):
            return self.mostrar(formulario_bloqueado(), status=429)
        form = CodigoForm(request.POST)
        if not form.is_valid():
            return self.mostrar(form, status=400)
        codigos =doble_factor.activar(usuario, self.secreto_pendiente(), form.cleaned_data['codigo'])
        if codigos is None:
            doble_factor.anotar_fallo(usuario)
            registrar('doble_factor_fallido', request=request, paso='activar')
            form.add_error('codigo', AVISO_CODIGO_INCORRECTO)
            return self.mostrar(form, status=400)
        doble_factor.reiniciar_fallos(usuario)
        request.session.pop(doble_factor.CLAVE_SECRETO_PENDIENTE, None)
        doble_factor.marcar_verificado(request)
        request.session[doble_factor.CLAVE_CODIGOS_NUEVOS] = codigos
        return redirect(con_next('doble_factor_codigos', request))


class VerificarView(SoloStaffMixin):
    template_name = 'doble_factor/verificar.html'

    def mostrar(self, form, status=200):
        return render(self.request, self.template_name, {
            'form': form, 'next': destino_seguro(self.request)}, status=status)

    def dispatch(self, request, *args, **kwargs):
        usuario = request.user
        if usuario.is_authenticated and doble_factor.lo_necesita(usuario):
            if not doble_factor.tiene_doble_factor(usuario):
                return redirect(con_next('doble_factor_activar', request))
            if request.session.get(doble_factor.CLAVE_SESION) == usuario.pk:
                return redirect(destino_seguro(request))
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        return self.mostrar(CodigoForm())

    def post(self, request):
        usuario = request.user
        if doble_factor.bloqueado(usuario):
            registrar('doble_factor_bloqueado', request=request)
            return self.mostrar(formulario_bloqueado(), status=429)
        form = CodigoForm(request.POST)
        if not form.is_valid():
            return self.mostrar(form, status=400)
        tipo = doble_factor.verificar(usuario, form.cleaned_data['codigo'])
        if tipo is None:
            intentos = doble_factor.anotar_fallo(usuario)
            registrar('doble_factor_fallido', request=request, paso='verificar', intento=intentos)
            form.add_error('codigo', AVISO_CODIGO_INCORRECTO)
            return self.mostrar(form, status=400)
        doble_factor.reiniciar_fallos(usuario)
        doble_factor.marcar_verificado(request)
        registrar('doble_factor_correcto', logging.INFO, request=request, tipo=tipo)
        if tipo == 'respaldo':
            quedan = doble_factor.respaldos_restantes(usuario)
            messages.warning(request, f'Usaste un código de respaldo. Te quedan {quedan}. '
                                      'Si se acaban, pide nuevos en "Códigos de respaldo".')
        return redirect(destino_seguro(request))


class CodigosView(SoloStaffMixin):
    """Muestra los códigos de respaldo recién creados (una vez) y permite pedir nuevos."""

    template_name = 'doble_factor/codigos.html'

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not doble_factor.verificado(request):
            return redirect(con_next('doble_factor_verificar', request))
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        codigos = request.session.pop(doble_factor.CLAVE_CODIGOS_NUEVOS, None)
        return render(request, self.template_name, {
            'codigos': codigos,
            'restantes': doble_factor.respaldos_restantes(request.user),
            'next': destino_seguro(request),
        })

    def post(self, request):
        """"Generar códigos nuevos": los anteriores dejan de servir."""
        if not doble_factor.tiene_doble_factor(request.user):
            return redirect(con_next('doble_factor_activar', request))
        request.session[doble_factor.CLAVE_CODIGOS_NUEVOS] = (
            doble_factor.generar_codigos_de_respaldo(request.user))
        registrar('doble_factor_codigos_nuevos', logging.INFO, request=request)
        return redirect(con_next('doble_factor_codigos', request))
