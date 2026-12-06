import calendar as pycalendar
from datetime import date, timedelta
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import (
    LoginView, PasswordChangeView, PasswordResetDoneView, PasswordResetView, redirect_to_login,
)
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import F, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template import loader
from django.urls import reverse, reverse_lazy
from django.utils.formats import date_format
from django.utils.html import escape
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import CreateView, FormView, TemplateView

from . import agenda, doble_factor, espera_login, limites, notificaciones
from .agenda import (
    es_horario_libre, fecha_hora_mexico, horarios_libres, leer_fecha, leer_hora,
)
from .citas import (
    CitaNoReprogramable, HorarioNoDisponible, LimiteDeCitas, MismoHorario, PacienteOcupado,
    agendar, codigo_fuera_de_vigencia, paciente_tiene_cita, reprogramar, revisar_limites,
    revisar_reprogramar, texto_de_cita,
)
from .especialidades import ESPECIALIDADES
from .ip import obtener_ip
from .limites import supero_el_limite
from .almacen import almacen_documentos
from .forms import (
    CambiarContrasenaForm,
    CodigoCitaForm,
    ComentarioResenaForm,
    DocumentosVerificacionForm,
    FotoPerfilForm,
    EliminarCuentaForm,
    EntrarForm,
    HorarioAtencionForm,
    MiCuentaForm,
    PerfilEspecialistaForm,
    RecuperarContrasenaForm,
    RegistroEspecialistaForm,
    RegistroPacienteForm,
    ResenaForm,
)
from .middleware import segundos_restantes
from .promociones import CodigoNoValido, DemasiadosIntentos, revisar_codigo
from .models import (
    Cita, ComentarioResena, HorarioAtencion, PerfilEspecialista, Resena, SolicitudVerificacion,
    Usuario, formatear_ubicacion, formato_hora, normalizar_texto,
)
from .resenas import (
    RESENAS_POR_PAGINA, CitaNoCalificable, ComentarioRepetido, LimiteDeResenas, calificar,
    comentar,
    con_calificacion, puede_comentar, resenas_publicas, resumen,
)


AVISO_DEMASIADOS_REGISTROS = 'Se crearon demasiadas cuentas desde esta conexión. Intenta de nuevo en una hora.'
AVISO_DEMASIADOS_INTENTOS = 'Hiciste demasiados intentos. Espera unos minutos e inténtalo de nuevo.'


def aviso_espera(segundos):
    """"Espera 8 segundos..." (usuarios/espera_login.py)."""
    unidad = 'segundo' if segundos == 1 else 'segundos'
    return (f'Hubo varios intentos fallidos con este usuario. Espera {segundos} {unidad} '
            'e inténtalo de nuevo.')


def formulario_con_limite(vista, aviso, **datos_formulario):
    """Formulario vacío con el aviso del límite y status 429 (no se revisa nada)."""
    formulario = vista.get_form_class()(**datos_formulario)
    # Sin datos no hay cleaned_data; así no se revisa ni se cifra la contraseña.
    formulario.cleaned_data = {}
    formulario.add_error(None, aviso)
    respuesta = vista.render_to_response(vista.get_context_data(form=formulario))
    respuesta.status_code = 429
    return respuesta


class RegistroPacienteView(CreateView):
    """Crear cuenta de paciente. Máximo REGISTRO_MAX_POR_HORA envíos por IP."""

    form_class = RegistroPacienteForm
    template_name = 'usuarios/registro_paciente.html'
    destino = 'inicio'

    def post(self, request, *args, **kwargs):
        if supero_el_limite(request, 'registro', settings.REGISTRO_MAX_POR_HORA, 3600):
            self.object = None
            return formulario_con_limite(self, AVISO_DEMASIADOS_REGISTROS)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        usuario = form.save()
        # Con varios backends (axes + Django) hay que decir cuál se usó
        login(self.request, usuario, backend='django.contrib.auth.backends.ModelBackend')
        return redirect(self.destino)


class RegistroEspecialistaView(RegistroPacienteView):
    form_class = RegistroEspecialistaForm
    template_name = 'usuarios/registro_especialista.html'
    destino = 'mi_perfil'  # ahí ve "Tu perfil está en revisión"


def es_especialista(usuario):
    """True si tiene sesión y su rol es especialista."""
    return usuario.is_authenticated and usuario.rol == Usuario.Rol.DOCTOR


