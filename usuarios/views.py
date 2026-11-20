from axes.helpers import get_client_ip_address
from django.conf import settings
from django.core.cache import cache
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, PasswordResetView
from django.http import HttpResponseServerError
from django.shortcuts import redirect, render
from django.template import loader
from django.urls import reverse_lazy
from django.views.generic import CreateView, TemplateView

from .forms import EntrarForm, RecuperarContrasenaForm, RegistroEspecialistaForm, RegistroPacienteForm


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
