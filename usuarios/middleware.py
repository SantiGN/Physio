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
#   chat_nuevos:   js/chat.js pregunta si hay mensajes nuevos (cada 5 segundos).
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