class EspecialistaRequeridoMixin(LoginRequiredMixin):
    """Pantallas solo del especialista. Sin sesión: a Entrar; otro rol: 403."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not es_especialista(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


def inicio_segun_rol(usuario):
    """Pantalla de inicio de cada rol (la misma a la que llega al entrar)."""
    if not usuario.is_authenticated:
        return reverse('entrar')
    if es_especialista(usuario):
        return reverse('mi_perfil')
    if usuario.rol == Usuario.Rol.SOPORTE:
        return reverse('panel_soporte')
    if usuario.rol == Usuario.Rol.MARKETING:
        return reverse('panel_marketing')
    if usuario.es_administrador:
        return reverse('admin:index')
    return reverse('inicio')


def ruta_local_segura(request, direccion):
    """'/ruta/?consulta' si `direccion` es de este sitio; si no, ''.

    Acepta también el Referer completo, pero siempre devuelve solo la ruta: el botón nunca
    puede llevar a otro sitio ('//otro.com', 'javascript:', barras invertidas).
    """
    direccion = (direccion or '').strip()
    if not direccion or not url_has_allowed_host_and_scheme(
            direccion, allowed_hosts={request.get_host()},
            require_https=request.is_secure()):
        return ''
    partes = urlsplit(direccion)
    if not partes.path.startswith('/') or partes.path.startswith('//'):
        return ''
    return partes.path + (f'?{partes.query}' if partes.query else '')


class LegalView(TemplateView):
    """Términos y Privacidad. "Regresar" vuelve a la página de origen.

    El origen sale de ?desde= o del Referer, validados con ruta_local_segura(). Si no hay
    origen válido, va al inicio según el rol.
    """

    template_name = 'paginas/legal.html'
    pestana = ''
    titulo = ''
    clausulas = ()
    ultima_actualizacion = ''

    def origen(self):
        paginas_legales = {reverse('terminos'), reverse('privacidad')}
        for candidato in (self.request.GET.get('desde'), self.request.META.get('HTTP_REFERER')):
            ruta = ruta_local_segura(self.request, candidato)
            if ruta and urlsplit(ruta).path not in paginas_legales:
                return ruta
        return ''

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        desde = self.origen()
        contexto.update(
            pestana=self.pestana,
            titulo=self.titulo,
            clausulas=self.clausulas,
            ultima_actualizacion=self.ultima_actualizacion,
            consulta_desde='?' + urlencode({'desde': desde}) if desde else '',
            regresar_url=desde or inicio_segun_rol(self.request.user),
        )
        return contexto


class EntrarView(LoginView):
    template_name = 'usuarios/entrar.html'
    authentication_form = EntrarForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        """Máximo ENTRAR_MAX_POR_IP envíos por IP con cualquier usuario, antes de revisar la
        contraseña. axes bloquea aparte cada pareja usuario + IP.
        """
        if supero_el_limite(request, 'entrar', settings.ENTRAR_MAX_POR_IP,
                            settings.ENTRAR_VENTANA_SEGUNDOS):
            return formulario_con_limite(self, AVISO_DEMASIADOS_INTENTOS, request=request)
        # Espera creciente por usuario contra ataques desde muchas IP (espera_login.py). Se
        # aplica exista o no la cuenta, para que el aviso no lo revele.
        usuario = request.POST.get('username', '')
        segundos = espera_login.segundos_de_espera(request, usuario)
        if segundos:
            from .registro_seguridad import cuenta_intentada, registrar
            registrar('entrar_espera_usuario', request=request, segundos=segundos,
                      **cuenta_intentada(usuario[:150]))
            return formulario_con_limite(self, aviso_espera(segundos), request=request)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        """Este navegador queda como dispositivo conocido."""
        respuesta = super().form_valid(form)
        return espera_login.recordar_dispositivo(
            self.request, respuesta, form.get_user().get_username())

    def get_default_redirect_url(self):
        """A dónde va al entrar cuando no hay ?next= válido."""
        return inicio_segun_rol(self.request.user)

    def get_redirect_url(self):
        """El ?next= ya revisado por Django, o ''. Al administrador solo se le acepta dentro del panel."""
        siguiente = super().get_redirect_url()
        usuario = self.request.user
        if siguiente and usuario.is_authenticated and usuario.es_administrador:
            panel = reverse('admin:index')
            ruta = urlsplit(siguiente).path
            if not ruta.startswith(panel) or '..' in ruta:
                return ''
        return siguiente


# Lista cerrada: otro valor, o ninguno, regresa a Entrar. Nunca es una URL del usuario.
ORIGENES_RECUPERAR = ('entrar', 'ayuda')


class RecuperarContrasenaView(PasswordResetView):
    """Recuperar contraseña con dos límites.

    - Por IP: RECUPERAR_MAX_POR_HORA envíos, exista o no el correo. Al pasarse: 429.
    - Por correo: RECUPERAR_POR_CORREO_POR_HORA a la misma dirección. Al pasarse no se
    avisa, para no revelar si la cuenta existe ni llenar de correos a otra persona.
    El enlace se arma con SITIO_URL, nunca con el encabezado Host.
    """

    template_name = 'usuarios/recuperar.html'
    form_class = RecuperarContrasenaForm
    email_template_name = 'usuarios/recuperar_correo.txt'
    html_email_template_name = 'usuarios/recuperar_correo.html'
    subject_template_name = 'usuarios/recuperar_asunto.txt'
    success_url = reverse_lazy('recuperar_enviado')

    def form_valid(self, form):
        from .correo import protocolo_y_dominio
        from .registro_seguridad import huella, registrar

        correo = form.cleaned_data['email'].strip().lower()
        if limites.supero_el_limite_clave(f'recuperar_correo:{huella(correo)}',
                                          limites.RECUPERAR_POR_CORREO_POR_HORA, limites.HORA):
            # Solo la huella de la dirección, para ver si atacan siempre la misma
            registrar('recuperar_limite_correo', request=self.request, huella=huella(correo))
            return redirect(self.get_success_url())
        protocolo, dominio = protocolo_y_dominio()
        form.save(
            domain_override=dominio,
            use_https=protocolo == 'https',
            token_generator=self.token_generator,
            from_email=self.from_email,
            email_template_name=self.email_template_name,
            subject_template_name=self.subject_template_name,
            html_email_template_name=self.html_email_template_name,
            request=self.request,
            extra_email_context={'NOMBRE_APP': settings.NOMBRE_APP,
                                 'minutos_vigencia': settings.PASSWORD_RESET_TIMEOUT // 60},
        )
        return redirect(self.get_success_url())

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto['desde'] = origen_recuperar(self.request)
        return contexto

    def get_success_url(self):
        """"Revisa tu correo" con el mismo ?desde= (solo si es uno de la lista)."""
        url = super().get_success_url()
        desde = self.request.GET.get('desde')
        return f'{url}?{urlencode({"desde": desde})}' if desde in ORIGENES_RECUPERAR else url

    def post(self, request, *args, **kwargs):
        clave = f'recuperar:{obtener_ip(request)}'
        cache.add(clave, 0, timeout=3600)
        if cache.incr(clave) > settings.RECUPERAR_MAX_POR_HORA:
            formulario = self.get_form()
            formulario.add_error(
                None, 'Hiciste demasiadas solicitudes. Intenta de nuevo en una hora.')
            respuesta = self.render_to_response(self.get_context_data(form=formulario))
            respuesta.status_code = 429
            return respuesta
        return super().post(request, *args, **kwargs)


def origen_recuperar(request):
    """'ayuda' o 'entrar' según ?desde=. Cualquier otro valor: 'entrar'."""
    desde = request.GET.get('desde')
    return desde if desde in ORIGENES_RECUPERAR else 'entrar'


class RecuperarEnviadoView(PasswordResetDoneView):
    """"Revisa tu correo". Regresar conserva el origen de la lista cerrada."""

    template_name = 'usuarios/recuperar_enviado.html'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        url = reverse('recuperar_contrasena')
        contexto['url_regresar'] = f'{url}?{urlencode({"desde": origen_recuperar(self.request)})}'
        return contexto


def error_csrf(request, reason=''):
    """Página para cuando falla CSRF. No muestra "reason": son detalles internos."""
    return render(request, '403_csrf.html', status=403)


def sesion_expirada(request):
    """Sesión expirada por inactividad (RNF-12). next solo si es una ruta de este sitio."""
    siguiente = request.GET.get('next', '')
    es_ruta_local = siguiente.startswith('/') and url_has_allowed_host_and_scheme(
        siguiente, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    url_entrar = reverse('entrar')
    if es_ruta_local:
        url_entrar += '?' + urlencode({'next': siguiente})
    return render(request, 'sesion_expirada.html', {
        'url_entrar': url_entrar,
        'minutos': settings.SESION_INACTIVIDAD_MINUTOS,
    })


def respuesta_estado(request, status=200):
    """JSON con solo dos datos: si la sesión sigue activa y cuántos segundos le quedan."""
    activa = request.user.is_authenticated
    return JsonResponse({
        'activa': activa,
        'segundos_restantes': segundos_restantes(request) if activa else 0,
    }, status=status)


@never_cache
@require_GET
def sesion_estado(request):
    """Lo consulta js/sesion.js. No renueva la hora (ver usuarios/middleware.py)."""
    return respuesta_estado(request)


@never_cache
@require_POST
def sesion_renovar(request):
    """"Seguir conectado". La renovación la hace el middleware al ser una petición válida."""
    if not request.user.is_authenticated:
        return respuesta_estado(request, status=401)
    return JsonResponse({
        'activa': True,
        'segundos_restantes': settings.SESION_INACTIVIDAD_MINUTOS * 60,
    })


# Sin plantillas ni estáticos, por si dibujar la página de error también falla.
# Solo textos fijos.
PAGINA_ERROR_MINIMA = (
    '<!DOCTYPE html><html lang="es-MX"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<title>Error · {app}</title></head>'
    '<body style="font-family:sans-serif;background:#345175;color:#FFFFFF;'
    'text-align:center;padding:48px 16px">'
    '<p>{app}</p><h1>Algo falló de nuestro lado</h1>'
    '<p>Intenta de nuevo en unos minutos.</p>'
    '<p><a href="/" style="color:#F4E8D2">Ir al inicio</a></p></body></html>')


def pagina_de_error(plantilla, status):
    """Página de error (400, 413, 500) sin sesión ni usuario.

    Pueden salir porque algo falló antes (base, dominio, petición enorme): solo reciben
    nombre y logo de settings. Si aun así falla, sale PAGINA_ERROR_MINIMA.
    """
    try:
        contenido = loader.get_template(plantilla).render(
            {'NOMBRE_APP': settings.NOMBRE_APP, 'LOGO_APP': settings.LOGO_APP})
    except Exception:
        contenido = PAGINA_ERROR_MINIMA.format(app=escape(settings.NOMBRE_APP))
    return HttpResponse(contenido, status=status)


def error_400(request, exception=None):
    """Petición inválida. No se muestra el motivo (son detalles internos)."""
    return pagina_de_error('400.html', 400)


def error_500(request):
    """Página de error 500 (ver pagina_de_error)."""
    return pagina_de_error('500.html', 500)


# Mi cuenta (RF-03): solo request.user, sin id en la dirección.

class MiCuentaView(LoginRequiredMixin, TemplateView):
    """Datos personales y seguridad (todos los roles)."""

    template_name = 'usuarios/mi_cuenta.html'

    def _formulario(self, datos=None):
        # Copia fresca: si hay errores, no se ensucia el usuario de la barra
        usuario = Usuario.objects.get(pk=self.request.user.pk)
        return MiCuentaForm(datos, instance=usuario)

    def get(self, request, *args, **kwargs):
        return self.render_to_response(self.get_context_data(form=self._formulario()))

    def post(self, request, *args, **kwargs):
        form = self._formulario(request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form))

        cambio_nombre = bool({'first_name', 'last_name'} & set(form.changed_data))
        with transaction.atomic():
            usuario = form.save()
            if cambio_nombre:
                # El nombre debe coincidir con la cédula: si cambia, el admin revisa de nuevo.
                cambiados = PerfilEspecialista.objects.filter(
                    usuario=usuario,
                    estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO,
                ).update(estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
                if cambiados:
                    messages.warning(
                        request,
                        'Cambiaste tu nombre: tu cuenta vuelve a revisión porque '
                        'debe coincidir con tu cédula.')
        messages.success(request, 'Tus cambios se guardaron.')
        return redirect('mi_cuenta')


# Mi perfil y verificación (inicio del especialista)

class MiPerfilView(EspecialistaRequeridoMixin, TemplateView):
    """Estado de verificación y datos profesionales; solo el perfil de request.user.

    Estado y motivo del rechazo no están en el formulario: solo los cambia el administrador.
    """

    template_name = 'usuarios/mi_perfil.html'

    def get_perfil(self):
        # Un especialista creado a mano en el admin podría no tener perfil
        return get_object_or_404(PerfilEspecialista, usuario=self.request.user)

    def mostrar(self, perfil, form, documentos_form=None, foto_form=None, status=200):
        # Solo si de verdad se ve en público; si no, daría 404.
        es_publico = perfiles_publicos().filter(pk=perfil.pk).exists()
        en_revision = solicitud_pendiente(self.request.user)
        puede_enviar = puede_enviar_documentos(perfil, en_revision)
        if puede_enviar and documentos_form is None:
            documentos_form = DocumentosVerificacionForm()
        respuesta = self.render_to_response(self.get_context_data(
            perfil=perfil, perfil_form=form,
            url_perfil_publico=reverse('perfil_especialista', args=[perfil.pk]) if es_publico else None,
            solicitud_en_revision=en_revision,
            documentos_form=documentos_form if puede_enviar else None,
            foto_form=foto_form or FotoPerfilForm(),
            url_vista_previa=reverse('vista_previa_perfil'),
            # Solo lectura, las mismas que ven los pacientes
            **datos_resenas(self.request, perfil, se_puede_comentar=False),
        ))
        respuesta.status_code = status
        return respuesta

    def get(self, request, *args, **kwargs):
        perfil = self.get_perfil()
        return self.mostrar(perfil, PerfilEspecialistaForm(instance=perfil))

    def post(self, request, *args, **kwargs):
        perfil = self.get_perfil()
        estado_antes = perfil.estado_verificacion
        form = PerfilEspecialistaForm(request.POST, instance=perfil)
        if not form.is_valid():
            return self.mostrar(perfil, form)

        perfil = form.save(commit=False)
        # Si estaba rechazado y corrige sus datos, vuelve a revisión
        if estado_antes == PerfilEspecialista.Verificacion.RECHAZADO and form.has_changed():
            perfil.estado_verificacion = PerfilEspecialista.Verificacion.PENDIENTE
            messages.info(request, 'Enviamos tus correcciones: tu perfil vuelve a revisión.')
        perfil.save()
        messages.success(request, 'Tus cambios se guardaron.')
        return redirect('mi_perfil')


# Documentos de verificación (RF-04)

def solicitud_pendiente(usuario):
    """La solicitud en revisión del usuario, o None."""
    return SolicitudVerificacion.objects.filter(
        especialista=usuario, estado=SolicitudVerificacion.Estado.PENDIENTE,
    ).first()


def puede_enviar_documentos(perfil, en_revision):
    """Solo si su perfil está pendiente o rechazado y no tiene otra solicitud en revisión."""
    return (perfil.estado_verificacion != PerfilEspecialista.Verificacion.VERIFICADO
            and en_revision is None)


class EnviarDocumentosView(MiPerfilView):
    """Recibe la sección "Documentos" de Mi perfil; solo request.user y rol especialista."""

    def get(self, request, *args, **kwargs):
        return redirect('mi_perfil')

    def post(self, request, *args, **kwargs):
        form = DocumentosVerificacionForm(request.POST, request.FILES)
        with transaction.atomic():
            # Si llegan dos envíos a la vez (doble clic), el segundo ya ve la primera solicitud.
            perfil = get_object_or_404(
                PerfilEspecialista.objects.select_for_update(), usuario=request.user)
            if not puede_enviar_documentos(perfil, solicitud_pendiente(request.user)):
                messages.info(request, 'Ya no puedes enviar documentos: tu cuenta ya está '
                                       'verificada o tus documentos están en revisión.')
                return redirect('mi_perfil')
            # Límite anti-spam antes de abrir las imágenes
            enviadas = SolicitudVerificacion.objects.filter(especialista=request.user)
            if (limites.cuantos_recientes(enviadas, 'fecha_envio', limites.DIA)
                    >= limites.SOLICITUDES_VERIFICACION_POR_DIA):
                messages.info(request, limites.AVISO_SOLICITUDES_VERIFICACION)
                return redirect('mi_perfil')
            if not form.is_valid():
                return self.mostrar(perfil, PerfilEspecialistaForm(instance=perfil),
                                    documentos_form=form, status=400)
            solicitud = form.save(commit=False)
            solicitud.especialista = request.user
            solicitud.save()
            # Misma transacción
            notificaciones.solicitud_nueva(solicitud)
            if perfil.estado_verificacion == PerfilEspecialista.Verificacion.RECHAZADO:
                perfil.estado_verificacion = PerfilEspecialista.Verificacion.PENDIENTE
                perfil.save(update_fields=['estado_verificacion'])
        messages.success(request, 'Enviamos tus documentos. Te avisaremos cuando se revisen.')
        return redirect('mi_perfil')


# Foto de perfil y vista previa

class SubirFotoView(MiPerfilView):
    """Sube la foto de request.user (limpiar_imagen) y borra la anterior del disco."""

    def get(self, request, *args, **kwargs):
        return redirect('mi_perfil')

    def post(self, request, *args, **kwargs):
        perfil = self.get_perfil()
        form = FotoPerfilForm(request.POST, request.FILES)
        if not form.is_valid():
            return self.mostrar(perfil, PerfilEspecialistaForm(instance=perfil),
                                foto_form=form, status=400)
        anterior = perfil.foto.name
        foto = form.cleaned_data['foto']
        perfil.foto.save(foto.name, foto, save=False)  # el nombre real lo pone ruta_foto()
        perfil.save(update_fields=['foto'])
        if anterior:
            almacen_documentos.delete(anterior)
        messages.success(request, 'Tu foto de perfil se guardó.')
        return redirect('mi_perfil')


@require_POST
def quitar_foto(request):
    """"Quitar foto": la borra del disco y vuelven las iniciales. Solo POST."""
    if not request.user.is_authenticated:
        return redirect_to_login(reverse('mi_perfil'))
    if not es_especialista(request.user):
        raise PermissionDenied
    perfil = get_object_or_404(PerfilEspecialista, usuario=request.user)
    if perfil.foto:
        anterior = perfil.foto.name
        perfil.foto = ''
        perfil.save(update_fields=['foto'])
        almacen_documentos.delete(anterior)
        messages.success(request, 'Quitaste tu foto de perfil.')
    return redirect('mi_perfil')


def foto_perfil(request, pk):
    """Foto de perfil desde la carpeta privada.

    La ven todos si el perfil es público, el propio especialista y un administrador con
    permiso. Cualquier otra persona recibe 404.
    """
    perfil = get_object_or_404(PerfilEspecialista, pk=pk)
    es_dueno = request.user.is_authenticated and perfil.usuario_id == request.user.pk
    es_admin = (request.user.is_staff
                and request.user.has_perm('usuarios.view_perfilespecialista')
                and doble_factor.verificado(request))
    if not (es_dueno or es_admin or perfiles_publicos().filter(pk=pk).exists()):
        raise Http404
    if not perfil.foto:
        raise Http404
    try:
        abierto = almacen_documentos.open(perfil.foto.name, 'rb')
    except (FileNotFoundError, ValueError):
        raise Http404
    respuesta = FileResponse(
        abierto, content_type='image/png' if perfil.foto.name.endswith('.png') else 'image/jpeg')
    respuesta['Content-Disposition'] = 'inline'
    # Que no se quede en caché y que el navegador no la interprete como otro tipo
    respuesta['Cache-Control'] = 'private, no-cache'
    respuesta['X-Content-Type-Options'] = 'nosniff'
    return respuesta


class VistaPreviaPerfilView(EspecialistaRequeridoMixin, TemplateView):
    """"Ver cómo me ven los pacientes", siempre de request.user. Los botones no funcionan."""

    template_name = 'usuarios/perfil_especialista.html'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        perfil = get_object_or_404(PerfilEspecialista, usuario=self.request.user)
        contexto.update(
            perfil=perfil,
            es_vista_previa=True,
            es_publico=perfiles_publicos().filter(pk=perfil.pk).exists(),
            regresar_url=reverse('mi_perfil'),
            **datos_calendario_perfil(perfil),
            **datos_resenas(self.request, perfil, se_puede_comentar=False),
        )
        return contexto


# Lista cerrada.
TIPOS_DOCUMENTO = {'titulo': 'ruta_titulo', 'cedula': 'ruta_cedula'}


@never_cache
@login_required
def ver_documento(request, pk, tipo):
    """Foto del título o de la cédula de una solicitud.

    Solo el especialista dueño o un administrador con permiso y doble factor verificado.
    Cualquier otra persona recibe 404. Nunca se sirven desde una carpeta pública.
    """
    campo = TIPOS_DOCUMENTO.get(tipo)
    if campo is None:
        raise Http404
    solicitudes = SolicitudVerificacion.objects.all()
    es_admin = (request.user.is_staff
                and request.user.has_perm('usuarios.view_solicitudverificacion')
                and doble_factor.verificado(request))
    if not es_admin:
        solicitudes = solicitudes.filter(especialista=request.user)
    solicitud = get_object_or_404(solicitudes, pk=pk)

    archivo = getattr(solicitud, campo)
    try:
        abierto = archivo.storage.open(archivo.name, 'rb')
    except (FileNotFoundError, ValueError):
        raise Http404
    tipo_contenido = 'image/png' if archivo.name.endswith('.png') else 'image/jpeg'
    respuesta = FileResponse(abierto, content_type=tipo_contenido)
    respuesta['Content-Disposition'] = 'inline'  # sin el nombre del archivo en disco
    # Sin caché compartida y sin que el navegador la interprete como otro tipo
    respuesta['Cache-Control'] = 'private, no-store'
    respuesta['X-Content-Type-Options'] = 'nosniff'
    return respuesta


# Mi agenda: horario de atención (RF-14, CU-16)

DIAS_SEMANA = dict(HorarioAtencion.DiaSemana.choices)


def url_dia_agenda(dia):
    """/mi-agenda/#dia-0: Mi agenda bajada hasta la tarjeta de ese día."""
    return f"{reverse('mi_agenda')}#dia-{dia}"


