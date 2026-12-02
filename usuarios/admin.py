import logging

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.utils import unquote
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied
from django.db import models, transaction
from django.db.models import Count
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.template.defaultfilters import linebreaksbr
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import auditoria, doble_factor, moderacion, notificaciones, registro_seguridad
from .almacen import AlmacenDocumentos
from .citas import cancelar_por_suspension
from .promociones import contar_usos
from .models import (
    AccionModeracion, AlertaChat, Cita, CodigoDescuento, ComentarioResena, PropuestaCodigo, Conversacion, HorarioAtencion, Incidencia, Mensaje, MotivoOcultar,
    Notificacion, PerfilEspecialista, RegistroAuditoria, Resena, SolicitudVerificacion, Usuario,
)

# Sin el enlace "Ver el sitio" de arriba: el administrador trabaja solo en el panel
# (las páginas de la app lo regresan aquí, usuarios/middleware.py). "Cambiar
# contraseña" y "Cerrar sesión" son los enlaces que ya trae el panel de Django.
admin.site.site_url = None


# Inicio de sesión del panel interno con la misma espera creciente por usuario que Entrar
# (usuarios/espera_login.py). Antes este formulario solo tenía el bloqueo de axes.
# Mientras corre la espera, no se revisa la contraseña: se regresa a la misma página con
# el aviso. Al entrar bien, el navegador queda como dispositivo conocido (no espera).
# El doble factor se sigue pidiendo después, igual que siempre (DobleFactorMiddleware).
_login_del_panel = admin.site.login


def login_con_espera(request, extra_context=None):
    from . import espera_login
    from .views import aviso_espera
    if request.method == 'POST':
        usuario = request.POST.get('username', '')
        segundos = espera_login.segundos_de_espera(request, usuario)
        if segundos:
            registro_seguridad.registrar(
                'entrar_espera_usuario', request=request, segundos=segundos, panel=True,
                **registro_seguridad.cuenta_intentada(usuario[:150]))
            messages.error(request, aviso_espera(segundos))
            return redirect(request.get_full_path())
    respuesta = _login_del_panel(request, extra_context)
    if request.method == 'POST' and request.user.is_authenticated:
        espera_login.recordar_dispositivo(request, respuesta, request.user.get_username())
    return respuesta


admin.site.login = login_con_espera


class AuditaBorradoMixin:
    """Todo lo que el administrador borra desde el panel queda en el registro de auditoría
    (acción "borrar", tipo y número del objeto), en la misma transacción que el borrado.
    Va ANTES de la clase del panel: class XAdmin(AuditaBorradoMixin, admin.ModelAdmin)."""

    def delete_model(self, request, obj):
        with transaction.atomic():
            auditoria.registrar(request.user, auditoria.Accion.BORRAR, obj)
            super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        with transaction.atomic():
            for obj in list(queryset):
                auditoria.registrar(request.user, auditoria.Accion.BORRAR, obj)
            super().delete_queryset(request, queryset)


@admin.register(Usuario)
class UsuarioAdmin(AuditaBorradoMixin, UserAdmin):
    # Formulario para editar un usuario existente
    fieldsets = UserAdmin.fieldsets + (
        ('Rol en el sistema', {'fields': ('rol',)}),
        ('Contacto', {'fields': ('telefono', 'mostrar_telefono')}),
        ('Legal', {'fields': ('terminos_aceptados_en', 'datos_sensibles_aceptados_en')}),
    )
    # Formulario para crear un usuario nuevo
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Datos de contacto', {'fields': ('email',)}),
        ('Rol en el sistema', {'fields': ('rol',)}),
    )
    list_display = ('username', 'email', 'first_name', 'last_name', 'rol', 'is_staff')
    list_filter = ('rol', 'is_staff', 'is_active')
    actions = ['quitar_espera_login']

    @admin.action(description='Quitar la espera de inicio de sesión', permissions=['change'])
    def quitar_espera_login(self, request, queryset):
        """Borra los intentos fallidos (axes, todas las IP) de las cuentas elegidas: pueden
        intentar entrar de inmediato. Lo mismo que python manage.py axes_reset_username."""
        from . import espera_login
        for usuario in queryset:
            espera_login.quitar_espera(usuario.get_username())
            registro_seguridad.registrar('admin_quitar_espera', usuario_id=request.user.pk,
                                         cuenta=usuario.pk)
        total = queryset.count()
        self.message_user(request, f'Se quitó la espera de inicio de sesión de {total} '
                                   f'cuenta{"" if total == 1 else "s"}.', messages.SUCCESS)
    # Son la prueba de cuándo aceptó la persona: nadie las cambia a mano, ni el administrador
    readonly_fields = ('terminos_aceptados_en', 'datos_sensibles_aceptados_en')

    def save_model(self, request, obj, form, change):
        """Al desactivar una cuenta (suspenderla), sus citas futuras se cancelan y la otra
        persona de cada una recibe un aviso (citas.cancelar_por_suspension). Todo en una
        transacción: si algo falla, la cuenta tampoco se desactiva. Al reactivarla las
        citas canceladas NO se restauran."""
        cambio_activa = change and 'is_active' in form.changed_data
        suspendida = cambio_activa and not obj.is_active
        with transaction.atomic():
            super().save_model(request, obj, form, change)
            canceladas = cancelar_por_suspension(obj) if suspendida else 0
            if cambio_activa:
                auditoria.registrar(
                    request.user,
                    auditoria.Accion.REVERTIR_SUSPENSION if obj.is_active
                    else auditoria.Accion.SUSPENDER, obj)
            if cambio_activa and obj.is_active:
                # Si la suspendió una acción sobre un reporte, queda anotado como revertida
                moderacion.cerrar_suspensiones(obj, request.user)
        if canceladas == 1:
            self.message_user(request, 'Se canceló 1 cita futura de esta cuenta y se avisó '
                                       'a la otra persona.', messages.INFO)
        elif canceladas:
            self.message_user(request, f'Se cancelaron {canceladas} citas futuras de esta '
                                       'cuenta y se avisó a la otra persona de cada una.',
                              messages.INFO)

    def get_deleted_objects(self, objs, request):
        """Permite eliminar la cuenta de un especialista aunque tenga solicitudes o citas.

        Las solicitudes de verificación no se pueden borrar solas desde el panel
        (SolicitudVerificacionAdmin.has_delete_permission), así que Django diría
        "no tienes permiso para borrar los objetos relacionados". Al eliminar la
        CUENTA sí deben borrarse con ella (y sus fotos), así que quitamos ese aviso.
        """
        eliminados, conteo, permisos_faltantes, protegidos = super().get_deleted_objects(
            objs, request)
        permisos_faltantes.discard(SolicitudVerificacion._meta.verbose_name)
        permisos_faltantes.discard(Cita._meta.verbose_name)  # igual con sus citas
        # ...y con sus reseñas y comentarios (solo se ocultan desde el panel)
        permisos_faltantes.discard(Resena._meta.verbose_name)
        permisos_faltantes.discard(ComentarioResena._meta.verbose_name)
        # ...y con sus conversaciones del chat (en el panel solo se consultan)
        permisos_faltantes.discard(Conversacion._meta.verbose_name)
        # ...y con los códigos de descuento del especialista (en el panel solo se consultan)
        permisos_faltantes.discard(CodigoDescuento._meta.verbose_name)
        permisos_faltantes.discard(PropuestaCodigo._meta.verbose_name)  # su historial
        # ...y con sus notificaciones (en el panel solo se consultan)
        permisos_faltantes.discard(Notificacion._meta.verbose_name)
        return eliminados, conteo, permisos_faltantes, protegidos


def campos_privados(modelo):
    """Nombres de los campos de archivo del modelo guardados en la carpeta privada
    (usuarios/almacen.py: AlmacenDocumentos y AlmacenCifrado, que hereda de él).

    Esos archivos no tienen URL pública (almacen.url() da error a propósito), así que el
    panel NUNCA debe mostrarlos con el widget normal de Django (que llama a url() y daba
    NotImplementedError) ni dejar subirlos sin pasar por limpiar_imagen().
    """
    return tuple(
        campo.name for campo in modelo._meta.concrete_fields
        if isinstance(campo, models.FileField) and isinstance(campo.storage, AlmacenDocumentos))


