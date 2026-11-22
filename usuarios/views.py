from axes.helpers import get_client_ip_address
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, PasswordChangeView, PasswordResetView
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponseServerError
from django.shortcuts import get_object_or_404, redirect, render
from django.template import loader
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, FormView, TemplateView

from .forms import (
    CambiarContrasenaForm,
    EliminarCuentaForm,
    EntrarForm,
    MiCuentaForm,
    PerfilEspecialistaForm,
    RecuperarContrasenaForm,
    RegistroEspecialistaForm,
    RegistroPacienteForm,
)
from .models import PerfilEspecialista, Usuario


class RegistroPacienteView(CreateView):
    form_class = RegistroPacienteForm
    template_name = 'usuarios/registro_paciente.html'

    def form_valid(self, form):
        usuario = form.save()
        # Con varios backends (axes + Django) hay que decir cuál se usó
        login(self.request, usuario, backend='django.contrib.auth.backends.ModelBackend')  # inicia sesión de inmediato
        return redirect('inicio')


class RegistroEspecialistaView(RegistroPacienteView):
    form_class = RegistroEspecialistaForm
    template_name = 'usuarios/registro_especialista.html'


# Pantallas desde las que se puede llegar a Términos/Privacidad.
# Es una lista cerrada para que nadie pueda mandar al usuario a otra ruta.
ORIGENES_LEGALES = ('registro_paciente', 'registro_especialista')


class LegalView(TemplateView):
    """Términos y Privacidad. "Regresar" vuelve a la pantalla de origen (?desde=...)."""

    template_name = 'paginas/legal.html'
    pestana = ''
    titulo = ''
    clausulas = ()
    ultima_actualizacion = ''

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        desde = self.request.GET.get('desde')
        if desde not in ORIGENES_LEGALES:
            desde = 'registro_paciente'
        contexto.update(
            pestana=self.pestana,
            titulo=self.titulo,
            clausulas=self.clausulas,
            ultima_actualizacion=self.ultima_actualizacion,
            desde=desde,
        )
        return contexto


class EntrarView(LoginView):
    template_name = 'usuarios/entrar.html'
    authentication_form = EntrarForm
    redirect_authenticated_user = True  # si ya hay sesión, manda al inicio


class RecuperarContrasenaView(PasswordResetView):
    """Recuperar contraseña con límite: máximo RECUPERAR_MAX_POR_HORA solicitudes por IP.

    Cuenta cada envío del formulario (exista o no el correo), así no revela nada.
    """

    template_name = 'usuarios/recuperar.html'
    form_class = RecuperarContrasenaForm
    email_template_name = 'usuarios/recuperar_correo.txt'
    subject_template_name = 'usuarios/recuperar_asunto.txt'
    success_url = reverse_lazy('recuperar_enviado')

    def post(self, request, *args, **kwargs):
        clave = f'recuperar:{get_client_ip_address(request)}'
        # add() crea el contador con vencimiento de 1 hora solo la primera vez
        cache.add(clave, 0, timeout=3600)
        if cache.incr(clave) > settings.RECUPERAR_MAX_POR_HORA:
            formulario = self.get_form()
            formulario.add_error(
                None, 'Hiciste demasiadas solicitudes. Intenta de nuevo en una hora.')
            respuesta = self.render_to_response(self.get_context_data(form=formulario))
            respuesta.status_code = 429
            return respuesta
        return super().post(request, *args, **kwargs)


def error_csrf(request, reason=''):
    """Página para cuando falla la comprobación CSRF (formulario viejo o sesión vencida).

    Se configura en settings.CSRF_FAILURE_VIEW. No se muestra "reason" al usuario
    porque son detalles técnicos internos.
    """
    return render(request, '403_csrf.html', status=403)


def error_500(request):
    """Página de error 500.

    Django dibuja la página 500 sin el contexto normal (sesión, usuario...), porque
    el error pudo venir justo de ahí (por ejemplo, la base de datos caída).
    Aquí solo pasamos el nombre y el logo, que vienen de settings y no pueden fallar.
    """
    plantilla = loader.get_template('500.html')
    contexto = {'NOMBRE_APP': settings.NOMBRE_APP, 'LOGO_APP': settings.LOGO_APP}
    return HttpResponseServerError(plantilla.render(contexto))


# ===== Mi cuenta (RF-03) =====
# Las tres vistas trabajan solo con request.user: no hay id en la dirección,
# así que nadie puede abrir ni cambiar la cuenta de otra persona.