def numero_de_parametro(valor, largo_max=9):
    """'12' -> 12; cualquier otra cosa ('-1', 'hola', '²', '') -> None."""
    if valor and valor.isascii() and valor.isdigit() and len(valor) <= largo_max:
        return int(valor)
    return None


def es_verificado(perfil):
    return perfil.estado_verificacion == PerfilEspecialista.Verificacion.VERIFICADO


class MiAgendaView(EspecialistaRequeridoMixin, TemplateView):
    """Horario del especialista, una tarjeta por día; solo los rangos de request.user.

    Solo un especialista verificado define su horario (RF-14 depende de RF-05). El
    formulario se abre sin JavaScript con ?agregar=<día>, ?editar=<rango> o ?dia=<día>;
    un valor inválido o ajeno se ignora.
    """

    template_name = 'usuarios/mi_agenda.html'

    def get_perfil(self):
        return get_object_or_404(PerfilEspecialista, usuario=self.request.user)

    def mostrar(self, perfil, agregar_dia=None, editar_pk=None, form=None, status=200,
                abrir_dia=None):
        """Dibuja la página con como mucho una tarjeta abierta."""
        dias = []
        if es_verificado(perfil):
            horarios = list(HorarioAtencion.objects.filter(especialista=self.request.user))
            editando = next((h for h in horarios if h.pk == editar_pk), None)
            if editando is None:
                editar_pk = None  # no existe o no es suyo: se ignora
            if agregar_dia not in DIAS_SEMANA:
                agregar_dia = None
            if form is None and editando is not None:
                form = HorarioAtencionForm(instance=editando)
            elif form is None and agregar_dia is not None:
                form = HorarioAtencionForm()

            if abrir_dia not in DIAS_SEMANA:
                abrir_dia = None
            for numero, nombre in DIAS_SEMANA.items():
                rangos = [h for h in horarios if h.dia_semana == numero]
                agregando = agregar_dia == numero and editar_pk is None
                editando = any(h.pk == editar_pk for h in rangos)
                dias.append({
                    'numero': numero,
                    'nombre': nombre,
                    'rangos': rangos,
                    'resumen': ' · '.join(h.rango_texto for h in rangos),
                    'agregando': agregando,
                    'editando': editando,
                    'abierto': agregando or editando or abrir_dia == numero,
                    'url_abrir': f"{reverse('mi_agenda')}?dia={numero}#dia-{numero}",
                    'url_agregar': reverse('agregar_horario', args=[numero]),
                })
        respuesta = self.render_to_response(self.get_context_data(
            perfil=perfil, verificado=es_verificado(perfil), dias=dias,
            editar_pk=editar_pk, form=form if dias else None,
            url_agendar=reverse('agendar_cita', args=[perfil.pk]),
        ))
        respuesta.status_code = status
        return respuesta

    def get(self, request, *args, **kwargs):
        return self.mostrar(
            self.get_perfil(),
            agregar_dia=numero_de_parametro(request.GET.get('agregar'), largo_max=1),
            editar_pk=numero_de_parametro(request.GET.get('editar')),
            abrir_dia=numero_de_parametro(request.GET.get('dia'), largo_max=1),
        )

    def guardar(self, request, form, dia, editar_pk=None):
        """Guarda el formulario de una tarjeta o la vuelve a dibujar con errores (400)."""
        with transaction.atomic():
            # Si llegan dos envíos a la vez, el segundo ya ve el primer rango y no se enciman.
            perfil = get_object_or_404(
                PerfilEspecialista.objects.select_for_update(), usuario=request.user)
            if not es_verificado(perfil):
                messages.info(request, 'Podrás definir tu horario cuando se verifique tu cuenta.')
                return redirect('mi_agenda')
            if not form.is_valid():
                return self.mostrar(perfil, agregar_dia=dia, editar_pk=editar_pk,
                                    form=form, status=400)
            horario = form.save()
        accion = 'Guardaste' if editar_pk else 'Agregaste'
        messages.success(request, f'{accion} el horario: {horario.get_dia_semana_display()} '
                                  f'de {horario.rango_texto}.')
        return redirect(url_dia_agenda(horario.dia_semana))