class ArchivosPrivadosMixin:
    """Quita del formulario del panel los archivos de la carpeta privada.

    En su lugar, cada ModelAdmin muestra un campo de solo lectura con un enlace a la
    vista protegida que los sirve (ver_documento, foto_perfil o imagen_incidencia), que
    revisa permisos y el doble factor. Va ANTES de la clase del panel.
    """

    def get_exclude(self, request, obj=None):
        return tuple(super().get_exclude(request, obj) or ()) + campos_privados(self.model)


@admin.register(PerfilEspecialista)
class PerfilEspecialistaAdmin(ArchivosPrivadosMixin, AuditaBorradoMixin, admin.ModelAdmin):
    list_display = ('usuario', 'especialidad', 'estado', 'ciudad', 'municipio',
                    'estado_verificacion', 'oculto')
    list_filter = ('estado_verificacion', 'oculto', 'estado')
    actions = ['quitar_foto']

    # oculto: solo cambia con una acción sobre un reporte escalado y se revierte en
    # "Acciones de moderación". Foto: se ve con la vista protegida foto_perfil y solo la
    # sube el especialista (así pasa por limpiar_imagen). El Administrador puede QUITARLA
    # si es inapropiada (botón "Quitar foto de perfil" y acción de la lista).
    def get_readonly_fields(self, request, obj=None):
        foto = 'foto_con_boton' if self.puede_quitar_foto(request) else 'foto_protegida'
        return ('oculto', foto)

    @admin.display(description='Foto de perfil')
    def foto_protegida(self, obj):
        if obj is None or obj.pk is None or not obj.foto:
            return 'Sin foto'
        url = reverse('foto_perfil', args=[obj.pk])
        return format_html('<a href="{}" target="_blank" rel="noopener">Ver la foto de perfil</a>',
                           url)

    @admin.display(description='Foto de perfil')
    def foto_con_boton(self, obj):
        """El enlace a la foto y, si tiene foto, el botón que lleva a la confirmación."""
        enlace = self.foto_protegida(obj)
        if obj is None or obj.pk is None or not obj.foto:
            return enlace
        url = reverse('admin:usuarios_perfilespecialista_quitar_foto', args=[obj.pk])
        return format_html('{} <a class="button" href="{}" style="margin-left:12px">'
                           'Quitar foto de perfil</a>', enlace, url)

    # --- Quitar foto de perfil (solo el Administrador con el doble factor verificado) ---

    def puede_quitar_foto(self, request):
        """Solo el Administrador (no Soporte, Marketing ni otra cuenta de staff), con el
        doble factor ya verificado en esta sesión y permiso para cambiar perfiles.
        getattr: la pantalla de entrar del panel pregunta esto con un visitante sin sesión."""
        return (getattr(request.user, 'es_administrador', False)
                and doble_factor.verificado(request)
                and self.has_change_permission(request))

    def has_quitar_foto_permission(self, request):
        # Django lo pide para mostrar la acción de la lista (permissions=['quitar_foto'])
        return self.puede_quitar_foto(request)

    def get_urls(self):
        # admin_view: exige sesión de staff y revisa el token CSRF en los POST
        vista = self.admin_site.admin_view(require_http_methods(['GET', 'POST'])(
            self.vista_quitar_foto))
        return [
            path('<int:pk>/quitar-foto/', vista, name='usuarios_perfilespecialista_quitar_foto'),
        ] + super().get_urls()

    def vista_quitar_foto(self, request, pk):
        """Botón del detalle. GET: pantalla de confirmación con el motivo. POST con CSRF y
        un motivo válido: la quita. Sin motivo (o "Otro" sin explicar): la misma pantalla
        con el error (400) y la foto sigue."""
        if not self.puede_quitar_foto(request):
            raise PermissionDenied
        perfil = PerfilEspecialista.objects.select_related('usuario').filter(pk=pk).first()
        if perfil is None:
            raise Http404
        url_perfil = reverse('admin:usuarios_perfilespecialista_change', args=[perfil.pk])
        if not perfil.foto:
            self.message_user(request, 'Este perfil no tiene foto.', messages.INFO)
            return redirect(url_perfil)
        if request.method == 'POST':
            form = moderacion.MotivoQuitarFotoForm(request.POST)
            if form.is_valid():
                self.quitar_fotos(request, [perfil], form.cleaned_data)
                return redirect(url_perfil)
            return self.pantalla_quitar_foto(request, [perfil], cancelar=url_perfil,
                                             form=form, status=400)
        return self.pantalla_quitar_foto(request, [perfil], cancelar=url_perfil)

    @admin.action(description='Quitar foto de perfil', permissions=['quitar_foto'])
    def quitar_foto(self, request, queryset):
        """Acción de la lista: primero la confirmación (con el motivo), luego se quitan.
        El mismo motivo vale para todos los perfiles elegidos."""
        if not self.puede_quitar_foto(request):
            raise PermissionDenied
        con_foto = [perfil for perfil in queryset.select_related('usuario') if perfil.foto]
        if not con_foto:
            self.message_user(request, 'Ninguno de los perfiles elegidos tiene foto.',
                              messages.WARNING)
            return None
        form = None
        if 'confirmar' in request.POST:
            form = moderacion.MotivoQuitarFotoForm(request.POST)
            if form.is_valid():
                self.quitar_fotos(request, con_foto, form.cleaned_data)
                return None  # None = vuelve a la lista
        return self.pantalla_quitar_foto(request, con_foto, cancelar=request.get_full_path(),
                                         en_lista=True, form=form,
                                         status=400 if form is not None else 200)

    def quitar_fotos(self, request, perfiles, datos):
        """Quita la foto de cada perfil (moderacion.quitar_foto_de_perfil, que también avisa
        al especialista) y lo anota en el historial del panel y en el registro de seguridad
        (números y la clave del motivo de la lista; nunca la imagen ni el texto libre).
        datos: cleaned_data de MotivoQuitarFotoForm."""
        motivo, detalle = datos['motivo'], datos['detalle']
        texto_lista = dict(moderacion.MOTIVOS_FOTO)[motivo]
        quitadas = 0
        for perfil in perfiles:
            if moderacion.quitar_foto_de_perfil(perfil.pk, request.user, motivo, detalle):
                quitadas += 1
                self.log_change(request, perfil, 'Foto de perfil quitada por el administrador. '
                                                 f'Motivo: {texto_lista}.')
                registro_seguridad.registrar('admin_quitar_foto', logging.INFO,
                                             request=request, perfil_id=perfil.pk,
                                             motivo=motivo)
        if quitadas:
            self.message_user(request, f'Se quitó la foto de {quitadas} perfil(es). Ahora se '
                                       'muestran sus iniciales.', messages.SUCCESS)
        if quitadas < len(perfiles):
            self.message_user(request, f'{len(perfiles) - quitadas} perfil(es) ya no tenían '
                                       'foto y no cambiaron.', messages.WARNING)

    def pantalla_quitar_foto(self, request, perfiles, cancelar, en_lista=False, form=None,
                             status=200):
        return TemplateResponse(request, 'admin/usuarios/perfilespecialista/quitar_foto.html', {
            **self.admin_site.each_context(request),
            'title': 'Quitar foto de perfil',
            'opts': self.model._meta,
            'perfiles': perfiles,
            'en_lista': en_lista,  # True: viene de la lista y hay que reenviar las casillas
            'action_checkbox_name': ACTION_CHECKBOX_NAME,
            'cancelar': cancelar,
            'form': form or moderacion.MotivoQuitarFotoForm(),
        }, status=status)
    search_fields = ('usuario__username', 'usuario__first_name', 'usuario__last_name',
                     'especialidad', 'ciudad', 'municipio')


@admin.register(HorarioAtencion)
class HorarioAtencionAdmin(AuditaBorradoMixin, admin.ModelAdmin):
    """Horarios de atención (RF-14). Al guardar, Django revisa HorarioAtencion.clean():
    fin después del inicio, al menos una hora y sin encimarse con otro rango."""

    list_display = ('especialista', 'dia_semana', 'hora_inicio', 'hora_fin')
    list_filter = ('dia_semana',)
    search_fields = ('especialista__username', 'especialista__first_name',
                     'especialista__last_name')
    list_select_related = ('especialista',)
    ordering = ('especialista__first_name', 'especialista__last_name', 'dia_semana', 'hora_inicio')


