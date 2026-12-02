import time
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.urls import reverse

# Nombre del dato que guardamos en la sesión: la hora (en segundos) de la última petición.
CLAVE_ULTIMA_ACTIVIDAD = 'ultima_actividad'

# Rutas (por su nombre en urls.py) que el navegador consulta SOLO, cada cierto
# tiempo, sin que la persona haga nada. NO renuevan la hora de la sesión: si lo
# hicieran, la sesión nunca vencería con la pestaña abierta.
#   sesion_estado: js/sesion.js pregunta cuánto falta.
#   chat_nuevos:   js/chat.js pregunta si hay mensajes nuevos (cada 1.5 segundos).
# Si agregas otra página que se actualice sola (por ejemplo, el calendario), agrega su ruta aquí.
RUTAS_SIN_RENOVAR = {'sesion_estado', 'chat_nuevos'}


def segundos_restantes(request, ahora=None):
    """Segundos que le quedan a la sesión antes de vencer (0 si ya venció).

    Si todavía no hay hora guardada (recién inició sesión), le queda el tiempo completo.
    """
    ahora = time.time() if ahora is None else ahora
    limite = settings.SESION_INACTIVIDAD_MINUTOS * 60
    ultima = request.session.get(CLAVE_ULTIMA_ACTIVIDAD)
    if not isinstance(ultima, (int, float)):
        return limite
    return max(0, int(limite - (ahora - ultima)))


class SesionInactivaMiddleware:
    """Cierra la sesión tras SESION_INACTIVIDAD_MINUTOS sin actividad (RNF-12).

    Cómo funciona, paso a paso:
    1. Antes de la vista: si el usuario tiene sesión y su última actividad fue hace
       más de N minutos, cerramos su sesión y lo mandamos a "Sesión expirada".
    2. Después de la vista: si sigue con sesión y la respuesta fue correcta
       (código menor a 400), guardamos la hora actual. Así cada petición válida
       renueva el tiempo, y también cuenta el momento en que inicia sesión.
    Los visitantes sin sesión no se ven afectados.
    Debe ir DESPUÉS de AuthenticationMiddleware (necesita request.user).

    Dos rutas especiales las usa js/sesion.js (responden JSON, no páginas):
    - /sesion/estado/: solo PREGUNTA cuánto falta, así que NO renueva la hora
      (si la renovara, la sesión nunca vencería con la pestaña abierta).
    - /sesion/renovar/: el botón "Seguir conectado"; sí renueva.
    El chat también consulta solo (/chat/<n>/nuevos/): tampoco renueva (RUTAS_SIN_RENOVAR).
    En ambas, si la sesión ya venció, se cierra igual, pero en vez de redirigir
    dejamos pasar la petición para que la vista responda {"activa": false}.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        ruta_estado = reverse('sesion_estado')
        rutas_json = (ruta_estado, reverse('sesion_renovar'))

        if request.user.is_authenticated and self.vencida(request):
            logout(request)  # borra la sesión completa
            if request.path not in rutas_json:
                return redirect(self.url_sesion_expirada(request))

        respuesta = self.get_response(request)

        # Solo renueva una petición VÁLIDA: si se rechazó (por ejemplo 403 por falta
        # de token CSRF), no cuenta como actividad. Así otra página no puede
        # mantener viva la sesión mandando peticiones falsas.
        valida = respuesta.status_code < 400
        # resolver_match dice qué ruta de urls.py atendió la petición (Django lo
        # llena al buscar la vista). Si no hubo ruta (404), es None.
        nombre_ruta = getattr(request.resolver_match, 'url_name', None)
        if request.user.is_authenticated and valida and nombre_ruta not in RUTAS_SIN_RENOVAR:
            request.session[CLAVE_ULTIMA_ACTIVIDAD] = time.time()
        return respuesta

    @staticmethod
    def vencida(request):
        """True si pasaron MÁS de N minutos desde la última actividad."""
        ultima = request.session.get(CLAVE_ULTIMA_ACTIVIDAD)
        limite = settings.SESION_INACTIVIDAD_MINUTOS * 60
        return isinstance(ultima, (int, float)) and time.time() - ultima > limite

    @staticmethod
    def url_sesion_expirada(request):
        """/sesion-expirada/?next=<página donde estaba>.

        Solo conservamos la página si era una visita normal (GET): si era un
        formulario (POST), volver a esa dirección no tendría sentido.
        """
        url = reverse('sesion_expirada')
        if request.method == 'GET':
            url += '?' + urlencode({'next': request.get_full_path()})
        return url

# Rutas de la app que el ADMINISTRADOR sí puede abrir (por su nombre en urls.py).
# Todo lo demás lo manda a la portada del panel interno (AdministradorAlPanelMiddleware).
#   entrar:            la vista misma lo manda al panel (y respeta ?next= del panel).
#   salir:             cerrar sesión.
#   sesion_*:          las usa js/sesion.js, también dentro del panel.
#   ver_documento, imagen_incidencia, foto_perfil: las fotos protegidas que el
#                      panel muestra en las solicitudes, incidencias y perfiles.
#   doble_factor_*:    activar y escribir el código del doble factor (doble_factor.py).
RUTAS_PERMITIDAS_ADMIN = {
    'entrar', 'salir', 'sesion_estado', 'sesion_renovar', 'sesion_expirada',
    'ver_documento', 'imagen_incidencia', 'foto_perfil',
    'doble_factor_activar', 'doble_factor_verificar', 'doble_factor_codigos',
}


class AdministradorAlPanelMiddleware:
    """El administrador (Usuario.es_administrador) trabaja SOLO en el panel interno.

    Si abre una página de la app con sesión (/, /mi-cuenta/, el buscador...), lo
    redirige a la portada del panel. Ahí cambia su contraseña y cierra sesión con
    los enlaces del propio panel de Django.
    No afecta a nadie más: pacientes, especialistas, Soporte, Marketing y visitantes
    siguen igual (también un especialista o Soporte con is_staff).
    Debe ir DESPUÉS de AuthenticationMiddleware (necesita request.user).
    Usa process_view: en ese momento Django ya sabe qué ruta se pidió.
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
            return None  # sigue normal
        return redirect('admin:index')