class AgregarHorarioView(MiAgendaView):
    """Agregar un rango. El día sale de la dirección y el dueño es request.user; fuera de 0-6, 404."""

    def get(self, request, dia, *args, **kwargs):
        # Con GET abre el formulario de esa tarjeta
        return redirect(f"{reverse('mi_agenda')}?agregar={dia}#dia-{dia}")

    def post(self, request, dia, *args, **kwargs):
        if dia not in DIAS_SEMANA:
            raise Http404
        form = HorarioAtencionForm(request.POST, instance=HorarioAtencion(
            especialista=request.user, dia_semana=dia))
        return self.guardar(request, form, dia)


class EditarHorarioView(MiAgendaView):
    """Editar un rango del usuario (el de otro, 404). Solo cambian Desde y Hasta."""

    def get(self, request, pk, *args, **kwargs):
        return redirect(f"{reverse('mi_agenda')}?editar={pk}")

    def post(self, request, pk, *args, **kwargs):
        horario = get_object_or_404(HorarioAtencion, pk=pk, especialista=request.user)
        form = HorarioAtencionForm(request.POST, instance=horario)
        return self.guardar(request, form, horario.dia_semana, editar_pk=horario.pk)


@require_POST
def eliminar_horario(request, pk):
    """Elimina un rango del usuario. Solo POST; el de otro, 404."""
    if not request.user.is_authenticated:
        return redirect_to_login(reverse('mi_agenda'))
    if not es_especialista(request.user):
        raise PermissionDenied
    horario = get_object_or_404(HorarioAtencion, pk=pk, especialista=request.user)
    perfil = get_object_or_404(PerfilEspecialista, usuario=request.user)
    if not es_verificado(perfil):
        messages.info(request, 'Podrás cambiar tu horario cuando se verifique tu cuenta.')
        return redirect('mi_agenda')
    horario.delete()
    messages.success(request, f'Eliminaste el horario: {horario.get_dia_semana_display()} '
                              f'de {horario.rango_texto}.')
    return redirect(url_dia_agenda(horario.dia_semana))


# Perfil público del especialista (RF-06)

def perfiles_publicos():
    """Perfiles públicos: verificados, activos, rol doctor y no ocultos por el administrador."""
    return PerfilEspecialista.objects.select_related('usuario').filter(
        estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO,
        oculto=False,
        usuario__is_active=True,
        usuario__rol=Usuario.Rol.DOCTOR,
    )


def perfil_especialista(request, pk):
    """Perfil público, sin sesión. Pendiente, rechazado o inexistente dan el mismo 404."""
    perfil = get_object_or_404(perfiles_publicos(), pk=pk)
    return render(request, 'usuarios/perfil_especialista.html', {
        'perfil': perfil,
        'url_chat': reverse('chat_especialista', args=[perfil.pk]),
        # Sin sesión pide entrar
        'url_reportar': reverse('reportar_especialista', args=[perfil.pk]),
        'url_agendar': reverse('agendar_cita', args=[perfil.pk]),
        'regresar_url': url_regresar_a_busqueda(request.GET),
        **datos_calendario_perfil(perfil),
        **datos_resenas(request, perfil),
    })


# Reseñas (RF-10, RF-11, RF-13)

# No se llama "pagina" porque esa ya la usa el regreso a la búsqueda.
PARAMETRO_PAGINA_RESENAS = 'pagina_resenas'


def datos_resenas(request, perfil, se_puede_comentar=True):
    """Promedio, reseñas paginadas (también las ocultas) y quién puede comentar.

    se_puede_comentar=False: solo lectura (vista previa y Mi perfil).
    """
    especialista = perfil.usuario
    pagina = Paginator(resenas_publicas(especialista), RESENAS_POR_PAGINA).get_page(
        request.GET.get(PARAMETRO_PAGINA_RESENAS))
    # list(): la plantilla usa estas mismas reseñas con los datos de abajo
    pagina.object_list = list(pagina.object_list)

    puede = se_puede_comentar and puede_comentar(request.user, especialista)
    ya_comentadas = set()
    if puede:
        ya_comentadas = set(ComentarioResena.objects.filter(
            paciente=request.user, resena__in=[r.pk for r in pagina.object_list],
        ).values_list('resena_id', flat=True))
    for resena in pagina.object_list:
        es_mia = request.user.is_authenticated and resena.cita.paciente_id == request.user.pk
        resena.ya_comente = resena.pk in ya_comentadas
        resena.puede_comentarla = (puede and resena.visible and not es_mia
                                   and not resena.ya_comente)

    consulta = request.GET.copy()
    consulta.pop(PARAMETRO_PAGINA_RESENAS, None)
    return {
        'resumen_resenas': resumen(especialista),
        'pagina_resenas': pagina,
        'parametro_pagina_resenas': PARAMETRO_PAGINA_RESENAS,
        'consulta_resenas': consulta.urlencode(),
        'resenas_solo_lectura': not se_puede_comentar,
        'comentario_form': ComentarioResenaForm() if puede else None,
        # Sin sesión: "Inicia sesión para comentar" y después regresa aquí
        'url_entrar_comentar': (f"{reverse('entrar')}?{urlencode({'next': request.get_full_path()})}"
                                if se_puede_comentar and not request.user.is_authenticated
                                else None),
    }


@require_POST
def comentar_resena(request, pk):
    """Comentar una reseña (RF-11). Solo POST.

    Reseña visible y especialista público (si no, 404). Solo un paciente con cita
    completada con ese especialista, que no sea el autor, una vez por reseña.
    """
    resena = get_object_or_404(Resena.objects.select_related('cita'), pk=pk, visible=True)
    perfil = get_object_or_404(perfiles_publicos(), usuario_id=resena.cita.especialista_id)
    url_perfil = reverse('perfil_especialista', args=[perfil.pk])
    if not request.user.is_authenticated:
        return redirect_to_login(url_perfil)

    # Solo si es un número
    pagina = request.POST.get(PARAMETRO_PAGINA_RESENAS, '')
    if pagina.isascii() and pagina.isdigit() and len(pagina) <= 4:
        url_perfil += '?' + urlencode({PARAMETRO_PAGINA_RESENAS: pagina})
    url_resena = f'{url_perfil}#resena-{resena.pk}'

    es_autor = resena.cita.paciente_id == request.user.pk
    if es_autor or not puede_comentar(request.user, resena.cita.especialista):
        messages.error(request, 'Solo pueden comentar los pacientes que tuvieron una cita '
                                'completada con este especialista.')
        return redirect(url_resena)

    form = ComentarioResenaForm(request.POST)
    if not form.is_valid():
        for errores in form.errors.values():
            for error in errores:
                messages.error(request, error)
        return redirect(url_resena)
    try:
        comentar(request.user, resena, form.cleaned_data['comentario'])
    except ComentarioRepetido:
        messages.info(request, 'Ya comentaste esta reseña.')
        return redirect(url_resena)
    except LimiteDeResenas as limite:
        messages.info(request, str(limite))  # límite anti-spam
        return redirect(url_resena)
    messages.success(request, 'Tu comentario se publicó.')
    return redirect(url_resena)


def agendar_cita(request, pk):
    """"Agendar cita": resumen y calendario (RF-14). Pública; pedir la hora sí requiere sesión.

    Regresar se arma aquí, nunca se toma de la URL.
    """
    perfil = get_object_or_404(perfiles_publicos(), pk=pk)
    calendario = calendario_publico(perfil)
    return render(request, 'usuarios/agendar_cita.html', {
        'perfil': perfil,
        'url_chat': reverse('chat_especialista', args=[perfil.pk]),
        'calendario': calendario,
        'tiene_horario': bool(calendario),
        'url_perfil': reverse('perfil_especialista', args=[perfil.pk]),
    })


def url_solicitar_cita(perfil_pk, fecha, hora):
    """/citas/solicitar/?perfil=3&fecha=2026-11-24&hora=09:00"""
    datos = {'perfil': perfil_pk, 'fecha': fecha.isoformat(), 'hora': f'{hora:%H:%M}'}
    # safe=':' deja "09:00" legible
    return f"{reverse('solicitar_cita')}?{urlencode(datos, safe=':')}"


