import time
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.urls import reverse

# Hora (en segundos) de la última petición.
CLAVE_ULTIMA_ACTIVIDAD = 'ultima_actividad'

# Rutas que el navegador consulta solo. No renuevan la sesión: si lo hicieran, nunca
# vencería con la pestaña abierta. Toda página que se actualice sola va aquí.
RUTAS_SIN_RENOVAR = {'sesion_estado', 'chat_nuevos'}


def segundos_restantes(request, ahora=None):
    """Segundos que le quedan a la sesión (completos si aún no hay hora guardada)."""
    ahora = time.time() if ahora is None else ahora
    limite = settings.SESION_INACTIVIDAD_MINUTOS * 60
    ultima = request.session.get(CLAVE_ULTIMA_ACTIVIDAD)
    if not isinstance(ultima, (int, float)):
        return limite
    return max(0, int(limite - (ahora - ultima)))


class SesionInactivaMiddleware:
    """Cierra la sesión tras SESION_INACTIVIDAD_MINUTOS sin actividad (RNF-12).

    Solo una respuesta válida (< 400) renueva la hora. Las rutas de RUTAS_SIN_RENOVAR no
    renuevan; si la sesión ya venció en ellas, se deja pasar para que respondan {"activa": false}.
    Va después de AuthenticationMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        ruta_estado = reverse('sesion_estado')
        rutas_json = (ruta_estado, reverse('sesion_renovar'))

        if request.user.is_authenticated and self.vencida(request):
            logout(request)
            if request.path not in rutas_json:
                return redirect(self.url_sesion_expirada(request))

        respuesta = self.get_response(request)

        # Una petición rechazada (por ejemplo, 403 sin CSRF) no cuenta como actividad: otra
        # página no puede mantener viva la sesión con peticiones falsas.
        valida = respuesta.status_code < 400
        # None si no hubo ruta (404).
        nombre_ruta = getattr(request.resolver_match, 'url_name', None)
        if request.user.is_authenticated and valida and nombre_ruta not in RUTAS_SIN_RENOVAR:
            request.session[CLAVE_ULTIMA_ACTIVIDAD] = time.time()
        return respuesta

    @staticmethod
    def vencida(request):
        """True si pasaron más de N minutos desde la última actividad."""
        ultima = request.session.get(CLAVE_ULTIMA_ACTIVIDAD)
        limite = settings.SESION_INACTIVIDAD_MINUTOS * 60
        return isinstance(ultima, (int, float)) and time.time() - ultima > limite

    @staticmethod
    def url_sesion_expirada(request):
        """/sesion-expirada/?next=<página>. Solo se conserva la página si era un GET."""
        url = reverse('sesion_expirada')
        if request.method == 'GET':
            url += '?' + urlencode({'next': request.get_full_path()})
        return url

# Rutas de la app que el administrador sí puede abrir; lo demás lo manda al panel.
# Incluye las fotos protegidas que muestra el panel y el doble factor.
RUTAS_PERMITIDAS_ADMIN = {
    'entrar', 'salir', 'sesion_estado', 'sesion_renovar', 'sesion_expirada',
    'ver_documento', 'imagen_incidencia', 'foto_perfil',
    'doble_factor_activar', 'doble_factor_verificar', 'doble_factor_codigos',
}


class AdministradorAlPanelMiddleware:
    """El administrador trabaja solo en el panel: las páginas de la app lo regresan ahí.

    No afecta a especialistas, Soporte o Marketing con is_staff. Va después de
    AuthenticationMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, vista, args, kwargs):
        usuario = getattr(request, 'user', None)
        if not (usuario and usuario.is_authenticated and usuario.es_administrador):
            return None
        ruta = request.resolver_match
        if ruta.namespace == 'admin' or ruta.url_name in RUTAS_PERMITIDAS_ADMIN:
            return None
        return redirect('admin:index')

class DobleFactorMiddleware:
    """Pide el código del doble factor en las páginas del panel (usuarios/doble_factor.py).

    Va después de AuthenticationMiddleware y antes de AdministradorAlPanelMiddleware.
    """

    RUTAS_LIBRES = {'login', 'logout'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, vista, args, kwargs):
        from . import doble_factor  # aquí: doble_factor importa los modelos
        ruta = request.resolver_match
        if ruta is None or ruta.namespace != 'admin' or ruta.url_name in self.RUTAS_LIBRES:
            return None
        if doble_factor.verificado(request):
            return None
        destino = ('doble_factor_verificar' if doble_factor.tiene_doble_factor(request.user)
                   else 'doble_factor_activar')
        url = reverse(destino)
        if request.method == 'GET':
            url += '?' + urlencode({'next': request.get_full_path()})
        return redirect(url)