@admin.register(Cita)
class CitaAdmin(admin.ModelAdmin):
    """Citas (RF-08, RF-15): el administrador solo las CONSULTA.

    Nadie las crea ni las edita desde aquí: las crea el paciente desde "Agendar cita"
    y el estado lo cambian el paciente (cancelar, reprogramar) y el especialista
    (confirmar, rechazar, cancelar, reprogramar, marcar como completada) desde sus
    pantallas, que revisan todas las reglas.
    """

    list_display = ('fecha_hora', 'especialista', 'paciente', 'estado', 'fecha_creacion')
    list_filter = ('estado',)
    search_fields = ('especialista__username', 'especialista__first_name',
                     'especialista__last_name', 'paciente__username',
                     'paciente__first_name', 'paciente__last_name')
    list_select_related = ('especialista', 'paciente')
    fields = ('paciente', 'especialista', 'fecha_hora', 'estado', 'fecha_hora_anterior',
              'reprogramada_por', 'codigo', 'fecha_creacion', 'recordatorio_paciente_para',
              'recordatorio_especialista_para')
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # la página de la cita se ve en modo lectura

    def has_delete_permission(self, request, obj=None):
        # Solo se borran al eliminar la cuenta del paciente o del especialista
        return False


@admin.register(Notificacion)
class NotificacionAdmin(admin.ModelAdmin):
    """Notificaciones (RF-12): el administrador solo las CONSULTA.

    Las crea usuarios/notificaciones.py. Nadie las crea, edita ni borra desde
    aquí, y consultarlas no las marca como leídas. Se borran con la cuenta de su
    dueño o con la cita, conversación o código del que hablan.
    """

    list_display = ('fecha_creacion', 'usuario', 'tipo', 'leida')
    list_filter = ('tipo', 'leida')
    search_fields = ('usuario__username', 'usuario__first_name', 'usuario__last_name')
    list_select_related = ('usuario',)
    fields = ('usuario', 'tipo', 'mensaje', 'leida', 'fecha_creacion', 'cita',
              'conversacion', 'codigo', 'solicitud', 'incidencia', 'alerta')
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # se ve en modo lectura

    def has_delete_permission(self, request, obj=None):
        return False

    # --- "Novedades" de la portada del panel (templates/admin/index.html) ---

    def get_urls(self):
        # admin_view: exige sesión de staff y revisa el token CSRF en los POST.
        # Van ANTES de las de Django para que "novedades/..." no se tome como un número.
        vista = self.admin_site.admin_view
        return [
            path('novedades/<int:pk>/', vista(require_GET(self.abrir_novedad)),
                 name='usuarios_notificacion_abrir'),
            path('novedades/marcar-leidas/', vista(require_POST(self.marcar_novedades)),
                 name='usuarios_notificacion_marcar_leidas'),
        ] + super().get_urls()

    def mis_novedades(self, request):
        """Solo los avisos del panel de la persona con sesión: nunca los de otro."""
        return Notificacion.objects.filter(
            usuario=request.user, tipo__in=Notificacion.TIPOS_DEL_PANEL)

    def abrir_novedad(self, request, pk):
        """Marca el aviso como leído y lleva a la solicitud o la incidencia en el panel.
        El aviso de otro administrador (o de la app) da 404."""
        aviso = self.mis_novedades(request).filter(pk=pk).first()
        if aviso is None:
            raise Http404
        if not aviso.leida:
            Notificacion.objects.filter(pk=aviso.pk).update(leida=True)
        return redirect(notificaciones.enlace_de(aviso))

    def marcar_novedades(self, request):
        """Botón "Marcar todas como leídas" de la portada. Solo POST con token CSRF."""
        cambiadas = self.mis_novedades(request).filter(leida=False).update(leida=True)
        if cambiadas:
            self.message_user(request, 'Marcaste todas las novedades como leídas.',
                              messages.SUCCESS)
        return redirect('admin:index')


class PropuestaCodigoInline(admin.TabularInline):
    """Historial de la negociación de un código, dentro de su página. Solo lectura:
    nadie agrega, cambia ni borra pasos desde aquí (solo se agregan en la app)."""

    model = PropuestaCodigo
    fields = ('fecha', 'tipo', 'autor', 'beneficio', 'dirigido_a', 'vigencia_inicio',
              'vigencia_fin', 'cambios', 'nota')
    readonly_fields = fields
    ordering = ('fecha', 'pk')
    extra = 0
    can_delete = False
    show_change_link = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CodigoDescuento)
class CodigoDescuentoAdmin(admin.ModelAdmin):
    """Códigos de descuento (RF-19, RF-20), solo para consultar.

    Los crea Marketing desde /marketing/ y los acepta o rechaza el especialista
    desde "Mis promociones". Se borran solo al eliminar la cuenta del especialista.
    El historial de la negociación sale abajo, también en solo lectura
    (PropuestaCodigoInline): el administrador lo consulta para moderar.
    """

    inlines = [PropuestaCodigoInline]

    list_display = ('codigo', 'especialista', 'estado', 'vigencia_inicio', 'vigencia_fin',
                    'creado_por', 'usos')
    list_filter = ('estado',)
    search_fields = ('codigo', 'especialista__username', 'especialista__first_name',
                     'especialista__last_name')
    list_select_related = ('especialista', 'creado_por')
    fields = ('codigo', 'beneficio', 'dirigido_a', 'especialista', 'vigencia_inicio',
              'vigencia_fin',
              'estado', 'creado_por', 'fecha_creacion', 'fecha_respuesta')
    readonly_fields = fields

    def get_queryset(self, request):
        # Solo citas solicitadas, confirmadas o completadas (igual que en la app)
        return super().get_queryset(request).annotate(numero_usos=contar_usos())

    @admin.display(description='usos', ordering='numero_usos')
    def usos(self, obj):
        return obj.numero_usos

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --- Reseñas y comentarios (RF-13): el administrador solo los oculta o los muestra ---
# Moderación transparente: nunca se oculta algo por ser negativo, solo por un motivo
# de la lista (MotivoOcultar). Sin motivo no se puede ocultar.

class ModeracionAdminForm(forms.ModelForm):
    """Lo único que el administrador cambia: visible y el motivo.

    Ocultar sin motivo da error. Al mostrar otra vez, el motivo se borra.
    """

    class Meta:
        fields = ['visible', 'motivo_oculta']

    def clean(self):
        datos = super().clean()
        if datos.get('visible'):
            datos['motivo_oculta'] = ''
        elif not datos.get('motivo_oculta'):
            self.add_error('motivo_oculta', 'Elige el motivo para ocultarlo. Nunca se oculta '
                                            'algo solo por ser negativo.')
        return datos


def accion_ocultar(motivo):
    """Una acción de la lista por cada motivo: "Ocultar: lenguaje ofensivo", etc."""

    @admin.action(description=f'Ocultar: {motivo.label.lower()}', permissions=['change'])
    def accion(modeladmin, request, queryset):
        modeladmin.ocultar_varios(request, queryset, motivo)

    accion.__name__ = f'ocultar_{motivo.value}'
    return accion