def armar_calendario(especialista, url_hora, sin_contar=None, hora_propia=None):
    """Calendario de cuatro estados para los próximos 28 días.

    url_hora: a dónde lleva cada hora libre. sin_contar y hora_propia: al reprogramar, la
    propia cita no se tapa y su hora actual sale "Reservado". Solo fechas, horas y estado:
    nunca datos de otras personas.
    """
    dias = []
    for fecha, atiende, horas in agenda.calendario_completo(especialista, sin_contar=sin_contar):
        dia = {
            'fecha': fecha,
            'id': f'dia-{fecha.isoformat()}',
            'atiende': atiende,
            'horas': [],
            'libres': 0,
        }
        etiqueta_dia = date_format(fecha, 'l j \\d\\e F').lower()
        for hora, estado in horas:
            if hora_propia == (fecha, hora):
                estado = agenda.RESERVADO
            datos = {'hora': hora, 'estado': estado}
            if estado == agenda.LIBRE:
                dia['libres'] += 1
                datos['url'] = url_hora(fecha, hora)
                datos['etiqueta'] = f'{etiqueta_dia} · {formato_hora(hora)}'
            dia['horas'].append(datos)
        dias.append(dia)
    return dias


def calendario_publico(perfil):
    """Calendario donde cada hora libre lleva a Confirmar cita."""
    return armar_calendario(
        perfil.usuario, lambda fecha, hora: url_solicitar_cita(perfil.pk, fecha, hora))


def datos_calendario_perfil(perfil):
    """Calendario corto del perfil: solo los días que atiende, desde el primero con horas libres."""
    calendario = calendario_publico(perfil)
    dias = [dia for dia in calendario if dia['atiende']]
    primero = next((dia for dia in dias if dia['libres']), dias[0] if dias else None)
    for dia in dias:
        dia['es_inicial'] = dia is primero
    return {'tiene_horario': bool(calendario), 'calendario': dias, 'dia_inicial': primero,
            'meses': meses_del_calendario(calendario)}


DIA_LIBRE, DIA_LLENO, DIA_NO_ATIENDE, DIA_FUERA = 'libre', 'lleno', 'no-atiende', 'fuera'
TEXTO_ESTADO_DIA = {
    DIA_LIBRE: 'con horas libres',
    DIA_LLENO: 'sin horas libres',
    DIA_NO_ATIENDE: 'no atiende',
    DIA_FUERA: 'fuera de los próximos 28 días',
}


def meses_del_calendario(calendario):
    """Cuadro del mes para elegir un día en el perfil.

    Usa solo lo que ya calculó el servidor: el navegador no adivina qué días tienen horas.
    """
    if not calendario:
        return []
    por_fecha = {dia['fecha']: dia for dia in calendario}
    meses = []
    for anio, mes in sorted({(dia['fecha'].year, dia['fecha'].month) for dia in calendario}):
        semanas = []
        for semana in pycalendar.Calendar(firstweekday=0).monthdatescalendar(anio, mes):
            fila = []
            for fecha in semana:
                if fecha.month != mes:
                    fila.append(None)
                    continue
                dia = por_fecha.get(fecha)
                if dia is None:
                    estado = DIA_FUERA
                elif not dia['atiende']:
                    estado = DIA_NO_ATIENDE
                elif dia['libres']:
                    estado = DIA_LIBRE
                else:
                    estado = DIA_LLENO
                fila.append({
                    'fecha': fecha,
                    'numero': fecha.day,
                    'estado': estado,
                    'etiqueta': (f"{date_format(fecha, 'l j \\d\\e F').lower()}, "
                                 f'{TEXTO_ESTADO_DIA[estado]}'),
                })
            semanas.append(fila)
        meses.append({'nombre': date_format(date(anio, mes, 1), 'F Y').capitalize(),
                      'semanas': semanas})
    return meses


def proximo_horario(especialista):
    """Próximo horario libre ('Hoy 16:00', 'Mañana 9:00', 'lun 30 nov 9:00'), o ''."""
    libres = horarios_libres(especialista)
    if not libres:
        return ''
    fecha, horas = libres[0]
    hoy = agenda.ahora_local().date()
    if fecha == hoy:
        dia = 'Hoy'
    elif fecha == hoy + timedelta(days=1):
        dia = 'Mañana'
    else:
        dia = date_format(fecha, 'D j M').lower().replace('.', '')
    return f'{dia} {formato_hora(horas[0])}'


# Directorio y búsqueda de especialistas (RF-07)

LARGO_MAX_BUSQUEDA = 100
POR_PAGINA = 10
MAX_NOMBRES_SUGERIDOS = 500


def ubicaciones_publicas():
    """(estado, ciudad, municipio) de los perfiles públicos, sin repetir."""
    return list(
        perfiles_publicos().order_by('estado', 'ciudad', 'municipio')
        .values_list('estado', 'ciudad', 'municipio').distinct()
    )


def sin_repetir_en_orden(valores):
    """Sin vacíos ni repetidos, A-Z sin acentos ("Álamos" va con la A)."""
    por_clave = {}
    for valor in valores:
        clave = normalizar_texto(valor)
        if clave:
            por_clave.setdefault(clave, valor)
    return [por_clave[clave] for clave in sorted(por_clave)]


def listas_de_ubicacion(ubicaciones, estado='', ciudad=''):
    """Las 3 listas de los filtros en cascada Estado -> Ciudad -> Municipio."""
    def coincide(valor, elegido):
        return not elegido or normalizar_texto(valor) == normalizar_texto(elegido)

    estados = sin_repetir_en_orden(e for e, _, _ in ubicaciones)
    ciudades = sin_repetir_en_orden(c for e, c, _ in ubicaciones if coincide(e, estado))
    municipios = sin_repetir_en_orden(
        m for e, c, m in ubicaciones if coincide(e, estado) and coincide(c, ciudad))
    return estados, ciudades, municipios


def elegir_de_la_lista(valor, opciones):
    """La opción tal como está en la lista, o ''. Compara sin acentos ni mayúsculas."""
    por_clave = {normalizar_texto(opcion): opcion for opcion in opciones}
    return por_clave.get(normalizar_texto(valor[:200]), '')


def nombres_sugeridos():
    """Nombres para las sugerencias del buscador.

    values_list solo trae nombre y apellidos: nunca llegan usuario, correo ni teléfono.
    """
    filas = perfiles_publicos().order_by(
        'usuario__first_name', 'usuario__last_name', 'pk',
    ).values_list('usuario__first_name', 'usuario__last_name')
    completos = (f'{nombre} {apellidos}'.strip() for nombre, apellidos in filas)
    # Van dentro de cada página del buscador
    return list(dict.fromkeys(nombre for nombre in completos if nombre))[:MAX_NOMBRES_SUGERIDOS]


def especialidades_disponibles():
    """Especialidades oficiales y luego las escritas con "Otra", de la A a la Z."""
    propias = perfiles_publicos().order_by().values_list('especialidad', flat=True).distinct()
    oficiales = {normalizar_texto(e) for e in ESPECIALIDADES}
    extras = sin_repetir_en_orden(e for e in propias if normalizar_texto(e) not in oficiales)
    return [*ESPECIALIDADES, *extras]


PALABRAS_VACIAS = {'de', 'del', 'la', 'el', 'en', 'y'}
CDMX = 'ciudad de mexico'


def terminos_de_busqueda(texto):
    """Parte lo escrito en términos; cada término debe aparecer en algún campo.

    "cdmx" y "ciudad de méxico" son uno solo, las palabras vacías se ignoran salvo que sean
    lo único escrito y "oncologia" se acorta para encontrar "oncológica".
    """
    limpio = normalizar_texto(texto)
    limpio = f' {limpio} '.replace(f' {CDMX} ', ' cdmx ').strip()
    palabras = limpio.split()[:10]
    utiles = [p for p in palabras if p not in PALABRAS_VACIAS] or palabras
    terminos = []
    for palabra in utiles:
        if palabra == 'cdmx':
            terminos.append(CDMX)
            continue
        for fin in ('ica', 'ico', 'ia'):
            if len(palabra) >= 7 and palabra.endswith(fin):
                palabra = palabra[:-len(fin)]
                break
        terminos.append(palabra)
    return terminos


def filtrar_por_texto(perfiles, texto):
    """Cada término debe aparecer en nombre, especialidad o ubicación (solo ORM)."""
    campos = ('usuario__first_name', 'usuario__last_name', 'especialidad',
              'estado', 'ciudad', 'municipio')
    for termino in terminos_de_busqueda(texto):
        condicion = Q()
        for campo in campos:
            condicion |= Q(**{f'{campo}__icontains': termino})
        if termino == CDMX:
            condicion |= Q(estado__icontains='cdmx') | Q(ciudad__icontains='cdmx')
        perfiles = perfiles.filter(condicion)
    return perfiles


def lugares_sugeridos(ubicaciones):
    """Estados y municipios para el grupo "Lugares" de las sugerencias."""
    vistos, lugares = set(), []
    for estado, ciudad, municipio in ubicaciones:
        for nombre, clave, ciudad_f, municipio_f in (
                (estado, ('e', normalizar_texto(estado)), '', ''),
                (municipio, ('m', normalizar_texto(estado), normalizar_texto(ciudad),
                             normalizar_texto(municipio)), ciudad, municipio)):
            if nombre and clave not in vistos:
                vistos.add(clave)
                etiqueta = nombre if clave[0] == 'e' else formatear_ubicacion(nombre, estado)
                lugares.append({'nombre': nombre, 'etiqueta': etiqueta, 'estado': estado,
                                'ciudad': ciudad_f, 'municipio': municipio_f})
    return sorted(lugares, key=lambda l: normalizar_texto(l['nombre']))


def leer_filtros(datos, ubicaciones):
    """Limpia los filtros de la dirección; nunca se confía en lo que escribe el usuario.

    q se recorta a 100 caracteres; estado, ciudad y municipio solo se aceptan si están en
    su lista en cascada; pagina solo un número corto.
    """
    q = ' '.join(datos.get('q', '').split())[:LARGO_MAX_BUSQUEDA]

    estados, _, _ = listas_de_ubicacion(ubicaciones)
    estado = elegir_de_la_lista(datos.get('estado', ''), estados)
    _, ciudades, _ = listas_de_ubicacion(ubicaciones, estado)
    ciudad = elegir_de_la_lista(datos.get('ciudad', ''), ciudades)
    _, _, municipios = listas_de_ubicacion(ubicaciones, estado, ciudad)
    municipio = elegir_de_la_lista(datos.get('municipio', ''), municipios)
    especialidad = elegir_de_la_lista(
        datos.get('especialidad', ''), especialidades_disponibles())

    pagina = datos.get('pagina', '')
    if not (pagina.isascii() and pagina.isdigit() and len(pagina) <= 4):
        pagina = ''
    return {'q': q, 'especialidad': especialidad, 'estado': estado, 'ciudad': ciudad,
            'municipio': municipio, 'pagina': pagina}


