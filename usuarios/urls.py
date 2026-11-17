from django.contrib.auth.views import (
    LogoutView,
    PasswordResetView,
    PasswordResetDoneView,
    PasswordResetConfirmView,
    PasswordResetCompleteView,
)
from django.urls import path, reverse_lazy
from django.views.generic import TemplateView

from . import legal as textos_legales
from . import views


def proximamente(titulo, regresar):
    """Página provisional para funciones que aún no existen.
    regresar: nombre de la ruta a la que lleva el botón "Regresar"."""
    return TemplateView.as_view(
        template_name='paginas/proximamente.html',
        extra_context={'titulo': titulo, 'regresar': regresar},
    )


def legal(pestana, titulo, clausulas):
    """Términos y Privacidad usan la misma plantilla con dos pestañas."""
    return TemplateView.as_view(
        template_name='paginas/legal.html',
        extra_context={
            'pestana': pestana,
            'titulo': titulo,
            'clausulas': clausulas,
            'ultima_actualizacion': textos_legales.ULTIMA_ACTUALIZACION,
        },
    )


urlpatterns = [
    path('', TemplateView.as_view(template_name='usuarios/inicio.html'), name='inicio'),

    # Registro
    path('registro/', TemplateView.as_view(template_name='usuarios/registro.html'), name='registro'),
    path('registro/paciente/', views.RegistroPacienteView.as_view(), name='registro_paciente'),
    path('registro/especialista/', proximamente('Registro de especialistas', 'registro'), name='registro_especialista'),

    # Sesión
    path('entrar/', views.EntrarView.as_view(), name='entrar'),
    path('salir/', LogoutView.as_view(), name='salir'),
    path('recuperar-contrasena/', PasswordResetView.as_view(
        template_name='usuarios/recuperar.html',
        email_template_name='usuarios/recuperar_correo.txt',
        subject_template_name='usuarios/recuperar_asunto.txt',
        success_url=reverse_lazy('recuperar_enviado'),
    ), name='recuperar_contrasena'),
    path('recuperar-contrasena/enviado/', PasswordResetDoneView.as_view(
        template_name='usuarios/recuperar_enviado.html',
    ), name='recuperar_enviado'),
    path('recuperar-contrasena/<uidb64>/<token>/', PasswordResetConfirmView.as_view(
        template_name='usuarios/recuperar_nueva.html',
        success_url=reverse_lazy('recuperar_listo'),
    ), name='recuperar_confirmar'),
    path('recuperar-contrasena/listo/', PasswordResetCompleteView.as_view(
        template_name='usuarios/recuperar_listo.html',
    ), name='recuperar_listo'),
    path('ayuda/', proximamente('Ayuda', 'inicio'), name='ayuda'),

    # Legales
    path('terminos/', legal('terminos', 'Términos y condiciones',
                            textos_legales.CLAUSULAS_TERMINOS), name='terminos'),
    path('privacidad/', legal('privacidad', 'Política de privacidad',
                              textos_legales.CLAUSULAS_PRIVACIDAD), name='privacidad'),
]
