"""Enviar correos sin que la página se caiga.

enviar_correo() arma el correo (texto y, si se da, HTML) y lo manda:
- En otro hilo (CORREO_EN_SEGUNDO_PLANO, encendido fuera de las pruebas): la página
  responde enseguida, tarde lo que tarde Gmail. Así, en "Restablecer contraseña" y
  "Olvidé mi usuario" la respuesta tarda lo mismo exista o no la cuenta, y nadie puede
  adivinar por el tiempo qué correos están registrados.
- Si el envío falla (sin internet, contraseña de aplicación equivocada, Gmail no
  responde), NO se lanza el error: se anota "correo_fallido" en el registro de
  seguridad con el tipo de correo y el nombre del error. Nunca la dirección, el
  asunto, el contenido ni la contraseña.

El correo se arma ANTES de crear el hilo: el hilo solo habla con el servidor de correo
y no toca la base de datos.
"""
import logging
import threading
from urllib.parse import urlsplit

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from .registro_seguridad import registrar


def enviar_correo(asunto, texto, para, html=None, tipo='correo'):
    """Manda un correo a `para`. Nunca lanza errores. tipo: palabra corta para el registro."""
    try:
        mensaje = EmailMultiAlternatives(subject=asunto, body=texto, to=[para])
        if html:
            mensaje.attach_alternative(html, 'text/html')
    except Exception as error:  # por ejemplo, un asunto con salto de línea
        _registrar_falla(tipo, error)
        return
    if getattr(settings, 'CORREO_EN_SEGUNDO_PLANO', False):
        # daemon: si se apaga el servidor, no se queda esperando a este hilo
        threading.Thread(target=_mandar, args=(mensaje, tipo), daemon=True,
                         name=f'correo-{tipo}').start()
    else:
        _mandar(mensaje, tipo)


def _mandar(mensaje, tipo):
    try:
        mensaje.send()
    except Exception as error:
        _registrar_falla(tipo, error)


def _registrar_falla(tipo, error):
    # Solo el nombre de la clase del error (SMTPAuthenticationError, TimeoutError...):
    # el texto del error podría traer la dirección o datos del servidor.
    registrar('correo_fallido', logging.ERROR, tipo=tipo, error=type(error).__name__)


def protocolo_y_dominio():
    """('https', 'algo.trycloudflare.com') o ('http', '127.0.0.1:8000'), de SITIO_URL.

    Los enlaces de los correos usan esto y NO el encabezado Host de la petición:
    aunque alguien mande un Host falso, el enlace siempre apunta a Physio.
    """
    partes = urlsplit(settings.SITIO_URL)
    return (partes.scheme or 'http'), partes.netloc
