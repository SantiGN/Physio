from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.views import LoginView
from django.http import HttpResponseServerError
from django.shortcuts import redirect
from django.template import loader
from django.views.generic import CreateView, TemplateView

from .forms import EntrarForm, RegistroEspecialistaForm, RegistroPacienteForm


class RegistroPacienteView(CreateView):
    form_class = RegistroPacienteForm
    template_name = 'usuarios/registro_paciente.html'

    def form_valid(self, form):
        usuario = form.save()
        login(self.request, usuario)  # inicia sesión de inmediato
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


def error_500(request):
    """Página de error 500.

    Django dibuja la página 500 sin el contexto normal (sesión, usuario...), porque
    el error pudo venir justo de ahí (por ejemplo, la base de datos caída).
    Aquí solo pasamos el nombre y el logo, que vienen de settings y no pueden fallar.
    """
    plantilla = loader.get_template('500.html')
    contexto = {'NOMBRE_APP': settings.NOMBRE_APP, 'LOGO_APP': settings.LOGO_APP}
    return HttpResponseServerError(plantilla.render(contexto))