class OcultarMostrarAdmin(admin.ModelAdmin):
    """Base para reseñas y comentarios.

    - Nadie los crea ni los borra desde aquí (los escriben los pacientes y se
      borran solo al eliminar la cuenta).
    - En el detalle solo se cambian "visible" y el motivo: el texto, las
      estrellas y el autor se ven pero no se pueden cambiar.
    - Al ocultar se guardan el motivo, quién y cuándo (oculta_por, oculta_en),
      y queda en el historial del admin con el motivo.
    """

    form = ModeracionAdminForm
    actions = [accion_ocultar(motivo) for motivo in MotivoOcultar] + ['mostrar']
    list_filter = ('visible', 'motivo_oculta')
    nombre = ''  # 'Reseña' o 'Comentario', para el historial
    editables = ('visible', 'motivo_oculta')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return [campo for campo in self.fields if campo not in self.editables]

    def texto_historial(self, obj):
        if obj.visible:
            return f'{self.nombre}: se muestra otra vez.'
        return f'{self.nombre}: oculto por moderación. Motivo: {obj.get_motivo_oculta_display()}.'

    def save_model(self, request, obj, form, change):
        """Desde el detalle: llena (o borra) quién lo ocultó y cuándo."""
        if not obj.visible and {'visible', 'motivo_oculta'} & set(form.changed_data):
            obj.oculta_por = request.user
            obj.oculta_en = timezone.now()
        elif obj.visible:
            obj.motivo_oculta, obj.oculta_por, obj.oculta_en = '', None, None
        with transaction.atomic():
            super().save_model(request, obj, form, change)
            if change and {'visible', 'motivo_oculta'} & set(form.changed_data):
                auditoria.registrar(
                    request.user,
                    auditoria.Accion.MOSTRAR if obj.visible else auditoria.Accion.OCULTAR, obj)

    def construct_change_message(self, request, form, formsets, add=False):
        # El historial dice qué pasó y el motivo, no solo "se cambió visible"
        if {'visible', 'motivo_oculta'} & set(form.changed_data):
            return self.texto_historial(form.instance)
        return super().construct_change_message(request, form, formsets, add)

    def ocultar_varios(self, request, queryset, motivo):
        cambiados = 0
        with transaction.atomic():
            for objeto in queryset:
                if objeto.visible or objeto.motivo_oculta != motivo:
                    objeto.ocultar(motivo, request.user)
                    auditoria.registrar(request.user, auditoria.Accion.OCULTAR, objeto)
                    self.log_change(request, objeto, self.texto_historial(objeto))
                    cambiados += 1
        self.message_user(request, f'{cambiados} elemento(s) ocultado(s). Motivo: '
                                   f'{motivo.label.lower()}.', messages.SUCCESS)

    @admin.action(description='Mostrar otra vez', permissions=['change'])
    def mostrar(self, request, queryset):
        cambiados = 0
        with transaction.atomic():
            for objeto in queryset.filter(visible=False):
                objeto.mostrar()
                auditoria.registrar(request.user, auditoria.Accion.MOSTRAR, objeto)
                self.log_change(request, objeto, self.texto_historial(objeto))
                cambiados += 1
        self.message_user(request, f'{cambiados} elemento(s) visible(s) otra vez.',
                          messages.SUCCESS)


@admin.register(Resena)
class ResenaAdmin(OcultarMostrarAdmin):
    nombre = 'Reseña'
    list_display = ('pk', 'especialista', 'paciente', 'calificacion', 'anonima', 'fecha',
                    'visible', 'motivo_oculta')
    search_fields = ('cita__especialista__username', 'cita__especialista__first_name',
                     'cita__especialista__last_name', 'cita__paciente__username')
    list_select_related = ('cita__especialista', 'cita__paciente')
    # El administrador SÍ ve quién escribió la reseña, aunque se haya publicado sin nombre
    fields = ('especialista', 'paciente', 'anonima', 'cita', 'calificacion', 'comentario',
              'fecha', 'visible', 'motivo_oculta', 'oculta_por', 'oculta_en')

    @admin.display(description='Especialista')
    def especialista(self, obj):
        return obj.cita.especialista

    @admin.display(description='Paciente')
    def paciente(self, obj):
        return obj.cita.paciente


@admin.register(ComentarioResena)
class ComentarioResenaAdmin(OcultarMostrarAdmin):
    nombre = 'Comentario'
    list_display = ('pk', 'resena', 'paciente', 'fecha', 'visible', 'motivo_oculta')
    search_fields = ('paciente__username', 'paciente__first_name', 'paciente__last_name')
    list_select_related = ('resena', 'paciente')
    fields = ('resena', 'paciente', 'comentario', 'fecha', 'visible', 'motivo_oculta',
              'oculta_por', 'oculta_en')

# --- Chat (RF-09): el administrador solo CONSULTA, para moderar en silencio ---
# Nadie crea, edita ni borra conversaciones o mensajes desde aquí (tampoco
# mensajes sueltos). Consultar NO marca nada como leído ni avisa a nadie: este
# panel nunca cambia "leído" (eso solo lo hace la pantalla del participante).
# Los mensajes no tienen pantalla propia: se ven dentro de su conversación.

class MensajeInline(admin.TabularInline):
    model = Mensaje
    fields = ('fecha_hora', 'remitente', 'texto', 'leido')
    readonly_fields = fields
    ordering = ('fecha_hora', 'pk')
    extra = 0
    can_delete = False
    show_change_link = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Conversacion)
class ConversacionAdmin(admin.ModelAdmin):
    list_display = ('pk', 'paciente', 'especialista', 'fecha_creacion', 'total_mensajes')
    search_fields = ('paciente__username', 'paciente__first_name', 'paciente__last_name',
                     'especialista__username', 'especialista__first_name',
                     'especialista__last_name')
    list_select_related = ('paciente', 'especialista')
    fields = ('paciente', 'especialista', 'fecha_creacion')
    readonly_fields = fields
    inlines = [MensajeInline]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(total=Count('mensajes'))

    def change_view(self, request, object_id, form_url='', extra_context=None):
        """Abrir una conversación para leerla queda en el registro de auditoría (RNF-11).
        Solo se anota el número de la conversación, nunca los mensajes. La lista de
        conversaciones solo muestra cuántos mensajes hay, así que no se anota."""
        conversacion = self.get_object(request, unquote(object_id))
        if conversacion is not None and self.has_view_permission(request, conversacion):
            auditoria.registrar(request.user, auditoria.Accion.CONSULTAR_CHAT, conversacion)
        return super().change_view(request, object_id, form_url, extra_context)

    @admin.display(description='Mensajes', ordering='total')
    def total_mensajes(self, obj):
        return obj.total

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # la página se ve en modo lectura

    def has_delete_permission(self, request, obj=None):
        # Solo se borran al eliminar la cuenta del paciente o del especialista
        return False


# --- Alertas por palabras marcadas en el chat (usuarios/palabras_marcadas.py) ---
# Solo el Administrador las ve (Soporte y los demás no, aunque tengan acceso al panel).
# Nadie las crea, edita ni borra desde aquí; solo se marcan como revisadas. No guardan
# el texto del mensaje: para leerlo, el enlace lleva a la conversación (consulta silenciosa).

class EstadoAlertaFilter(admin.SimpleListFilter):
    """Filtro por estado que, si no se elige nada, muestra solo las PENDIENTES."""

    title = 'estado'
    parameter_name = 'estado'
    TODAS = 'todas'
    PENDIENTES = 'pendientes'
    REVISADAS = 'revisadas'

    def lookups(self, request, model_admin):
        return [(self.PENDIENTES, 'Pendientes'), (self.REVISADAS, 'Revisadas'),
                (self.TODAS, 'Todas')]

    def elegido(self):
        valor = self.value()
        return valor if valor in (self.TODAS, self.REVISADAS) else self.PENDIENTES

    def queryset(self, request, queryset):
        elegido = self.elegido()
        if elegido == self.TODAS:
            return queryset
        return queryset.filter(revisada=(elegido == self.REVISADAS))

    def choices(self, changelist):
        for valor, texto in self.lookup_choices:
            yield {
                'selected': self.elegido() == valor,
                'query_string': changelist.get_query_string({self.parameter_name: valor}),
                'display': texto,
            }