def filtros_en_url(filtros):
    """Filtros con valor como texto para la dirección; urlencode evita inyectar parámetros."""
    return urlencode({clave: valor for clave, valor in filtros.items() if valor})


# Lista cerrada: nadie puede mandar al usuario a otra dirección.
ORIGENES_BUSQUEDA = {'inicio': 'inicio', 'busqueda': 'buscar_especialistas'}


def url_regresar_a_busqueda(datos):
    """Botón Regresar del perfil: vuelve al buscador con sus filtros, o None.

    Se arma con reverse() y filtros limpios, nunca con una URL del usuario.
    """
    ruta = ORIGENES_BUSQUEDA.get(datos.get('desde'))
    if ruta is None:
        return None
    filtros = leer_filtros(datos, ubicaciones_publicas())
    texto = filtros_en_url(filtros)
    return reverse(ruta) + (f'?{texto}' if texto else '')


def ordenar_alfabeticamente(perfiles):
    """Por nombre y apellido; el pk desempata para que la paginación no cambie."""
    return perfiles.order_by('usuario__first_name', 'usuario__last_name', 'pk')


def ordenar_por_calificacion(perfiles):
    """"El mejor de tu ciudad" (RF-07): mayor promedio primero, sin reseñas al final.

    Empates: más reseñas, luego nombre y pk para que la paginación no cambie.
    """
    return con_calificacion(perfiles).order_by(
        F('promedio').desc(nulls_last=True), F('total_resenas').desc(),
        'usuario__first_name', 'usuario__last_name', 'pk')


def url_todo_el_estado(ruta, filtros, ubicaciones):
    """"Buscar en todo el estado": sin ciudad ni municipio. None si no había municipio."""
    if not filtros['municipio']:
        return None
    estado = filtros['estado'] or next(
        (e for e, c, m in ubicaciones
         if normalizar_texto(m) == normalizar_texto(filtros['municipio'])
         and (not filtros['ciudad'] or normalizar_texto(c) == normalizar_texto(filtros['ciudad']))),
        '')
    texto = filtros_en_url({'q': filtros['q'], 'especialidad': filtros['especialidad'],
                            'estado': estado})
    return ruta + (f'?{texto}' if texto else '')


def buscar_especialistas(request):
    """Directorio público de especialistas con filtros (también /especialistas/).

    Solo ORM. La colación utf8mb4_unicode_ci no distingue mayúsculas ni acentos.
    """
    es_inicio = request.resolver_match.url_name == 'inicio'
    # El especialista que abre "/" va a su propia pantalla de inicio.
    if es_inicio and es_especialista(request.user):
        return redirect('mi_perfil')

    ubicaciones = ubicaciones_publicas()
    filtros = leer_filtros(request.GET, ubicaciones)
    # Sirven sin JavaScript
    estados, ciudades, municipios = listas_de_ubicacion(
        ubicaciones, filtros['estado'], filtros['ciudad'])

    perfiles = filtrar_por_texto(perfiles_publicos(), filtros['q'])
    if filtros['especialidad']:
        perfiles = perfiles.filter(especialidad__iexact=filtros['especialidad'])

    for campo in ('estado', 'ciudad', 'municipio'):
        if filtros[campo]:
            perfiles = perfiles.filter(**{f'{campo}__iexact': filtros[campo]})

    lugar = formatear_ubicacion(filtros['municipio'], filtros['ciudad'], filtros['estado'])
    if lugar:
        perfiles = ordenar_por_calificacion(perfiles)
        titulo = f'Especialistas en {lugar}'
    else:
        # La tarjeta muestra el promedio aunque el orden sea por nombre
        perfiles = ordenar_alfabeticamente(con_calificacion(perfiles))
        titulo = 'Especialistas'

    pagina = Paginator(perfiles, POR_PAGINA).get_page(filtros['pagina'] or 1)
    # Solo los 10 de esta página
    for perfil in pagina.object_list:
        perfil.proximo_horario = proximo_horario(perfil.usuario)
    sin_pagina = {campo: filtros[campo]
                  for campo in ('q', 'especialidad', 'estado', 'ciudad', 'municipio')}
    filtros_url = filtros_en_url(sin_pagina)
    # Para que Regresar vuelva a esta página con todo
    desde = 'inicio' if es_inicio else 'busqueda'
    pagina_actual = str(pagina.number) if pagina.number > 1 else ''
    url_desde_busqueda = filtros_en_url(dict(desde=desde, **sin_pagina, pagina=pagina_actual))

    return render(request, 'usuarios/buscar_especialistas.html', {
        'q': filtros['q'],
        'especialidad': filtros['especialidad'],
        'opciones_especialidad': especialidades_disponibles(),
        'filtros_activos': sum(bool(filtros[c]) for c in (
            'especialidad', 'estado', 'ciudad', 'municipio')),
        'texto_busqueda': filtros['q'] or ', '.join(filter(None, (
            filtros['especialidad'], lugar))),
        'url_todo_el_estado': url_todo_el_estado(request.path, filtros, ubicaciones),
        'lugares_sugeridos': lugares_sugeridos(ubicaciones),
        'estado': filtros['estado'],
        'ciudad': filtros['ciudad'],
        'municipio': filtros['municipio'],
        'estados': estados,
        'ciudades': ciudades,
        'municipios': municipios,
        # Solo lugares públicos, con json_script y sin rutas JSON.
        'ubicaciones': [list(fila) for fila in ubicaciones],
        'titulo': titulo,
        'pagina': pagina,
        'filtros_url': filtros_url,
        'url_desde_busqueda': url_desde_busqueda,
        'hay_filtros': bool(filtros_url),
        'largo_max': LARGO_MAX_BUSQUEDA,
        'es_inicio': es_inicio,
        'especialidades': ESPECIALIDADES,
        'nombres_sugeridos': nombres_sugeridos(),
        'url_sin_filtros': request.path,
    })


def perfil_publico_de_parametro(valor):
    """El perfil público de ?perfil=, o None. isascii() evita "²"; el largo, números gigantes."""
    if not (valor.isascii() and valor.isdigit() and len(valor) <= 9):
        return None
    return perfiles_publicos().filter(pk=int(valor)).first()


def es_paciente(usuario):
    """True si tiene sesión y su rol es paciente."""
    return usuario.is_authenticated and usuario.rol == Usuario.Rol.PACIENTE


