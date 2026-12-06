"""Enviar correos sin que la página se caiga.

En otro hilo, para que la respuesta tarde lo mismo exista o no la cuenta (el tiempo no
revela qué correos están registrados). Si falla se anota en el registro de seguridad solo
el tipo y el nombre del error: nunca la dirección, el asunto ni el contenido.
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
    except Exception as error:
        _registrar_falla(tipo, error)
        return
    if getattr(settings, 'CORREO_EN_SEGUNDO_PLANO', False):
        # daemon: al apagar el servidor no se espera a este hilo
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
    # Solo el nombre de la clase: el texto del error podría traer la dirección.
    registrar('correo_fallido', logging.ERROR, tipo=tipo, error=type(error).__name__)


def protocolo_y_dominio():
    """Esquema y dominio de SITIO_URL.

    Los enlaces usan esto y no el encabezado Host, para que un Host falso no los cambie.
    """
    partes = urlsplit(settings.SITIO_URL)
    return (partes.scheme or 'http'), partes.netloc