@admin.register(AlertaChat)
class AlertaChatAdmin(admin.ModelAdmin):
    list_display = ('fecha', 'enlace_conversacion', 'participantes', 'palabra',
                    'coincidencias', 'estado_texto')
    list_filter = (EstadoAlertaFilter,)
    list_select_related = ('conversacion__paciente', 'conversacion__especialista',
                           'revisada_por')
    actions = ['marcar_revisadas']
    fields = ('enlace_conversacion', 'participantes', 'palabra', 'coincidencias', 'fecha',
              'ultima_en', 'estado_texto', 'revisada_por', 'revisada_en')
    readonly_fields = fields

    # Solo el Administrador: Soporte u otra cuenta de staff no ve ni el módulo en el menú
    # (getattr: la pantalla de entrar del panel pregunta esto con un visitante sin sesión)
    def es_el_administrador(self, request):
        return getattr(request.user, 'es_administrador', False)

    def has_module_permission(self, request):
        return self.es_el_administrador(request) and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return self.es_el_administrador(request) and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # se ve en modo lectura; "revisada" se marca con el botón

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description='Conversación')
    def enlace_conversacion(self, obj):
        url = reverse('admin:usuarios_conversacion_change', args=[obj.conversacion_id])
        return format_html('<a href="{}">Ver la conversación {}</a>', url, obj.conversacion_id)

    @admin.display(description='Participantes')
    def participantes(self, obj):
        conversacion = obj.conversacion
        paciente, especialista = conversacion.paciente, conversacion.especialista
        return (f'{paciente.get_full_name() or paciente.username} y '
                f'{especialista.get_full_name() or especialista.username}')

    @admin.display(description='Estado')
    def estado_texto(self, obj):
        return 'Revisada' if obj.revisada else 'Pendiente de revisar'

    # --- Marcar como revisada: acción de la lista y botón del detalle (solo POST) ---

    def puede_marcar(self, request):
        return self.es_el_administrador(request) and self.has_view_permission(request)

    @admin.action(description='Marcar como revisadas')
    def marcar_revisadas(self, request, queryset):
        if not self.puede_marcar(request):
            raise PermissionDenied
        marcadas = sum(1 for alerta in queryset.filter(revisada=False)
                       if alerta.marcar_revisada(request.user))
        self.message_user(request, f'{marcadas} alerta(s) marcada(s) como revisada(s).',
                          messages.SUCCESS if marcadas else messages.INFO)

    def change_view(self, request, object_id, form_url='', extra_context=None):
        contexto = dict(extra_context or {})
        alerta = self.get_object(request, unquote(object_id))
        if alerta is not None and not alerta.revisada and self.puede_marcar(request):
            contexto['url_marcar'] = reverse('admin:usuarios_alertachat_marcar',
                                             args=[alerta.pk])
        return super().change_view(request, object_id, form_url, contexto)

    def get_urls(self):
        # admin_view: exige sesión de staff y revisa el token CSRF en los POST
        vista = self.admin_site.admin_view(require_POST(self.vista_marcar))
        return [
            path('<int:pk>/marcar-revisada/', vista, name='usuarios_alertachat_marcar'),
        ] + super().get_urls()

    def vista_marcar(self, request, pk):
        if not self.puede_marcar(request):
            raise PermissionDenied
        alerta = AlertaChat.objects.filter(pk=pk).first()
        if alerta is None:
            raise Http404
        if alerta.marcar_revisada(request.user):
            self.log_change(request, alerta, 'Alerta marcada como revisada.')
            self.message_user(request, 'Alerta marcada como revisada.', messages.SUCCESS)
        else:
            self.message_user(request, 'Esta alerta ya estaba revisada.', messages.INFO)
        return redirect(reverse('admin:usuarios_alertachat_change', args=[alerta.pk]))


# --- Solicitudes de verificación (RF-05) ---

Estado = SolicitudVerificacion.Estado


class MotivoForm(forms.Form):
    """Motivo obligatorio para Rechazar y para Volver a pendiente."""

    motivo = forms.CharField(
        label='Motivo', max_length=1000,
        widget=forms.Textarea(attrs={'rows': 4, 'cols': 60}),
    )


# Pantallas que piden un motivo. clave -> textos de la pantalla.
PANTALLAS_MOTIVO = {
    'rechazar': {
        'titulo': 'Rechazar solicitudes de verificación',
        'explicacion': 'El perfil de cada especialista quedará como "Rechazado" y verá '
                       'el motivo en "Mi perfil y verificación". Dile qué debe corregir.',
        'etiqueta': 'Motivo del rechazo',
        'boton': 'Rechazar',
    },
    'volver_a_pendiente': {
        'titulo': 'Volver a pendiente',
        'explicacion': 'La solicitud y el perfil del especialista vuelven a "Pendiente": '
                       'el perfil sale del buscador hasta que lo revises otra vez y se borra '
                       'el motivo de rechazo anterior. El motivo que escribas aquí NO lo ve '
                       'el especialista: queda en el historial del panel.',
        'etiqueta': 'Motivo para volver a pendiente',
        'boton': 'Volver a pendiente',
    },
}

# Cómo se ve cada estado en la lista: ícono + texto (no solo color).
# Colores oscuros sobre fondo claro: contraste mayor a 7:1 (WCAG AAA).
ESTILOS_ESTADO = {
    Estado.PENDIENTE: ('●', '#0A1D36', '#D3E2F5'),
    Estado.APROBADA: ('✓', '#14532D', '#DCFCE7'),
    Estado.RECHAZADA: ('✗', '#7F1D1D', '#FEE2E2'),
}


# Vistas de la lista, en este orden: (estado, texto del enlace)
VISTAS_ESTADO = [(Estado.PENDIENTE, 'Pendientes'), (Estado.APROBADA, 'Aprobadas'),
                 (Estado.RECHAZADA, 'Rechazadas')]


class EstadoSolicitudFilter(admin.SimpleListFilter):
    """Filtro por estado que, si no se elige nada, muestra solo las PENDIENTES.

    Usa ?estado=pendiente|aprobada|rechazada (los enlaces de arriba de la lista).
    No tiene opción "Todas": la lista siempre muestra un solo estado.
    """

    title = 'estado'
    parameter_name = 'estado'

    def lookups(self, request, model_admin):
        return VISTAS_ESTADO

    def elegido(self):
        """El estado de la dirección, o "pendiente" si no viene o no es válido."""
        valor = self.value()
        return valor if valor in Estado.values else Estado.PENDIENTE

    def queryset(self, request, queryset):
        return queryset.filter(estado=self.elegido())

    def choices(self, changelist):
        # Igual que el filtro normal, pero sin "Todos" y con Pendientes elegida por defecto
        for valor, texto in self.lookup_choices:
            yield {
                'selected': self.elegido() == valor,
                'query_string': changelist.get_query_string({self.parameter_name: valor}),
                'display': texto,
            }


def foto(solicitud, tipo, texto, ancho):
    """<img> de una foto servida por la vista protegida ver_documento.

    format_html escapa los valores (nunca usamos mark_safe con datos del usuario).
    """
    url = reverse('ver_documento', args=[solicitud.pk, tipo])
    return format_html(
        '<a href="{}" target="_blank" rel="noopener">'
        '<img src="{}" alt="{}" style="max-width:{}px;width:100%;height:auto"></a>',
        url, url, texto, ancho)