class DobleFactorMiddleware:
    """El panel interno pide el código del doble factor (usuarios/doble_factor.py).

    Solo mira las páginas del panel (namespace 'admin'), menos su login y su logout.
    Si la cuenta es staff o superusuario y en ESTA sesión todavía no escribió su código:
    - sin app de autenticación activada -> /doble-factor/activar/
    - con ella -> /doble-factor/verificar/
    En los dos casos con ?next=<página del panel que pidió>, solo si fue un GET.
    Pacientes, especialistas, Soporte y Marketing no pasan por aquí: no son staff.
    Debe ir DESPUÉS de AuthenticationMiddleware y ANTES de AdministradorAlPanelMiddleware.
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


# Lo que el sitio NO usa: el navegador lo bloquea aunque alguien lograra meter código.
PERMISSIONS_POLICY = ', '.join(f'{funcion}=()' for funcion in (
    'accelerometer', 'autoplay', 'camera', 'display-capture', 'geolocation', 'gyroscope',
    'magnetometer', 'microphone', 'midi', 'payment', 'publickey-credentials-get',
    'screen-wake-lock', 'serial', 'usb', 'xr-spatial-tracking',
))


class EncabezadosSeguridadMiddleware:
    """Encabezados que Django no pone solo.

    - Permissions-Policy: apaga cámara, micrófono, ubicación, pagos, USB... (subir una
      foto con <input type="file"> NO usa el permiso de cámara: abre la galería o la
      cámara del sistema).
    - Server: sin versión. runserver diría "WSGIServer/0.2 CPython/3.x" y waitress
      "waitress": así no se anuncia con qué está hecho el sitio.
    Los demás los pone Django (SecurityMiddleware, XFrameOptionsMiddleware y la CSP),
    con los valores de config/settings.py.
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

    Solo método, ruta (sin lo que va después de "?", que puede traer datos), código,
    IP y número de cuenta. Va casi al principio de MIDDLEWARE para ver también los 413
    de LimiteTamanoPeticionMiddleware y los 400 por un dominio que no está en
    ALLOWED_HOSTS.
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
    """Responde 413 ("demasiado grande") si la petición anuncia más de PETICION_MAX_BYTES.

    Por qué hace falta: Django recibe TODO el archivo (y lo guarda en una carpeta
    temporal) antes de que el formulario revise que pese menos de 5 MB. Alguien podría
    mandar 1 GB una y otra vez para llenar el disco. Aquí solo se mira el encabezado
    Content-Length, sin leer el cuerpo: se corta antes de recibir nada.
    Va arriba en MIDDLEWARE (antes de sesión y CSRF), así que la página 413 se dibuja
    sin sesión, igual que la 500 (views.pagina_de_error).

    En el panel interno también responde 400 si lo que va después de "?" en la dirección
    pasa de CONSULTA_MAX_CARACTERES: la búsqueda del panel de Django no tiene largo
    máximo y parte el texto en palabras (una condición por palabra). El buscador público
    no lo necesita: ya recorta el texto a 100 caracteres y 10 palabras (views.py).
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
    """Máximo LIMITE_PETICIONES_POR_MINUTO peticiones por IP en un minuto (.env, 240).

    Contra quien manda miles de peticiones seguidas para tumbar la app. Al pasarse se
    responde 429 ("Vas demasiado rápido") con Retry-After, sin tocar la base de datos ni
    la sesión: es muy barato. Va DESPUÉS de WhiteNoise y ANTES de la sesión.
    Los archivos estáticos (STATIC_URL: CSS, JS, imágenes, fuentes) NO cuentan: WhiteNoise
    ya los responde antes de llegar aquí, y si alguno llega (por ejemplo, uno que no
    existe), también se deja pasar sin contarlo.
    Se apaga en las pruebas (LIMITE_GENERAL_ACTIVO), salvo las que lo prueban.
    La IP sale de obtener_ip() (con el túnel, la real de Cloudflare).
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


# Dato de la sesión: el último envío del panel (guardar, una acción...) terminó
# en una redirección. Lo usa la página a la que se llega (PanelRecienEnviadoMiddleware).
CLAVE_PANEL_RECIEN_ENVIADO = 'panel_recien_enviado'


class PanelRecienEnviadoMiddleware:
    """Marca la página del panel a la que se llega justo DESPUÉS de guardar o de una
    acción (aprobar, rechazar, ocultar...).

    Cómo funciona:
    1. Un POST del panel que termina en redirección (se guardó bien) deja una nota
       en la sesión.
    2. La siguiente página del panel que se abre (GET) la recoge y la borra:
       request.panel_recien_enviado vale True solo en esa página.
    templates/admin/base_site.html la pasa al botón "Regresar" (data-recien-enviado)
    y js/panel-regresar.js usa entonces el enlace de respaldo por niveles, en vez del
    "atrás" del navegador, que devolvería al formulario recién enviado.
    Si el formulario tiene errores, Django responde 200 (no redirige) y no se anota nada.
    Debe ir DESPUÉS de SessionMiddleware y AuthenticationMiddleware.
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