class PacienteRequeridoMixin(LoginRequiredMixin):
    """Pantallas solo del paciente. Sin sesión: a Entrar; otro rol: 403."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not es_paciente(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


AVISO_SOLO_PACIENTES = 'Solo los pacientes pueden agendar citas.'


class SolicitarCitaView(LoginRequiredMixin, TemplateView):
    """"Confirmar cita" (RF-08, CU-09). GET muestra el resumen; POST guarda la cita "solicitada".

    - Sin sesión: a Entrar y regresa con el mismo horario.
    - Solo pacientes; perfil inexistente o no verificado: 404.
    - El horario se revisa en el GET, en el POST y otra vez dentro de la transacción
    (usuarios/citas.py), junto con los límites del paciente.
    - Un código no válido no guarda nada y cuenta para el límite de intentos.
    """

    template_name = 'usuarios/confirmar_cita.html'

    def pantalla(self, perfil, fecha, hora, form, status=200, codigo_aplicado=None):
        """Resumen y formulario. codigo_aplicado: el que pasó "Aplicar código"."""
        respuesta = self.render_to_response(self.get_context_data(
            perfil=perfil, fecha=fecha, hora=hora, form=form, codigo_aplicado=codigo_aplicado,
            fecha_iso=fecha.isoformat(), hora_iso=f'{hora:%H:%M}',
            url_agendar=reverse('agendar_cita', args=[perfil.pk]),
        ))
        respuesta.status_code = status
        return respuesta

    def leer_horario(self, datos):
        """(perfil, fecha, hora) de la dirección o del formulario. Perfil inválido: 404."""
        perfil = perfil_publico_de_parametro(datos.get('perfil', ''))
        if perfil is None:
            raise Http404
        return perfil, leer_fecha(datos.get('fecha')), leer_hora(datos.get('hora'))

    def handle_no_permission(self):
        """Con POST la dirección no trae el horario: se arma con los datos del formulario."""
        if self.request.method == 'POST':
            perfil = perfil_publico_de_parametro(self.request.POST.get('perfil', ''))
            fecha = leer_fecha(self.request.POST.get('fecha'))
            hora = leer_hora(self.request.POST.get('hora'))
            if perfil and fecha and hora:
                return redirect_to_login(url_solicitar_cita(perfil.pk, fecha, hora))
        return super().handle_no_permission()

    def get(self, request, *args, **kwargs):
        perfil, fecha, hora = self.leer_horario(request.GET)
        url_agendar = reverse('agendar_cita', args=[perfil.pk])

        if not es_paciente(request.user):
            messages.info(request, AVISO_SOLO_PACIENTES)
            return redirect(url_agendar)
        es_valido = (fecha is not None and hora is not None
                     and es_horario_libre(perfil.usuario, fecha, hora))
        if not es_valido:
            messages.error(request, 'Ese horario no está disponible. Elige otro del calendario.')
            return redirect(url_agendar)
        if paciente_tiene_cita(request.user, fecha_hora_mexico(fecha, hora)):
            messages.error(request, AVISO_PACIENTE_OCUPADO)
            return redirect(url_agendar)
        try:
            # Aviso temprano; al confirmar se revisa otra vez dentro de la transacción
            revisar_limites(request.user, perfil.usuario)
        except LimiteDeCitas as limite:
            messages.error(request, str(limite))
            return redirect(url_agendar)

        return self.pantalla(perfil, fecha, hora, CodigoCitaForm())

    def post(self, request, *args, **kwargs):
        perfil, fecha, hora = self.leer_horario(request.POST)
        url_agendar = reverse('agendar_cita', args=[perfil.pk])

        if not es_paciente(request.user):
            messages.info(request, AVISO_SOLO_PACIENTES)
            return redirect(url_agendar)
        form = CodigoCitaForm(request.POST)
        form.is_valid()  # el campo es opcional y solo se limpia
        codigo = form.cleaned_data.get('codigo', '')
        # "Aplicar código" solo muestra el beneficio; no guarda la cita.
        solo_aplicar = request.POST.get('accion') == 'aplicar'
        try:
            if fecha is None or hora is None:
                raise HorarioNoDisponible
            if solo_aplicar and not codigo:
                form.add_error('codigo', 'Escribe un código para aplicarlo.')
                return self.pantalla(perfil, fecha, hora, form)
            if codigo:
                # Cuenta el intento si no vale
                descuento = revisar_codigo(request.user, codigo, perfil.usuario, fecha)
                if solo_aplicar:
                    return self.pantalla(perfil, fecha, hora, CodigoCitaForm({'codigo': codigo}),
                                         codigo_aplicado=descuento)
            cita = agendar(request.user, perfil, fecha, hora, codigo=codigo)
        except DemasiadosIntentos as error:
            form.add_error('codigo', str(error))
            return self.pantalla(perfil, fecha, hora, form, status=429)
        except CodigoNoValido as error:
            form.add_error('codigo', str(error))
            return self.pantalla(perfil, fecha, hora, form)
        except HorarioNoDisponible:
            messages.error(request, 'Ese horario ya no está disponible, elige otro.')
            return redirect(url_agendar)
        except PacienteOcupado:
            messages.error(request, AVISO_PACIENTE_OCUPADO)
            return redirect(url_agendar)
        except LimiteDeCitas as limite:
            messages.error(request, str(limite))
            return redirect(url_agendar)

        if cita.codigo:
            messages.success(request, f'Solicitud enviada con el código {cita.codigo.codigo} '
                                      f'({cita.codigo.beneficio}). Te avisaremos cuando el '
                                      'especialista la confirme.')
        else:
            messages.success(request, 'Solicitud enviada. Te avisaremos cuando el '
                                      'especialista la confirme.')
        return redirect('mis_citas')


AVISO_PACIENTE_OCUPADO = 'Ya tienes otra cita a esa hora. Elige otro horario.'


# Mis citas del paciente (RF-08, CU-10)

class MisCitasView(PacienteRequeridoMixin, TemplateView):
    """Citas de request.user en tres secciones. Del especialista solo se muestra el nombre."""

    template_name = 'usuarios/mis_citas.html'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        ahora = agenda.ahora_local()
        citas = list(Cita.objects.filter(paciente=self.request.user)
                     .select_related('especialista', 'resena', 'codigo').order_by('fecha_hora'))

        # Solo si el perfil sigue siendo público; si no, no hay calendario que mostrar.
        perfil_de = dict(perfiles_publicos()
                         .filter(usuario_id__in={c.especialista_id for c in citas})
                         .values_list('usuario_id', 'pk'))
        for cita in citas:
            cita.se_puede_cancelar = cita.puede_cancelarse(ahora)
            es_publico = cita.especialista_id in perfil_de
            cita.url_otro_horario = None
            if cita.estado == Cita.Estado.RECHAZADA and es_publico:
                cita.url_otro_horario = reverse('agendar_cita',
                                                args=[perfil_de[cita.especialista_id]])
            cita.url_reprogramar = None
            if cita.puede_reprogramarse(ahora) and es_publico:
                cita.url_reprogramar = reverse('reprogramar_cita', args=[cita.pk])
            # getattr da None si no tiene reseña.
            cita.mi_resena = getattr(cita, 'resena', None)
            cita.url_calificar = None
            if cita.estado == Cita.Estado.COMPLETADA and cita.mi_resena is None:
                cita.url_calificar = reverse('calificar_cita', args=[cita.pk])

        futuras = [c for c in citas if c.fecha_hora > ahora]
        contexto.update(
            proximas=[c for c in futuras if c.ocupa],
            canceladas_rechazadas=[c for c in futuras if c.estado in (
                Cita.Estado.CANCELADA, Cita.Estado.RECHAZADA)],
            anteriores=[c for c in reversed(citas) if c.fecha_hora <= ahora],
        )
        return contexto


@require_POST
def cancelar_cita(request, pk):
    """"Cancelar cita". Solo POST; la cita de otra persona da 404."""
    if not request.user.is_authenticated:
        return redirect_to_login(reverse('mis_citas'))
    if not es_paciente(request.user):
        raise PermissionDenied
    cita = get_object_or_404(Cita.objects.select_related('paciente', 'especialista'),
                             pk=pk, paciente=request.user)
    # Cancelar y avisar van juntos: o pasan los dos o ninguno
    with transaction.atomic():
        cancelada = cita.cancelar(agenda.ahora_local())
        if cancelada:
            notificaciones.cita_cancelada_por_paciente(cita)
    if cancelada:
        messages.success(request, f'Cancelaste tu cita del {texto_de_cita(cita)}. '
                                  'El horario quedó libre.')
    else:
        messages.info(request, 'Esta cita ya no se puede cancelar.')
    return redirect('mis_citas')


class CalificarCitaView(PacienteRequeridoMixin, TemplateView):
    """"Calificar" una cita (RF-10). La de otra persona da 404.

    Solo completadas y sin reseña; al guardar se revisa otra vez en una transacción.
    """

    template_name = 'usuarios/calificar_cita.html'

    def get_cita(self):
        return get_object_or_404(Cita.objects.select_related('especialista'),
                                 pk=self.kwargs['pk'], paciente=self.request.user)

    def aviso_si_no_se_puede(self, cita):
        """Aviso si la cita no se puede calificar; None si sí."""
        if Resena.objects.filter(cita=cita).exists():
            return 'Ya calificaste esta cita.'
        if cita.estado != Cita.Estado.COMPLETADA:
            return 'Solo puedes calificar citas completadas.'
        return None

    def mostrar(self, cita, form):
        return self.render_to_response(self.get_context_data(cita=cita, form=form))

    def get(self, request, *args, **kwargs):
        cita = self.get_cita()
        aviso = self.aviso_si_no_se_puede(cita)
        if aviso:
            messages.info(request, aviso)
            return redirect('mis_citas')
        return self.mostrar(cita, ResenaForm())

    def post(self, request, *args, **kwargs):
        cita = self.get_cita()
        aviso = self.aviso_si_no_se_puede(cita)
        if aviso:
            messages.info(request, aviso)
            return redirect('mis_citas')
        form = ResenaForm(request.POST)
        if not form.is_valid():
            return self.mostrar(cita, form)
        try:
            calificar(request.user, cita.pk, form.cleaned_data['calificacion'],
                      form.cleaned_data['comentario'], form.cleaned_data['anonima'])
        except CitaNoCalificable:
            messages.info(request, 'Esta cita ya no se puede calificar.')
            return redirect('mis_citas')
        except LimiteDeResenas as limite:
            # Lo que escribió se queda en el formulario
            form.add_error(None, str(limite))
            respuesta = self.mostrar(cita, form)
            respuesta.status_code = 429
            return respuesta
        messages.success(request, 'Gracias por calificar tu cita.')
        return redirect(f"{reverse('mis_citas')}#cita-{cita.pk}")


# Pestaña "Citas" del especialista (RF-15, CU-17)

class CitasEspecialistaView(EspecialistaRequeridoMixin, TemplateView):
    """Citas de request.user en tres secciones. Del paciente solo el nombre, nunca correo ni teléfono."""

    template_name = 'usuarios/citas_especialista.html'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        ahora = agenda.ahora_local()
        mias = (Cita.objects.filter(especialista=self.request.user)
                .select_related('paciente', 'codigo'))
        citas = list(mias.filter(fecha_hora__gt=ahora).order_by('fecha_hora'))
        contexto.update(
            solicitudes=[c for c in citas if c.estado == Cita.Estado.SOLICITADA],
            confirmadas=[c for c in citas if c.estado == Cita.Estado.CONFIRMADA],
            # Igual que Cita.puede_completarse
            por_completar=mias.filter(
                estado=Cita.Estado.CONFIRMADA,
                fecha_hora__lte=ahora - agenda.DURACION_CITA).order_by('fecha_hora'),
        )
        return contexto


# acción -> (método de Cita, mensaje si sale bien, mensaje si no)
ACCIONES_ESPECIALISTA = {
    'confirmar': ('confirmar', 'Confirmaste la cita con {paciente} del {cuando}.',
                  'Esta cita ya no se puede confirmar: ya pasó o ya no está solicitada.'),
    'rechazar': ('rechazar', 'Rechazaste la solicitud de {paciente} del {cuando}. '
                             'El horario vuelve a estar libre.',
                 'Esta cita ya no se puede rechazar: ya pasó o ya no está solicitada.'),
    'cancelar': ('cancelar', 'Cancelaste la cita con {paciente} del {cuando}. '
                             'El horario vuelve a estar libre.',
                 'Esta cita ya no se puede cancelar.'),
    'completar': ('completar', 'Marcaste como completada la cita con {paciente} del {cuando}.',
                  'Solo se marcan como completadas las citas confirmadas que ya terminaron.'),
}


@require_POST
def responder_cita(request, pk, accion):
    """Botones de la pestaña Citas. Solo POST.

    Cita ajena o acción fuera de la lista: 404. El modelo revisa estado y fecha en una
    transacción.
    """
    if not request.user.is_authenticated:
        return redirect_to_login(reverse('citas_especialista'))
    if not es_especialista(request.user):
        raise PermissionDenied
    if accion not in ACCIONES_ESPECIALISTA:
        raise Http404
    cita = get_object_or_404(Cita.objects.select_related('paciente', 'especialista'),
                             pk=pk, especialista=request.user)
    metodo, texto_bien, texto_no = ACCIONES_ESPECIALISTA[accion]
    # Cambiar el estado y avisar al paciente van juntos
    with transaction.atomic():
        hecho = getattr(cita, metodo)(agenda.ahora_local())
        if hecho:
            notificaciones.cita_respondida(cita, accion)
    if hecho:
        messages.success(request, texto_bien.format(
            paciente=cita.paciente.get_full_name(), cuando=texto_de_cita(cita)))
    else:
        messages.info(request, texto_no)
    return redirect('citas_especialista')


# Reprogramar (RF-08, CU-10): calendario y confirmación para paciente y especialista.
# Las reglas están en usuarios/citas.py.

AVISO_NO_REPROGRAMABLE = 'Esta cita ya no se puede reprogramar: ya pasó o ya no está activa.'
AVISO_MISMO_HORARIO = 'Esa ya es la hora de la cita. Elige otra.'
AVISO_ESPECIALISTA_NO_PUBLICO = ('Este especialista ya no recibe citas. '
                                 'Si lo necesitas, puedes cancelar tu cita.')
AVISO_CODIGO_QUITADO = ('Se quitó el código de descuento {codigo} de la cita: la nueva '
                        'fecha queda fuera de su vigencia.')


class ReprogramarMixin(LoginRequiredMixin):
    """Común a reprogramar del paciente y del especialista.

    La cita se busca entre las del usuario (campo_dueno): la de otra persona da 404.
    """

    por = ''
    campo_dueno = ''
    ruta_lista = ''
    ruta_calendario = ''
    ruta_confirmar = ''

    def tiene_rol(self, usuario):
        raise NotImplementedError

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not self.tiene_rol(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def handle_no_permission(self):
        """Con POST la dirección no sirve para regresar: se usa el calendario."""
        if self.request.method == 'POST':
            return redirect_to_login(reverse(self.ruta_calendario, args=[self.kwargs['pk']]))
        return super().handle_no_permission()

    def cita_del_usuario(self):
        return get_object_or_404(
            Cita.objects.select_related('paciente', 'especialista', 'codigo'),
            pk=self.kwargs['pk'], **{self.campo_dueno: self.request.user})

    def datos_extra(self, cita):
        """Datos extra para la plantilla. None si ya no se puede reprogramar."""
        return {}

    def revisar_cita(self, cita):
        """(datos extra, None) si se puede seguir; (None, redirección con aviso) si no."""
        if not cita.puede_reprogramarse(agenda.ahora_local()):
            messages.info(self.request, AVISO_NO_REPROGRAMABLE)
            return None, redirect(self.ruta_lista)
        extra = self.datos_extra(cita)
        if extra is None:
            messages.info(self.request, AVISO_ESPECIALISTA_NO_PUBLICO)
            return None, redirect(self.ruta_lista)
        return extra, None

    def url_hora(self, cita, fecha, hora):
        """/…/reprogramar/confirmar/?fecha=2026-11-30&hora=09:00"""
        datos = {'fecha': fecha.isoformat(), 'hora': f'{hora:%H:%M}'}
        return (f"{reverse(self.ruta_confirmar, args=[cita.pk])}?"
                f"{urlencode(datos, safe=':')}")


class ReprogramarCalendarioMixin(ReprogramarMixin, TemplateView):
    """Calendario para elegir la hora nueva."""

    def get(self, request, *args, **kwargs):
        cita = self.cita_del_usuario()
        extra, respuesta = self.revisar_cita(cita)
        if respuesta:
            return respuesta
        # La propia cita no tapa horas y su hora actual se ve "Reservada".
        actual = cita.fecha_hora_local
        calendario = armar_calendario(
            cita.especialista, lambda fecha, hora: self.url_hora(cita, fecha, hora),
            sin_contar=cita.pk, hora_propia=(actual.date(), actual.time().replace(tzinfo=None)))
        return self.render_to_response(self.get_context_data(
            cita=cita, calendario=calendario, reprogramar=True,
            tiene_horario=HorarioAtencion.objects.filter(especialista=cita.especialista).exists(),
            url_lista=reverse(self.ruta_lista), **extra))


class ReprogramarConfirmarMixin(ReprogramarMixin, TemplateView):
    """GET muestra "Antes" y "Ahora"; POST reprograma en una transacción.

    La fecha y la hora se revisan las dos veces. Si el código queda fuera de vigencia, el
    GET lo avisa y el POST lo quita.
    """

    template_name = 'usuarios/confirmar_reprogramar.html'
    aviso_paciente_ocupado = ''

    def mensaje_listo(self, cita):
        raise NotImplementedError

    def avisar(self, error, cita):
        """Si la cita ya no se puede, a la lista; si no, al calendario para elegir otra hora."""
        if isinstance(error, CitaNoReprogramable):
            messages.info(self.request, AVISO_NO_REPROGRAMABLE)
            return redirect(self.ruta_lista)
        if isinstance(error, MismoHorario):
            texto = AVISO_MISMO_HORARIO
        elif isinstance(error, PacienteOcupado):
            texto = self.aviso_paciente_ocupado
        elif isinstance(error, LimiteDeCitas):
            texto = str(error)
        else:
            texto = 'Ese horario ya no está disponible, elige otro.'
        messages.error(self.request, texto)
        return redirect(self.ruta_calendario, cita.pk)

    def leer(self, datos):
        return leer_fecha(datos.get('fecha')), leer_hora(datos.get('hora'))

    def get(self, request, *args, **kwargs):
        cita = self.cita_del_usuario()
        extra, respuesta = self.revisar_cita(cita)
        if respuesta:
            return respuesta
        fecha, hora = self.leer(request.GET)
        try:
            if fecha is None or hora is None:
                raise HorarioNoDisponible
            nueva = revisar_reprogramar(cita, fecha, hora, self.por)
        except (CitaNoReprogramable, MismoHorario, HorarioNoDisponible,
                PacienteOcupado, LimiteDeCitas) as error:
            return self.avisar(error, cita)
        return self.render_to_response(self.get_context_data(
            cita=cita, antes=cita.fecha_hora, nueva=nueva,
            por_paciente=self.por == Cita.ReprogramadaPor.PACIENTE,
            codigo_fuera=codigo_fuera_de_vigencia(cita, fecha),
            fecha_iso=fecha.isoformat(), hora_iso=f'{hora:%H:%M}',
            url_confirmar=reverse(self.ruta_confirmar, args=[cita.pk]),
            url_lista=reverse(self.ruta_lista), **extra))

    def post(self, request, *args, **kwargs):
        cita = self.cita_del_usuario()
        _, respuesta = self.revisar_cita(cita)
        if respuesta:
            return respuesta
        fecha, hora = self.leer(request.POST)
        try:
            if fecha is None or hora is None:
                raise HorarioNoDisponible
            cita = reprogramar(cita, fecha, hora, self.por)
        except (CitaNoReprogramable, MismoHorario, HorarioNoDisponible,
                PacienteOcupado, LimiteDeCitas) as error:
            return self.avisar(error, cita)
        messages.success(request, self.mensaje_listo(cita))
        if cita.codigo_quitado:
            messages.info(request, AVISO_CODIGO_QUITADO.format(codigo=cita.codigo_quitado.codigo))
        return redirect(self.ruta_lista)


class ReprogramarPacienteMixin(ReprogramarMixin):
    """Lado del paciente: queda "solicitada" y aplican sus límites."""

    por = Cita.ReprogramadaPor.PACIENTE
    campo_dueno = 'paciente'
    ruta_lista = 'mis_citas'
    ruta_calendario = 'reprogramar_cita'
    ruta_confirmar = 'reprogramar_cita_confirmar'

    def tiene_rol(self, usuario):
        return es_paciente(usuario)

    def datos_extra(self, cita):
        """Perfil público del especialista. None si ya no es público."""
        perfil = perfiles_publicos().filter(usuario=cita.especialista).first()
        return None if perfil is None else {'perfil': perfil}


class ReprogramarCitaView(ReprogramarPacienteMixin, ReprogramarCalendarioMixin):
    """"Agendar cita" del mismo especialista en modo reprogramar."""

    template_name = 'usuarios/agendar_cita.html'


class ReprogramarCitaConfirmarView(ReprogramarPacienteMixin, ReprogramarConfirmarMixin):
    aviso_paciente_ocupado = AVISO_PACIENTE_OCUPADO

    def mensaje_listo(self, cita):
        return (f'Cambiaste tu cita al {texto_de_cita(cita)}. Queda solicitada hasta '
                'que el especialista la confirme.')


class ReprogramarEspecialistaMixin(ReprogramarMixin):
    """Lado del especialista: queda "confirmada"; el paciente no puede quedar con dos citas a la misma hora."""

    por = Cita.ReprogramadaPor.ESPECIALISTA
    campo_dueno = 'especialista'
    ruta_lista = 'citas_especialista'
    ruta_calendario = 'reprogramar_cita_especialista'
    ruta_confirmar = 'reprogramar_cita_especialista_confirmar'

    def tiene_rol(self, usuario):
        return es_especialista(usuario)


class ReprogramarCitaEspecialistaView(ReprogramarEspecialistaMixin, ReprogramarCalendarioMixin):
    template_name = 'usuarios/reprogramar_especialista.html'


class ReprogramarCitaEspecialistaConfirmarView(ReprogramarEspecialistaMixin,
                                               ReprogramarConfirmarMixin):
    aviso_paciente_ocupado = 'El paciente ya tiene otra cita a esa hora. Elige otro horario.'

    def mensaje_listo(self, cita):
        return f'Cambiaste la cita de {cita.paciente.get_full_name()} al {texto_de_cita(cita)}.'


class CambiarContrasenaView(PasswordChangeView):
    """Mantiene la sesión abierta tras el cambio."""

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
        logout(self.request)
        usuario.delete()      # RNF-15
        messages.success(self.request, 'Tu cuenta se eliminó.')
        return redirect('inicio')