@admin.register(SolicitudVerificacion)
class SolicitudVerificacionAdmin(ArchivosPrivadosMixin, admin.ModelAdmin):
    """Revisión de solicitudes: lista por estado, Aprobar, Rechazar y Volver a pendiente.

    La solicitud NO se puede editar: el detalle es de solo lectura y el estado solo
    cambia con los botones / acciones (que exigen el permiso "change").
    """

    change_list_template = 'admin/usuarios/solicitudverificacion/change_list.html'
    change_form_template = 'admin/usuarios/solicitudverificacion/change_form.html'

    list_display = ('especialista', 'numero_cedula', 'miniatura_titulo', 'miniatura_cedula',
                    'estado_con_icono', 'fecha_envio', 'admin', 'fecha_revision')
    list_filter = (EstadoSolicitudFilter,)
    search_fields = ('especialista__username', 'especialista__first_name',
                     'especialista__last_name', 'numero_cedula')
    list_select_related = ('especialista', 'admin')
    actions = ['aprobar', 'rechazar', 'volver_a_pendiente']
    fields = ('especialista', 'numero_cedula', 'foto_titulo', 'foto_cedula',
              'estado', 'fecha_envio', 'admin', 'fecha_revision')
    readonly_fields = fields

    # --- Columnas y campos que se muestran ---

    @admin.display(description='Título')
    def miniatura_titulo(self, obj):
        return foto(obj, 'titulo', 'Foto del título', 160)

    @admin.display(description='Cédula')
    def miniatura_cedula(self, obj):
        return foto(obj, 'cedula', 'Foto de la cédula', 160)

    @admin.display(description='Foto del título')
    def foto_titulo(self, obj):
        return foto(obj, 'titulo', 'Foto del título', 480)

    @admin.display(description='Foto de la cédula')
    def foto_cedula(self, obj):
        return foto(obj, 'cedula', 'Foto de la cédula', 480)

    @admin.display(description='Estado', ordering='estado')
    def estado_con_icono(self, obj):
        icono, color, fondo = ESTILOS_ESTADO[obj.estado]
        # El ícono es decorativo (aria-hidden): el lector de pantalla lee solo el texto
        return format_html(
            '<span style="color:{};background:{};padding:2px 8px;border-radius:12px;'
            'font-weight:600;white-space:nowrap"><span aria-hidden="true">{}</span> {}</span>',
            color, fondo, icono, obj.get_estado_display())

    # --- Permisos ---

    def has_add_permission(self, request):
        return False  # las solicitudes solo las crea el especialista desde Mi perfil

    def has_delete_permission(self, request, obj=None):
        # Nadie las borra desde aquí (ni el botón Eliminar ni la acción de la lista).
        # Solo se borran, con sus fotos, al eliminar la cuenta del especialista.
        return False

    def has_change_permission(self, request, obj=None):
        # Con obj (la página de detalle): nadie puede editar, se ve en modo lectura.
        # Sin obj: es el permiso que piden las acciones y los botones de revisión.
        if obj is not None:
            return False
        return super().has_change_permission(request)

    def puede_revisar(self, request):
        return self.has_change_permission(request)

    # --- Lista: enlaces "Pendientes (n) · Aprobadas (n) · Rechazadas (n)" ---

    def changelist_view(self, request, extra_context=None):
        conteos = dict(SolicitudVerificacion.objects.values_list('estado')
                       .annotate(total=Count('pk')).values_list('estado', 'total'))
        elegido = request.GET.get('estado')
        if elegido not in Estado.values:
            elegido = Estado.PENDIENTE
        vistas = [
            {'estado': valor, 'texto': texto, 'total': conteos.get(valor, 0),
             'url': f'?estado={valor}', 'actual': valor == elegido}
            for valor, texto in VISTAS_ESTADO
        ]
        return super().changelist_view(request, {**(extra_context or {}), 'vistas_estado': vistas})

    # --- Detalle: botones Aprobar / Rechazar / Volver a pendiente ---

    def change_view(self, request, object_id, form_url='', extra_context=None):
        contexto = dict(extra_context or {})
        solicitud = self.get_object(request, unquote(object_id))
        if solicitud is not None and self.puede_revisar(request):
            contexto['solicitud'] = solicitud
            # Los botones llevan los filtros de la lista (_changelist_filters): así,
            # después de aprobar o rechazar, "Regresar" y la lista siguen filtrados.
            contexto['urls_revision'] = {
                nombre: self._con_filtros(request, reverse(
                    f'admin:usuarios_solicitudverificacion_{nombre}', args=[solicitud.pk]))
                for nombre in ('aprobar', 'rechazar', 'volver_a_pendiente')
            }
        return super().change_view(request, object_id, form_url, contexto)

    def get_urls(self):
        # admin_view: exige sesión de staff y revisa el token CSRF en los POST
        vista = self.admin_site.admin_view
        return [
            path('<int:pk>/aprobar/', vista(require_POST(self.vista_aprobar)),
                 name='usuarios_solicitudverificacion_aprobar'),
            path('<int:pk>/rechazar/', vista(self.vista_rechazar),
                 name='usuarios_solicitudverificacion_rechazar'),
            path('<int:pk>/volver-a-pendiente/', vista(self.vista_volver_a_pendiente),
                 name='usuarios_solicitudverificacion_volver_a_pendiente'),
        ] + super().get_urls()

    def _solicitud_para_revisar(self, request, pk):
        """La solicitud del botón, revisando el mismo permiso que las acciones."""
        if not self.puede_revisar(request):
            raise PermissionDenied
        solicitud = SolicitudVerificacion.objects.filter(pk=pk).first()
        if solicitud is None:
            raise Http404
        return solicitud

    def _con_filtros(self, request, url):
        """La misma dirección con los filtros de la lista que traía la página
        (?_changelist_filters=..., lo arma Django con get_preserved_filters)."""
        filtros = self.get_preserved_filters(request)
        return f'{url}?{filtros}' if filtros else url

    def _url_detalle(self, solicitud, request=None):
        url = reverse('admin:usuarios_solicitudverificacion_change', args=[solicitud.pk])
        return self._con_filtros(request, url) if request is not None else url

    def vista_aprobar(self, request, pk):
        solicitud = self._solicitud_para_revisar(request, pk)
        self.aplicar(request, [solicitud], 'aprobar')
        return redirect(self._url_detalle(solicitud, request))

    def vista_rechazar(self, request, pk):
        return self._vista_con_motivo(request, pk, 'rechazar')

    def vista_volver_a_pendiente(self, request, pk):
        return self._vista_con_motivo(request, pk, 'volver_a_pendiente')

    def _vista_con_motivo(self, request, pk, accion):
        """GET: pantalla del motivo. POST con motivo válido: aplica y vuelve al detalle."""
        solicitud = self._solicitud_para_revisar(request, pk)
        se_puede = solicitud.esta_pendiente if accion == 'rechazar' else solicitud.esta_revisada
        if not se_puede:
            self.message_user(request, 'Esta acción no aplica al estado actual de la solicitud.',
                              messages.WARNING)
            return redirect(self._url_detalle(solicitud, request))
        form = MotivoForm(request.POST if request.method == 'POST' else None)
        if request.method == 'POST' and form.is_valid():
            self.aplicar(request, [solicitud], accion, form.cleaned_data['motivo'])
            return redirect(self._url_detalle(solicitud, request))
        return self.pantalla_motivo(request, form, [solicitud], accion,
                                    cancelar=self._url_detalle(solicitud, request))

    # --- Lógica común de acciones y botones ---

    def aplicar(self, request, solicitudes, accion, motivo=''):
        """Aplica una acción a cada solicitud, la anota en el historial y avisa el resultado.

        El historial del admin (LogEntry) guarda quién lo hizo y cuándo;
        aquí le agregamos qué se hizo y el motivo.
        """
        hacer, hecho = {
            'aprobar': (lambda s: s.aprobar(request.user), 'aprobada'),
            'rechazar': (lambda s: s.rechazar(request.user, motivo), 'rechazada'),
            'volver_a_pendiente': (lambda s: s.volver_a_pendiente(request.user),
                                   'vuelta a pendiente'),
        }[accion]
        cambiadas = omitidas = 0
        for solicitud in solicitudes:
            if hacer(solicitud):
                cambiadas += 1
                nota = f'Solicitud {hecho}.' + (f' Motivo: {motivo}' if motivo else '')
                self.log_change(request, solicitud, nota)
            else:
                omitidas += 1
        if cambiadas:
            self.message_user(request, f'{cambiadas} solicitud(es) {hecho}(s).', messages.SUCCESS)
        if omitidas:
            if accion == 'volver_a_pendiente':
                razon = ('no estaban aprobadas o rechazadas, o el especialista ya tiene '
                         'otra solicitud pendiente')
            else:
                razon = 'no estaban pendientes'
            self.message_user(request, f'{omitidas} solicitud(es) {razon} y no cambiaron.',
                              messages.WARNING)

    def pantalla_motivo(self, request, form, solicitudes, accion, cancelar, en_lista=False):
        textos = PANTALLAS_MOTIVO[accion]
        form.fields['motivo'].label = textos['etiqueta']
        return TemplateResponse(request, 'admin/usuarios/solicitudverificacion/motivo.html', {
            **self.admin_site.each_context(request),
            **textos,
            'title': textos['titulo'],
            'opts': self.model._meta,
            'form': form,
            'solicitudes': solicitudes,
            'accion': accion,
            'en_lista': en_lista,  # True: viene de la lista y hay que reenviar las casillas
            'action_checkbox_name': ACTION_CHECKBOX_NAME,
            'cancelar': cancelar,
        })

    def _accion_con_motivo(self, request, queryset, accion):
        """Acciones de la lista que piden motivo: primero la pantalla, luego se aplica."""
        form = MotivoForm(request.POST if 'confirmar' in request.POST else None)
        if form.is_bound and form.is_valid():
            self.aplicar(request, queryset, accion, form.cleaned_data['motivo'])
            return None  # None = vuelve a la lista
        return self.pantalla_motivo(request, form, queryset, accion,
                                    cancelar=request.get_full_path(), en_lista=True)

    # --- Acciones de la lista ---

    @admin.action(description='Aprobar (perfil verificado)', permissions=['change'])
    def aprobar(self, request, queryset):
        self.aplicar(request, queryset, 'aprobar')

    @admin.action(description='Rechazar (pide el motivo)', permissions=['change'])
    def rechazar(self, request, queryset):
        return self._accion_con_motivo(request, queryset, 'rechazar')

    @admin.action(description='Volver a pendiente (pide el motivo)', permissions=['change'])
    def volver_a_pendiente(self, request, queryset):
        return self._accion_con_motivo(request, queryset, 'volver_a_pendiente')


# --- Intentos y registros de acceso (django-axes) ---
# django-axes registra sus pantallas con date_hierarchy (la barra de años/meses/días
# arriba de la lista). Esa barra le pide a MariaDB convertir fechas de zona horaria
# (CONVERT_TZ) y, en Windows sin las tablas de zonas horarias instaladas, MariaDB
# devuelve NULL y Django falla con "Database returned an invalid datetime value".
# En vez de depender de cargar esas tablas, las registramos otra vez SIN
# date_hierarchy. Se quedan los filtros (incluido el de fecha, que no usa CONVERT_TZ)
# y la búsqueda. Todo es solo lectura.
# Para desbloquear una cuenta: Intentos de acceso -> marcar la fila -> acción
# "Eliminar" (es lo único que se puede borrar; los registros no).
from axes import admin as axes_admin  # noqa: E402
from axes import models as axes_modelos  # noqa: E402