class MiCuentaView(LoginRequiredMixin, TemplateView):
    template_name = 'usuarios/mi_cuenta.html'

    def _formularios(self, datos=None):
        # Copias frescas de la base: si hay errores, no se "ensucia" el usuario de la barra
        usuario = Usuario.objects.get(pk=self.request.user.pk)
        perfil = PerfilEspecialista.objects.filter(usuario=usuario).first()
        form = MiCuentaForm(datos, instance=usuario)
        perfil_form = PerfilEspecialistaForm(datos, instance=perfil) if perfil else None
        return form, perfil_form

    def get(self, request, *args, **kwargs):
        form, perfil_form = self._formularios()
        return self.render_to_response(
            self.get_context_data(form=form, perfil_form=perfil_form))

    def post(self, request, *args, **kwargs):
        form, perfil_form = self._formularios(request.POST)
        form_ok = form.is_valid()
        perfil_ok = perfil_form is None or perfil_form.is_valid()
        if not (form_ok and perfil_ok):
            return self.render_to_response(
                self.get_context_data(form=form, perfil_form=perfil_form))

        cambio_nombre = bool({'first_name', 'last_name'} & set(form.changed_data))
        with transaction.atomic():
            form.save()
            if perfil_form:
                perfil = perfil_form.save(commit=False)
                # El nombre debe coincidir con la cédula: si cambia, el admin revisa de nuevo
                if cambio_nombre and perfil.estado_verificacion == PerfilEspecialista.Verificacion.VERIFICADO:
                    perfil.estado_verificacion = PerfilEspecialista.Verificacion.PENDIENTE
                    messages.warning(
                        request,
                        'Cambiaste tu nombre: tu cuenta vuelve a revisión porque '
                        'debe coincidir con tu cédula.')
                perfil.save()
        messages.success(request, 'Tus cambios se guardaron.')
        return redirect('mi_cuenta')


# ===== Perfil público del especialista (RF-06) =====

def perfiles_publicos():
    """Perfiles que se pueden ver en público: verificados, cuenta activa y rol doctor."""
    return PerfilEspecialista.objects.select_related('usuario').filter(
        estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO,
        usuario__is_active=True,
        usuario__rol=Usuario.Rol.DOCTOR,
    )


def perfil_especialista(request, pk):
    """Perfil que cualquiera puede ver, aunque no tenga sesión.

    Solo se muestran especialistas verificados y con la cuenta activa.
    Si el perfil está pendiente, rechazado o no existe, respondemos 404
    (igual en los tres casos, así no se revela cuáles existen).
    """
    perfil = get_object_or_404(perfiles_publicos(), pk=pk)
    # Los botones llevan el número del perfil, para que "Regresar" vuelva aquí
    return render(request, 'usuarios/perfil_especialista.html', {
        'perfil': perfil,
        'url_chat': f"{reverse('chat')}?perfil={perfil.pk}",
        'url_cita': f"{reverse('solicitar_cita')}?perfil={perfil.pk}",
    })


class ProximamentePerfilView(LoginRequiredMixin, TemplateView):
    """Página "Próximamente" del chat y de solicitar cita.

    Recibe ?perfil=<número>. Si es un perfil público, "Regresar" vuelve a él;
    si no (texto, número inexistente, perfil pendiente...), vuelve al inicio.
    Solo usamos el NÚMERO y armamos la dirección con reverse(): nunca
    redirigimos a una URL que escribió el usuario.
    Pide sesión: sin ella, Django manda a Entrar y luego regresa aquí con ?perfil=.
    """

    template_name = 'paginas/proximamente.html'
    titulo = ''

    def url_perfil(self):
        valor = self.request.GET.get('perfil', '')
        # isascii() evita dígitos raros como "²"; el largo evita números gigantes
        if not (valor.isascii() and valor.isdigit() and len(valor) <= 9):
            return None
        pk = int(valor)
        if not perfiles_publicos().filter(pk=pk).exists():
            return None
        return reverse('perfil_especialista', args=[pk])

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.update(titulo=self.titulo, regresar='inicio', regresar_url=self.url_perfil())
        return contexto


class CambiarContrasenaView(PasswordChangeView):
    """Ya exige sesión iniciada y mantiene la sesión abierta tras el cambio."""

    template_name = 'usuarios/cambiar_contrasena.html'
    form_class = CambiarContrasenaForm
    success_url = reverse_lazy('mi_cuenta')

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        messages.success(self.request, 'Tu contraseña se cambió.')
        return respuesta


class EliminarCuentaView(LoginRequiredMixin, FormView):
    template_name = 'usuarios/eliminar_cuenta.html'
    form_class = EliminarCuentaForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['usuario'] = self.request.user
        return kwargs

    def form_valid(self, form):
        usuario = self.request.user
        logout(self.request)  # primero se cierra la sesión
        usuario.delete()      # se borran la cuenta y su perfil al instante (RNF-15)
        messages.success(self.request, 'Tu cuenta se eliminó.')
        return redirect('inicio')