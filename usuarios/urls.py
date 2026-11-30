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
    """Página provisional para funciones que aún no existen.
    regresar: nombre de la ruta a la que lleva el botón "Regresar"."""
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
    # El inicio es el buscador de especialistas (RF-07), con o sin sesión.
    # /especialistas/ (más abajo) usa la misma vista para no romper enlaces.
    path('', views.buscar_especialistas, name='inicio'),

    # Registro
    path('registro/', TemplateView.as_view(template_name='usuarios/registro.html'), name='registro'),
    path('registro/paciente/', views.RegistroPacienteView.as_view(), name='registro_paciente'),
    path('registro/especialista/', views.RegistroEspecialistaView.as_view(), name='registro_especialista'),

    # Sesión
    path('entrar/', views.EntrarView.as_view(), name='entrar'),
    path('salir/', LogoutView.as_view(), name='salir'),
    path('sesion-expirada/', views.sesion_expirada, name='sesion_expirada'),
    # Las usa js/sesion.js para avisar y mandar a Sesión expirada sin recargar
    path('sesion/estado/', views.sesion_estado, name='sesion_estado'),
    path('sesion/renovar/', views.sesion_renovar, name='sesion_renovar'),
    # Doble factor del panel interno (solo cuentas de staff; views_doble_factor.py)
    path('doble-factor/activar/', views_doble_factor.ActivarView.as_view(),
         name='doble_factor_activar'),
    path('doble-factor/verificar/', views_doble_factor.VerificarView.as_view(),
         name='doble_factor_verificar'),
    path('doble-factor/codigos/', views_doble_factor.CodigosView.as_view(),
         name='doble_factor_codigos'),
    path('recuperar-contrasena/', views.RecuperarContrasenaView.as_view(), name='recuperar_contrasena'),
    # "Revisa tu correo": conserva ?desde= para que Regresar no pierda el origen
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
    # Ayuda (pública, sin sesión): menú, Olvidé mi usuario e incidencias (views_ayuda.py)
    path('ayuda/', views_ayuda.MenuAyudaView.as_view(), name='ayuda'),
    path('ayuda/olvide-usuario/', views_ayuda.OlvideUsuarioView.as_view(), name='olvide_usuario'),
    path('ayuda/olvide-usuario/enviado/', TemplateView.as_view(
        template_name='ayuda/olvide_usuario_enviado.html'), name='olvide_usuario_enviado'),
    path('ayuda/mis-reportes/', views_ayuda.MisReportesView.as_view(), name='mis_reportes'),
    path('ayuda/seguimiento/', views_ayuda.SeguimientoReporteView.as_view(),
         name='seguimiento_reporte'),
    path('ayuda/enviada/', views_ayuda.incidencia_enviada, name='incidencia_enviada'),
    # <categoria> es una lista cerrada (views_ayuda.CATEGORIAS); otra palabra da 404
    path('ayuda/reportar/<slug:categoria>/', views_ayuda.ReportarIncidenciaView.as_view(),
         name='reportar_incidencia'),
    # Imágenes de una incidencia: solo Soporte y el administrador; los demás, 404
    path('ayuda/imagenes/<int:pk>/', views_ayuda.imagen_incidencia, name='imagen_incidencia'),

    # Panel de Soporte: solo rol soporte; otro rol, 403. Cambios solo por POST.
    path('soporte/', views_ayuda.PanelSoporteView.as_view(), name='panel_soporte'),
    path('soporte/<int:pk>/', views_ayuda.DetalleIncidenciaView.as_view(),
         name='detalle_incidencia'),
    path('soporte/<int:pk>/estado/', views_ayuda.CambiarEstadoIncidenciaView.as_view(),
         name='cambiar_estado_incidencia'),
    path('soporte/<int:pk>/escalar/', views_ayuda.EscalarIncidenciaView.as_view(),
         name='escalar_incidencia'),

    
    # Mi cuenta (RF-03)
    path('mi-cuenta/', views.MiCuentaView.as_view(), name='mi_cuenta'),
    path('mi-cuenta/contrasena/', views.CambiarContrasenaView.as_view(), name='cambiar_contrasena'),
    path('mi-cuenta/eliminar/', views.EliminarCuentaView.as_view(), name='eliminar_cuenta'),

    # Interfaz del especialista (Fase 3, sección 3). Solo rol especialista; otro rol: 403.
    # "Mi perfil y verificación" es su pantalla de inicio.
    path('mi-perfil/', views.MiPerfilView.as_view(), name='mi_perfil'),
    # Envío de título y cédula (RF-04): recibe el formulario de la sección "Documentos"
    path('mi-perfil/documentos/', views.EnviarDocumentosView.as_view(), name='enviar_documentos'),
    # Foto de perfil (subir y quitar solo por POST) y "Ver cómo me ven los pacientes"
    path('mi-perfil/foto/', views.SubirFotoView.as_view(), name='subir_foto'),
    path('mi-perfil/foto/quitar/', views.quitar_foto, name='quitar_foto'),
    path('mi-perfil/vista-previa/', views.VistaPreviaPerfilView.as_view(),
         name='vista_previa_perfil'),
    # Fotos de una solicitud: solo el dueño o un administrador; los demás, 404
    path('documentos/<int:pk>/<str:tipo>/', views.ver_documento, name='ver_documento'),
    # Horario de atención (RF-14): una tarjeta por día y solo sus propios rangos.
    # Agregar, editar y eliminar guardan solo por POST (con token CSRF).
    path('mi-agenda/', views.MiAgendaView.as_view(), name='mi_agenda'),
    path('mi-agenda/agregar/<int:dia>/', views.AgregarHorarioView.as_view(),
         name='agregar_horario'),
    path('mi-agenda/<int:pk>/editar/', views.EditarHorarioView.as_view(), name='editar_horario'),
    path('mi-agenda/<int:pk>/eliminar/', views.eliminar_horario, name='eliminar_horario'),
    # Mis promociones (RF-20, views_promociones.py): códigos que Marketing le propone.
    # Aceptar y Rechazar solo por POST; el código de otro especialista da 404.
    path('mis-promociones/', views_promociones.MisPromocionesView.as_view(),
         name='mis_promociones'),
    # "Proponer cambios" va ANTES de responder_codigo: si no, "proponer" se tomaría como acción
    path('mis-promociones/<int:pk>/proponer/', views_promociones.ContraproponerView.as_view(),
         name='contraproponer_codigo'),
    path('mis-promociones/<int:pk>/<str:accion>/', views_promociones.responder_codigo,
         name='responder_codigo'),
    # Panel de Marketing (RF-19): crear códigos, ver sus usos y negociar. Solo rol
    # marketing; otro rol: 403. Solo sus códigos; el de otra cuenta da 404.
    path('marketing/', views_promociones.PanelMarketingView.as_view(), name='panel_marketing'),
    path('marketing/<int:pk>/proponer/', views_promociones.NuevaPropuestaView.as_view(),
         name='nueva_propuesta_codigo'),
    path('marketing/<int:pk>/<str:accion>/', views_promociones.responder_contrapropuesta_view,
         name='responder_contrapropuesta'),
    # El "Chat" del menú del especialista usa la ruta 'chat' de abajo

    # Directorio y búsqueda (RF-07) y perfil público (RF-06): no piden sesión
    path('especialistas/', views.buscar_especialistas, name='buscar_especialistas'),
    path('especialistas/<int:pk>/', views.perfil_especialista, name='perfil_especialista'),
    # Su foto: la carpeta es privada, así que solo sale por esta vista (revisa permisos)
    path('especialistas/<int:pk>/foto/', views.foto_perfil, name='foto_perfil'),
    # Agendar cita: calendario del especialista (RF-14). Pública, sin sesión.
    path('especialistas/<int:pk>/agendar/', views.agendar_cita, name='agendar_cita'),
    # Chat (RF-09, views_chat.py). Solo los dos participantes ven una conversación;
    # los demás, 404. "¡Escríbeme!" del perfil usa chat/especialista/<perfil>/.
    path('chat/', views_chat.ListaChatView.as_view(), name='chat'),
    path('chat/especialista/<int:pk>/', views_chat.ChatConEspecialistaView.as_view(),
         name='chat_especialista'),
    path('chat/<int:pk>/', views_chat.ConversacionView.as_view(), name='chat_conversacion'),
    # Lo consulta js/chat.js cada 5 s. NO renueva la sesión (usuarios/middleware.py)
    path('chat/<int:pk>/nuevos/', views_chat.mensajes_nuevos, name='chat_nuevos'),
    # Reportar a un usuario (RF-18, views_reportes.py). Con sesión; entra como
    # incidencia "Reporte de usuario" al panel de Soporte.
    path('reportar/especialista/<int:pk>/', views_reportes.ReportarEspecialistaView.as_view(),
         name='reportar_especialista'),
    path('reportar/chat/<int:pk>/', views_reportes.ReportarChatView.as_view(),
         name='reportar_chat'),
    path('reportar/enviado/', views_reportes.reporte_enviado, name='reporte_enviado'),
    # "Confirmar cita": una hora del calendario (?perfil=&fecha=&hora=, validados en
    # el servidor). El botón "Confirmar cita" manda POST y guarda la cita "solicitada".
    path('citas/solicitar/', views.SolicitarCitaView.as_view(), name='solicitar_cita'),

    # Citas del paciente (RF-08). Solo las suyas; la de otro da 404.
    path('mis-citas/', views.MisCitasView.as_view(), name='mis_citas'),
    path('mis-citas/<int:pk>/cancelar/', views.cancelar_cita, name='cancelar_cita'),
    # Reprogramar (CU-10): calendario y luego "Antes"/"Ahora" con Confirmar cambio (POST)
    path('mis-citas/<int:pk>/reprogramar/', views.ReprogramarCitaView.as_view(),
         name='reprogramar_cita'),
    path('mis-citas/<int:pk>/reprogramar/confirmar/',
         views.ReprogramarCitaConfirmarView.as_view(), name='reprogramar_cita_confirmar'),
    # Calificar una cita completada (RF-10). Solo las del paciente; la de otro da 404.
    path('mis-citas/<int:pk>/calificar/', views.CalificarCitaView.as_view(),
         name='calificar_cita'),
    # Comentar una reseña del perfil público (RF-11). Solo POST, con sesión.
    path('resenas/<int:pk>/comentar/', views.comentar_resena, name='comentar_resena'),
    # Pestaña "Citas" del especialista (RF-15): solicitudes pendientes, próximas
    # confirmadas y por marcar como completadas. Solo rol especialista; otro rol: 403.
    path('citas/', views.CitasEspecialistaView.as_view(), name='citas_especialista'),
    # Reprogramar desde el especialista. Va ANTES de responder_cita: si no,
    # "citas/5/reprogramar/" la tomaría esa ruta como si "reprogramar" fuera una acción.
    path('citas/<int:pk>/reprogramar/', views.ReprogramarCitaEspecialistaView.as_view(),
         name='reprogramar_cita_especialista'),
    path('citas/<int:pk>/reprogramar/confirmar/',
         views.ReprogramarCitaEspecialistaConfirmarView.as_view(),
         name='reprogramar_cita_especialista_confirmar'),
    # Botones Confirmar, Rechazar, Cancelar y Marcar como completada (solo POST)
    path('citas/<int:pk>/<str:accion>/', views.responder_cita, name='responder_cita'),

    # Notificaciones (RF-12, views_notificaciones.py). Con sesión; solo las propias,
    # la de otra persona da 404. "Marcar todas como leídas" solo por POST.
    path('notificaciones/', views_notificaciones.NotificacionesView.as_view(),
         name='notificaciones'),
    path('notificaciones/marcar-leidas/', views_notificaciones.marcar_todas_leidas,
         name='marcar_notificaciones'),
    path('notificaciones/<int:pk>/', views_notificaciones.abrir_notificacion,
         name='abrir_notificacion'),

    # Legales
    path('terminos/', legal('terminos', 'Términos y condiciones',
                            textos_legales.CLAUSULAS_TERMINOS), name='terminos'),
    path('privacidad/', legal('privacidad', 'Política de privacidad',
                              textos_legales.CLAUSULAS_PRIVACIDAD), name='privacidad'),
]