def registrar_sin_date_hierarchy(nombre_modelo, nombre_admin, puede_borrar=False):
    """Vuelve a registrar un admin de axes sin date_hierarchy y en solo lectura.

    Si esa versión de axes no tiene el modelo (o no registró su admin), no hace nada.
    """
    modelo = getattr(axes_modelos, nombre_modelo, None)
    admin_original = getattr(axes_admin, nombre_admin, None)
    if modelo is None or admin_original is None or not admin.site.is_registered(modelo):
        return None

    class SoloLecturaAdmin(admin_original):
        date_hierarchy = None

        def has_add_permission(self, request):
            return False

        def has_change_permission(self, request, obj=None):
            return False  # el detalle se ve en modo lectura

        def has_delete_permission(self, request, obj=None):
            return puede_borrar and super().has_delete_permission(request, obj)

    SoloLecturaAdmin.__name__ = nombre_admin
    admin.site.unregister(modelo)
    admin.site.register(modelo, SoloLecturaAdmin)
    return SoloLecturaAdmin


# Intentos de acceso: sí se pueden borrar (así se desbloquea una cuenta)
AccessAttemptAdmin = registrar_sin_date_hierarchy(
    'AccessAttempt', 'AccessAttemptAdmin', puede_borrar=True)
AccessLogAdmin = registrar_sin_date_hierarchy('AccessLog', 'AccessLogAdmin')
AccessFailureLogAdmin = registrar_sin_date_hierarchy('AccessFailureLog', 'AccessFailureLogAdmin')


# --- Incidencias de Ayuda: el administrador atiende las que Soporte escaló ---

class EstadoIncidenciaFilter(admin.SimpleListFilter):
    """Filtro por estado que, si no se elige nada, muestra solo las ESCALADAS
    (las que Soporte mandó al administrador). "Todas" muestra todas."""

    title = 'estado'
    parameter_name = 'estado'
    TODAS = 'todas'

    def lookups(self, request, model_admin):
        return [(Incidencia.Estado.ESCALADA, 'Escaladas'),
                (Incidencia.Estado.ABIERTA, 'Abiertas'),
                (Incidencia.Estado.EN_ATENCION, 'En atención'),
                (Incidencia.Estado.RESUELTA, 'Resueltas'),
                (self.TODAS, 'Todas')]

    def elegido(self):
        valor = self.value()
        if valor == self.TODAS or valor in Incidencia.Estado.values:
            return valor
        return Incidencia.Estado.ESCALADA

    def queryset(self, request, queryset):
        elegido = self.elegido()
        return queryset if elegido == self.TODAS else queryset.filter(estado=elegido)

    def choices(self, changelist):
        for valor, texto in self.lookup_choices:
            yield {
                'selected': self.elegido() == valor,
                'query_string': changelist.get_query_string({self.parameter_name: valor}),
                'display': texto,
            }


class IncidenciaAdminForm(forms.ModelForm):
    """El administrador solo cambia el estado y puede agregar una nota.

    La nota se AGREGA al historial (no se puede borrar lo que escribió Soporte).
    """

    agregar_nota = forms.CharField(
        label='Agregar nota', required=False, max_length=500,
        widget=forms.Textarea(attrs={'rows': 3}),
        help_text='Se agrega al historial con tu usuario y la fecha.')

    class Meta:
        model = Incidencia
        fields = ['estado']


@admin.register(Incidencia)
class IncidenciaAdmin(AuditaBorradoMixin, admin.ModelAdmin):
    """Incidencias de Ayuda. Por defecto muestra las escaladas.

    No se crean desde aquí (llegan del formulario público de Ayuda). Al cambiar el
    estado se anota quién la atiende y, si queda resuelta, la fecha de cierre.
    """

    form = IncidenciaAdminForm
    list_display = ('folio', 'tipo', 'estado', 'usuario_reportado', 'motivo_reporte',
                    'correo_contacto', 'fecha_creacion', 'atendida_por')
    list_filter = (EstadoIncidenciaFilter, 'tipo', 'motivo_reporte')
    search_fields = ('folio', 'correo_contacto', 'usuario_reportado__username')
    list_select_related = ('atendida_por', 'usuario_reportado')
    fields = ('folio', 'tipo', 'estado', 'agregar_nota', 'descripcion', 'imagenes',
              'correo_contacto', 'reportante', 'usuario_reportado', 'motivo_reporte',
              'origen_reporte', 'conversacion_reportada', 'atendida_por',
              'historial', 'fecha_creacion', 'fecha_cierre')
    readonly_fields = ('folio', 'tipo', 'descripcion', 'imagenes', 'correo_contacto',
                       'reportante', 'usuario_reportado', 'motivo_reporte', 'origen_reporte',
                       'conversacion_reportada', 'atendida_por', 'historial',
                       'fecha_creacion', 'fecha_cierre')

    def has_add_permission(self, request):
        return False

    # --- Acciones sobre la persona reportada (usuarios/moderacion.py) ---

    def puede_moderar(self, request):
        """Solo el Administrador (no Soporte ni otra cuenta de staff) y con permiso de cambiar."""
        return request.user.es_administrador and self.has_change_permission(request)

    def change_view(self, request, object_id, form_url='', extra_context=None):
        contexto = dict(extra_context or {})
        incidencia = self.get_object(request, unquote(object_id))
        if (incidencia is not None and self.puede_moderar(request)
                and incidencia.tipo == Incidencia.Tipo.REPORTE_USUARIO):
            contexto['moderacion'] = self.panel_moderacion(incidencia)
        return super().change_view(request, object_id, form_url, contexto)

    def panel_moderacion(self, incidencia):
        """Datos de la persona reportada y sus acciones para la plantilla (se escapan solos)."""
        afectado = incidencia.usuario_reportado
        panel = {'afectado': afectado, 'historial': incidencia.acciones.select_related(
            'realizada_por', 'revertida_por')}
        if afectado is None:
            return panel
        perfil = moderacion.perfil_de(afectado)
        panel.update(
            perfil=perfil,
            foto_url=(reverse('foto_perfil', args=[perfil.pk]) if perfil and perfil.foto else ''),
            intocable=moderacion.es_intocable(afectado),
            escalada=incidencia.estado == Incidencia.Estado.ESCALADA,
            acciones=[{**opcion, 'url': reverse('admin:usuarios_incidencia_accion',
                                                args=[incidencia.pk, opcion['clave']])}
                      for opcion in moderacion.opciones(incidencia)])
        return panel

    def get_urls(self):
        # admin_view: exige sesión de staff y revisa el token CSRF en los POST
        vista = self.admin_site.admin_view(require_http_methods(['GET', 'POST'])(
            self.vista_accion))
        return [
            path('<int:pk>/accion/<slug:clave>/', vista, name='usuarios_incidencia_accion'),
        ] + super().get_urls()

    def vista_accion(self, request, pk, clave):
        """GET: pantalla de confirmación con el motivo. POST con CSRF y motivo: aplica.

        Solo el Administrador (otro: 403). Una acción que no está en la lista, o un
        reporte que no existe: 404. A quién y qué acción lo decide el servidor, nunca el
        formulario (que solo trae el motivo).
        """
        accion = moderacion.ACCIONES.get(clave)
        if accion is None:
            raise Http404
        if not self.puede_moderar(request):
            raise PermissionDenied
        incidencia = (Incidencia.objects.select_related('usuario_reportado')
                      .filter(pk=pk).first())
        if incidencia is None:
            raise Http404
        url_reporte = reverse('admin:usuarios_incidencia_change', args=[incidencia.pk])
        try:
            moderacion.revisar(incidencia, accion)
        except moderacion.NoSePuede as aviso:
            self.message_user(request, str(aviso), messages.WARNING)
            return redirect(url_reporte)

        form = moderacion.MotivoModeracionForm(request.POST if request.method == 'POST' else None)
        if request.method == 'POST' and form.is_valid():
            motivo = form.cleaned_data['motivo']
            try:
                registro = moderacion.aplicar(incidencia.pk, accion, request.user, motivo)
            except moderacion.NoSePuede as aviso:  # otro administrador se adelantó
                self.message_user(request, str(aviso), messages.WARNING)
                return redirect(url_reporte)
            self.log_change(request, incidencia,
                            f'{registro.get_accion_display()}. Motivo: {motivo}')
            self.message_user(
                request, f'{registro.get_accion_display()}: listo. El reporte '
                         f'{incidencia.folio} quedó resuelto.', messages.SUCCESS)
            if registro.citas_canceladas:
                self.message_user(
                    request, f'Se cancelaron {registro.citas_canceladas} citas futuras y se '
                             'avisó a la otra persona de cada una.', messages.INFO)
            if accion != AccionModeracion.Accion.NADA:
                if moderacion.avisar_por_correo(registro):
                    self.message_user(request, 'Se envió un correo con el motivo a la '
                                               'persona afectada.', messages.INFO)
                else:
                    self.message_user(request, 'No se pudo enviar el correo a la persona '
                                               'afectada (no tiene correo o falló el envío).',
                                      messages.WARNING)
            return redirect(url_reporte)

        return TemplateResponse(request, 'admin/usuarios/incidencia/accion.html', {
            **self.admin_site.each_context(request),
            'title': moderacion.TEXTOS[accion]['boton'],
            'opts': self.model._meta,
            'incidencia': incidencia,
            'afectado': incidencia.usuario_reportado,
            'accion': accion,
            'textos': moderacion.TEXTOS[accion],
            'envia_correo': accion != AccionModeracion.Accion.NADA,
            'form': form,
            'cancelar': url_reporte,
        }, status=400 if form.is_bound else 200)

    def get_deleted_objects(self, objs, request):
        """Al borrar una incidencia se borran también sus avisos de "Novedades".
        Las notificaciones no se borran solas desde el panel, así que quitamos ese aviso
        de "no tienes permiso" (igual que en UsuarioAdmin)."""
        eliminados, conteo, permisos_faltantes, protegidos = super().get_deleted_objects(
            objs, request)
        permisos_faltantes.discard(Notificacion._meta.verbose_name)
        return eliminados, conteo, permisos_faltantes, protegidos

    @admin.display(description='Conversación reportada')
    def conversacion_reportada(self, obj):
        """Reporte desde un chat (RF-18): enlace a la conversación en modo lectura.

        Solo aquí, en el panel interno: Soporte nunca ve el chat. Abrirla es la
        consulta silenciosa del Administrador (no marca nada como leído).
        """
        if obj.conversacion_id is None:
            if obj.origen_reporte == Incidencia.OrigenReporte.CHAT:
                return 'La conversación ya no existe (se eliminó una de las cuentas).'
            return 'No viene de un chat.'
        url = reverse('admin:usuarios_conversacion_change', args=[obj.conversacion_id])
        return format_html('<a href="{}">Ver la conversación {}</a>', url, obj.conversacion_id)

    @admin.display(description='Imágenes')
    def imagenes(self, obj):
        """Miniaturas servidas por la vista protegida imagen_incidencia."""
        enlaces = [
            format_html('<a href="{}" target="_blank" rel="noopener">'
                        '<img src="{}" alt="Imagen {} de la incidencia" '
                        'style="max-width:160px;height:auto;margin-right:8px"></a>',
                        url, url, numero)
            for numero, url in enumerate(
                (reverse('imagen_incidencia', args=[imagen.pk]) for imagen in obj.imagenes.all()),
                start=1)
        ]
        if not enlaces:
            return 'Sin imágenes'
        return format_html_join('', '{}', ((enlace,) for enlace in enlaces))

    @admin.display(description='Notas de Soporte')
    def historial(self, obj):
        # linebreaksbr escapa el texto antes de poner los saltos de línea
        return linebreaksbr(obj.nota) if obj.nota else 'Sin notas'

    def save_model(self, request, obj, form, change):
        nota = form.cleaned_data.get('agregar_nota', '')
        if change and ('estado' in form.changed_data or nota):
            obj.cambiar_estado(form.cleaned_data['estado'], request.user, nota,
                               solo_si_soporte=False)


