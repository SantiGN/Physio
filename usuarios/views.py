from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.views import LoginView
from django.http import HttpResponseServerError
from django.shortcuts import redirect
from django.template import loader
from django.views.generic import CreateView

from .forms import EntrarForm, RegistroPacienteForm


class RegistroPacienteView(CreateView):
    form_class = RegistroPacienteForm
    template_name = 'usuarios/registro_paciente.html'

    def form_valid(self, form):
        usuario = form.save()
        login(self.request, usuario)  # inicia sesión de inmediato
        return redirect('inicio')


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