# El navegador lo bloquea aunque alguien lograra meter código.
PERMISSIONS_POLICY = ', '.join(f'{funcion}=()' for funcion in (
    'accelerometer', 'autoplay', 'camera', 'display-capture', 'geolocation', 'gyroscope',
    'magnetometer', 'microphone', 'midi', 'payment', 'publickey-credentials-get',
    'screen-wake-lock', 'serial', 'usb', 'xr-spatial-tracking',
))


class EncabezadosSeguridadMiddleware:
    """Permissions-Policy y Server sin versión (lo demás lo pone Django).

    El <input type="file"> no necesita el permiso de cámara. Sin versión en Server para no
    anunciar con qué está hecho el sitio.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        respuesta = self.get_response(request)
        respuesta.headers.setdefault('Permissions-Policy', PERMISSIONS_POLICY)
        respuesta.headers['Server'] = settings.NOMBRE_APP
        return respuesta


class RegistroSeguridadMiddleware:
    """Anota en el registro de seguridad las respuestas 400, 403, 413 y 429.

    Sin lo que va después de "?", que puede traer datos personales.
    """

    CODIGOS = {400: 'peticion_invalida', 403: 'prohibido', 413: 'peticion_enorme',
               429: 'demasiados_intentos'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        respuesta = self.get_response(request)
        evento = self.CODIGOS.get(respuesta.status_code)
        if evento:
            from .registro_seguridad import registrar
            registrar(f'http_{respuesta.status_code}', request=request, tipo=evento,
                      metodo=request.method, ruta=request.path)
        return respuesta


class LimiteTamanoPeticionMiddleware:
    """413 si la petición anuncia más de PETICION_MAX_BYTES, sin leer el cuerpo.

    Django guarda todo el archivo en disco antes de que el formulario lo revise; así nadie
    llena el disco mandando 1 GB. En el panel también da 400 si la consulta pasa de
    CONSULTA_MAX_CARACTERES, porque su búsqueda no tiene largo máximo.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from .views import pagina_de_error  # aquí: views importa este archivo
        try:
            largo = int(request.META.get('CONTENT_LENGTH') or 0)
        except ValueError:
            largo = 0  # un valor raro lo rechaza Django más adelante
        if largo > settings.PETICION_MAX_BYTES:
            return pagina_de_error('413.html', 413)
        if (len(request.META.get('QUERY_STRING', '')) > settings.CONSULTA_MAX_CARACTERES
                and request.path.startswith(reverse('admin:index'))):
            return pagina_de_error('400.html', 400)
        return self.get_response(request)


class LimiteGeneralMiddleware:
    """Máximo LIMITE_PETICIONES_POR_MINUTO por IP; al pasarse responde 429 con Retry-After.

    Muy barato: no toca la base ni la sesión. Los estáticos no cuentan. Se apaga en pruebas.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.prefijo_estaticos = '/' + settings.STATIC_URL.lstrip('/')

    def __call__(self, request):
        if (getattr(settings, 'LIMITE_GENERAL_ACTIVO', False)
                and not request.path.startswith(self.prefijo_estaticos)):
            from . import limites
            if limites.supero_el_limite(request, 'general', settings.LIMITE_PETICIONES_POR_MINUTO,
                                        limites.MINUTO):
                from .views import pagina_de_error
                respuesta = pagina_de_error('429.html', 429)
                respuesta['Retry-After'] = str(limites.MINUTO)
                return respuesta
        return self.get_response(request)


# El último POST del panel terminó en redirección (se guardó bien).
CLAVE_PANEL_RECIEN_ENVIADO = 'panel_recien_enviado'


class PanelRecienEnviadoMiddleware:
    """Marca la página del panel que llega justo después de guardar.

    Así "Regresar" (js/panel-regresar.js) usa el enlace por niveles en vez del "atrás" del
    navegador, que volvería al formulario recién enviado. Va después de SessionMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        en_panel = request.path.startswith(reverse('admin:index'))
        request.panel_recien_enviado = False
        if en_panel and request.method == 'GET':
            request.panel_recien_enviado = bool(
                request.session.pop(CLAVE_PANEL_RECIEN_ENVIADO, False))

        respuesta = self.get_response(request)

        if (en_panel and request.method == 'POST' and 300 <= respuesta.status_code < 400
                and request.user.is_authenticated):
            request.session[CLAVE_PANEL_RECIEN_ENVIADO] = True
        return respuesta