@admin.register(AccionModeracion)
class AccionModeracionAdmin(admin.ModelAdmin):
    """Lo que el administrador decidió sobre un reporte: solo consulta, con el botón
    "Revertir" para ocultar perfil y suspender cuenta. Nadie crea, edita ni borra aquí."""

    list_display = ('fecha', 'accion', 'afectado', 'realizada_por', 'situacion')
    list_filter = ('accion',)
    search_fields = ('afectado__username', 'incidencia__folio')
    list_select_related = ('afectado', 'realizada_por', 'incidencia')
    fields = ('accion', 'afectado', 'incidencia', 'motivo', 'realizada_por', 'fecha',
              'citas_canceladas', 'situacion', 'revertida_por', 'revertida_en')
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # se ve en modo lectura

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description='Situación')
    def situacion(self, obj):
        if obj.accion not in AccionModeracion.REVERSIBLES:
            return 'Definitiva'
        return 'Revertida' if obj.revertida_en else 'Vigente (se puede revertir)'

    def puede_revertir(self, request):
        return request.user.es_administrador and self.has_view_permission(request)

    def change_view(self, request, object_id, form_url='', extra_context=None):
        contexto = dict(extra_context or {})
        registro = self.get_object(request, unquote(object_id))
        if registro is not None and registro.se_puede_revertir and self.puede_revertir(request):
            contexto['url_revertir'] = reverse('admin:usuarios_accionmoderacion_revertir',
                                               args=[registro.pk])
        return super().change_view(request, object_id, form_url, contexto)

    def get_urls(self):
        vista = self.admin_site.admin_view(require_http_methods(['GET', 'POST'])(
            self.vista_revertir))
        return [
            path('<int:pk>/revertir/', vista, name='usuarios_accionmoderacion_revertir'),
        ] + super().get_urls()

    def vista_revertir(self, request, pk):
        """GET: pantalla de confirmación. POST con CSRF: revierte. Solo el Administrador."""
        if not self.puede_revertir(request):
            raise PermissionDenied
        registro = AccionModeracion.objects.select_related('afectado').filter(pk=pk).first()
        if registro is None:
            raise Http404
        url_registro = reverse('admin:usuarios_accionmoderacion_change', args=[registro.pk])
        if not registro.se_puede_revertir:
            self.message_user(request, 'Esta acción ya se revirtió o no se puede revertir.',
                              messages.WARNING)
            return redirect(url_registro)
        if request.method == 'POST':
            try:
                moderacion.revertir(registro.pk, request.user)
            except moderacion.NoSePuede as aviso:
                self.message_user(request, str(aviso), messages.WARNING)
                return redirect(url_registro)
            self.log_change(request, registro, 'Acción revertida.')
            self.message_user(request, f'{registro.get_accion_display()}: revertida.',
                              messages.SUCCESS)
            return redirect(url_registro)
        return TemplateResponse(request, 'admin/usuarios/accionmoderacion/revertir.html', {
            **self.admin_site.each_context(request),
            'title': f'Revertir: {registro.get_accion_display().lower()}',
            'opts': self.model._meta,
            'registro': registro,
            'cancelar': url_registro,
        })


# --- Registro de auditoría (RNF-11): solo lo ve el Administrador, solo lectura ---

@admin.register(RegistroAuditoria)
class RegistroAuditoriaAdmin(admin.ModelAdmin):
    """Bitácora de lo que hace el administrador. Nadie la crea, edita ni borra desde aquí."""

    list_display = ('fecha_hora', 'accion', 'tipo_objeto', 'objeto_id', 'usuario_admin')
    list_filter = ('accion', 'tipo_objeto')
    search_fields = ('admin_usuario', 'objeto_id')
    fields = ('fecha_hora', 'usuario_admin', 'accion', 'tipo_objeto', 'objeto_id')
    readonly_fields = fields

    # getattr: la pantalla de entrar del panel pregunta esto con un visitante sin sesión
    def es_el_administrador(self, request):
        return getattr(request.user, 'es_administrador', False)

    def has_module_permission(self, request):
        return self.es_el_administrador(request) and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return self.es_el_administrador(request) and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # se ve en modo lectura

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description='Administrador', ordering='admin_usuario')
    def usuario_admin(self, obj):
        # Si la cuenta se borró, queda el nombre de usuario que se guardó al anotar
        return obj.admin_usuario or '(cuenta eliminada)'
