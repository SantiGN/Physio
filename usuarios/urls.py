from django.contrib.auth.views import (
    LogoutView,
    PasswordResetConfirmView,
    PasswordResetCompleteView,
)
from django.urls import path, reverse_lazy
from django.views.generic import TemplateView

from . import legal as textos_legales
from . import views
from . import views_ayuda
from . import views_chat
from . import views_doble_factor
from . import views_notificaciones
from . import views_promociones
from . import views_reportes
from .forms import NuevaContrasenaForm


def proximamente(titulo, regresar):
    """Página provisional para funciones que aún no existen."""
    return TemplateView.as_view(
        template_name='paginas/proximamente.html',
        extra_context={'titulo': titulo, 'regresar': regresar},
    )


def legal(pestana, titulo, clausulas):
    """Términos y Privacidad usan la misma plantilla con dos pestañas."""
    return views.LegalView.as_view(
        pestana=pestana,
        titulo=titulo,
        clausulas=clausulas,
        ultima_actualizacion=textos_legales.ULTIMA_ACTUALIZACION,
    )


urlpatterns = [
    # El inicio es el buscador (RF-07). /especialistas/ usa la misma vista para no romper enlaces.
    path('', views.buscar_especialistas, name='inicio'),

    path('registro/', TemplateView.as_view(template_name='usuarios/registro.html'), name='registro'),
    path('registro/paciente/', views.RegistroPacienteView.as_view(), name='registro_paciente'),
    path('registro/especialista/', views.RegistroEspecialistaView.as_view(), name='registro_especialista'),

    path('entrar/', views.EntrarView.as_view(), name='entrar'),
    path('salir/', LogoutView.as_view(), name='salir'),
    path('sesion-expirada/', views.sesion_expirada, name='sesion_expirada'),
    path('sesion/estado/', views.sesion_estado, name='sesion_estado'),
    path('sesion/renovar/', views.sesion_renovar, name='sesion_renovar'),
    path('doble-factor/activar/', views_doble_factor.ActivarView.as_view(),
         name='doble_factor_activar'),
    path('doble-factor/verificar/', views_doble_factor.VerificarView.as_view(),
         name='doble_factor_verificar'),
    path('doble-factor/codigos/', views_doble_factor.CodigosView.as_view(),
         name='doble_factor_codigos'),
    path('recuperar-contrasena/', views.RecuperarContrasenaView.as_view(), name='recuperar_contrasena'),
    # Conserva ?desde= para que Regresar no pierda el origen
    path('recuperar-contrasena/enviado/', views.RecuperarEnviadoView.as_view(),
         name='recuperar_enviado'),
    path('recuperar-contrasena/<uidb64>/<token>/', PasswordResetConfirmView.as_view(
        template_name='usuarios/recuperar_nueva.html',
        form_class=NuevaContrasenaForm,
        success_url=reverse_lazy('recuperar_listo'),
    ), name='recuperar_confirmar'),
    path('recuperar-contrasena/listo/', PasswordResetCompleteView.as_view(
        template_name='usuarios/recuperar_listo.html',
    ), name='recuperar_listo'),
    # Ayuda es pública, sin sesión
    path('ayuda/', views_ayuda.MenuAyudaView.as_view(), name='ayuda'),
    path('ayuda/olvide-usuario/', views_ayuda.OlvideUsuarioView.as_view(), name='olvide_usuario'),
    path('ayuda/olvide-usuario/enviado/', TemplateView.as_view(
        template_name='ayuda/olvide_usuario_enviado.html'), name='olvide_usuario_enviado'),
    path('ayuda/mis-reportes/', views_ayuda.MisReportesView.as_view(), name='mis_reportes'),
    path('ayuda/seguimiento/', views_ayuda.SeguimientoReporteView.as_view(),
         name='seguimiento_reporte'),
    path('ayuda/enviada/', views_ayuda.incidencia_enviada, name='incidencia_enviada'),
    # Lista cerrada (views_ayuda.CATEGORIAS); otra palabra da 404
    path('ayuda/reportar/<slug:categoria>/', views_ayuda.ReportarIncidenciaView.as_view(),
         name='reportar_incidencia'),
    # Solo Soporte y el administrador; los demás, 404
    path('ayuda/imagenes/<int:pk>/', views_ayuda.imagen_incidencia, name='imagen_incidencia'),

    path('soporte/', views_ayuda.PanelSoporteView.as_view(), name='panel_soporte'),
    path('soporte/<int:pk>/', views_ayuda.DetalleIncidenciaView.as_view(),
         name='detalle_incidencia'),
    path('soporte/<int:pk>/estado/', views_ayuda.CambiarEstadoIncidenciaView.as_view(),
         name='cambiar_estado_incidencia'),
    path('soporte/<int:pk>/escalar/', views_ayuda.EscalarIncidenciaView.as_view(),
         name='escalar_incidencia'),

    
    path('mi-cuenta/', views.MiCuentaView.as_view(), name='mi_cuenta'),
    path('mi-cuenta/contrasena/', views.CambiarContrasenaView.as_view(), name='cambiar_contrasena'),
    path('mi-cuenta/eliminar/', views.EliminarCuentaView.as_view(), name='eliminar_cuenta'),

    path('mi-perfil/', views.MiPerfilView.as_view(), name='mi_perfil'),
    path('mi-perfil/documentos/', views.EnviarDocumentosView.as_view(), name='enviar_documentos'),
    path('mi-perfil/foto/', views.SubirFotoView.as_view(), name='subir_foto'),
    path('mi-perfil/foto/quitar/', views.quitar_foto, name='quitar_foto'),
    path('mi-perfil/vista-previa/', views.VistaPreviaPerfilView.as_view(),
         name='vista_previa_perfil'),
    # Solo el dueño o un administrador; los demás, 404
    path('documentos/<int:pk>/<str:tipo>/', views.ver_documento, name='ver_documento'),
    path('mi-agenda/', views.MiAgendaView.as_view(), name='mi_agenda'),
    path('mi-agenda/agregar/<int:dia>/', views.AgregarHorarioView.as_view(),
         name='agregar_horario'),
    path('mi-agenda/<int:pk>/editar/', views.EditarHorarioView.as_view(), name='editar_horario'),
    path('mi-agenda/<int:pk>/eliminar/', views.eliminar_horario, name='eliminar_horario'),
    path('mis-promociones/', views_promociones.MisPromocionesView.as_view(),
         name='mis_promociones'),
    # Va antes de responder_codigo: si no, "proponer" se tomaría como acción
    path('mis-promociones/<int:pk>/proponer/', views_promociones.ContraproponerView.as_view(),
         name='contraproponer_codigo'),
    path('mis-promociones/<int:pk>/<str:accion>/', views_promociones.responder_codigo,
         name='responder_codigo'),
    path('marketing/', views_promociones.PanelMarketingView.as_view(), name='panel_marketing'),
    path('marketing/<int:pk>/proponer/', views_promociones.NuevaPropuestaView.as_view(),
         name='nueva_propuesta_codigo'),
    path('marketing/<int:pk>/<str:accion>/', views_promociones.responder_contrapropuesta_view,
         name='responder_contrapropuesta'),

    # Buscar y ver perfiles no pide sesión
    path('especialistas/', views.buscar_especialistas, name='buscar_especialistas'),
    path('especialistas/<int:pk>/', views.perfil_especialista, name='perfil_especialista'),
    # La carpeta es privada: la foto solo sale por esta vista
    path('especialistas/<int:pk>/foto/', views.foto_perfil, name='foto_perfil'),
    path('especialistas/<int:pk>/agendar/', views.agendar_cita, name='agendar_cita'),
    path('chat/', views_chat.ListaChatView.as_view(), name='chat'),
    path('chat/especialista/<int:pk>/', views_chat.ChatConEspecialistaView.as_view(),
         name='chat_especialista'),
    path('chat/<int:pk>/', views_chat.ConversacionView.as_view(), name='chat_conversacion'),
    # No renueva la sesión (usuarios/middleware.py)
    path('chat/<int:pk>/nuevos/', views_chat.mensajes_nuevos, name='chat_nuevos'),
    path('reportar/especialista/<int:pk>/', views_reportes.ReportarEspecialistaView.as_view(),
         name='reportar_especialista'),
    path('reportar/chat/<int:pk>/', views_reportes.ReportarChatView.as_view(),
         name='reportar_chat'),
    path('reportar/enviado/', views_reportes.reporte_enviado, name='reporte_enviado'),
    path('citas/solicitar/', views.SolicitarCitaView.as_view(), name='solicitar_cita'),

    path('mis-citas/', views.MisCitasView.as_view(), name='mis_citas'),
    path('mis-citas/<int:pk>/cancelar/', views.cancelar_cita, name='cancelar_cita'),
    path('mis-citas/<int:pk>/reprogramar/', views.ReprogramarCitaView.as_view(),
         name='reprogramar_cita'),
    path('mis-citas/<int:pk>/reprogramar/confirmar/',
         views.ReprogramarCitaConfirmarView.as_view(), name='reprogramar_cita_confirmar'),
    path('mis-citas/<int:pk>/calificar/', views.CalificarCitaView.as_view(),
         name='calificar_cita'),
    path('resenas/<int:pk>/comentar/', views.comentar_resena, name='comentar_resena'),
    path('citas/', views.CitasEspecialistaView.as_view(), name='citas_especialista'),
    # Va antes de responder_cita: si no, "reprogramar" se tomaría como acción.
    path('citas/<int:pk>/reprogramar/', views.ReprogramarCitaEspecialistaView.as_view(),
         name='reprogramar_cita_especialista'),
    path('citas/<int:pk>/reprogramar/confirmar/',
         views.ReprogramarCitaEspecialistaConfirmarView.as_view(),
         name='reprogramar_cita_especialista_confirmar'),
    path('citas/<int:pk>/<str:accion>/', views.responder_cita, name='responder_cita'),

    path('notificaciones/', views_notificaciones.NotificacionesView.as_view(),
         name='notificaciones'),
    path('notificaciones/marcar-leidas/', views_notificaciones.marcar_todas_leidas,
         name='marcar_notificaciones'),
    path('notificaciones/<int:pk>/', views_notificaciones.abrir_notificacion,
         name='abrir_notificacion'),

    path('terminos/', legal('terminos', 'Términos y condiciones',
                            textos_legales.CLAUSULAS_TERMINOS), name='terminos'),
    path('privacidad/', legal('privacidad', 'Política de privacidad',
                              textos_legales.CLAUSULAS_PRIVACIDAD), name='privacidad'),
]
