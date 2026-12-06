"""Palabras marcadas en el chat: alerta silenciosa para el administrador.

- La lista vive en palabras_marcadas.txt, fuera de static/ y media/, y se relee sola
cuando cambia. Si falta o no se puede leer, no hay alertas y el chat sigue igual.
- Solo lenguaje sexual explícito u ofensivo; nada anatómico, clínico ni de pagos.
- Palabras completas, sin distinguir mayúsculas ni acentos (la eñ sí se distingue).
- No se guarda el texto del mensaje, solo la entrada que coincidió.
- Nunca rompe el chat: un error se anota y el mensaje se guarda igual.
"""
import logging
import re
import unicodedata
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from . import notificaciones
from .models import AlertaChat, Conversacion

logger = logging.getLogger(__name__)

NOMBRE_ARCHIVO = 'palabras_marcadas.txt'
# Una línea gigante no debe frenar el chat
MAX_ENTRADAS = 5000
MAX_LARGO_ENTRADA = 100


def ruta_del_archivo():
    """La carpeta del proyecto, o PALABRAS_MARCADAS_ARCHIVO (pruebas). Nunca viene del usuario."""
    return Path(getattr(settings, 'PALABRAS_MARCADAS_ARCHIVO',
                        Path(settings.BASE_DIR) / NOMBRE_ARCHIVO))


def normalizar(texto):
    """Minúsculas y sin acentos ('PÚTA' -> 'puta'). La eñ se conserva."""
    resultado = []
    for caracter in unicodedata.normalize('NFD', texto.casefold()):
        if unicodedata.combining(caracter):
            if caracter == '̃' and resultado and resultado[-1] == 'n':
                resultado.append(caracter)  # la tilde de la eñ no es un acento
            continue
        resultado.append(caracter)
    return unicodedata.normalize('NFC', ''.join(resultado))


def _palabras(texto):
    return re.findall(r'\w+', normalizar(texto))


class Lista:

    def __init__(self, entradas=()):
        self.entradas = {}
        for entrada in entradas:
            palabras = _palabras(entrada)
            if palabras:
                self.entradas.setdefault(' '.join(palabras), entrada)
        self.patron = None
        if self.entradas:
            # Las más largas primero para que una frase gane sobre una palabra que contiene.
            alternativas = [r'\W+'.join(re.escape(p) for p in frase.split())
                            for frase in sorted(self.entradas, key=len, reverse=True)]
            self.patron = re.compile(r'(?<!\w)(?:' + '|'.join(alternativas) + r')(?!\w)')

    def __bool__(self):
        return bool(self.entradas)

    def buscar(self, texto):
        """La entrada de la lista que aparece en el texto, o None."""
        if self.patron is None:
            return None
        coincidencia = self.patron.search(normalizar(texto))
        if coincidencia is None:
            return None
        return self.entradas.get(' '.join(_palabras(coincidencia.group(0))))


def leer_entradas(texto):
    """Líneas útiles del archivo, sin vacías ni comentarios."""
    entradas = []
    for linea in texto.splitlines():
        linea = linea.strip()
        if linea and not linea.startswith('#'):
            entradas.append(linea[:MAX_LARGO_ENTRADA])
        if len(entradas) >= MAX_ENTRADAS:
            break
    return entradas


_VACIA = Lista()
_cache = {'clave': None, 'lista': _VACIA}


def cargar():
    """La lista vigente; relee el archivo solo si cambió su fecha o tamaño."""
    ruta = ruta_del_archivo()
    try:
        info = ruta.stat()
    except OSError:
        _cache.update(clave=None, lista=_VACIA)
        return _VACIA
    clave = (str(ruta), info.st_mtime_ns, info.st_size)
    if clave == _cache['clave']:
        return _cache['lista']
    try:
        # utf-8-sig: acepta el BOM del Bloc de notas
        lista = Lista(leer_entradas(ruta.read_text(encoding='utf-8-sig')))
    except (OSError, UnicodeDecodeError):
        logger.warning('No se pudo leer %s: se usa una lista vacía.', ruta.name)
        lista = _VACIA
    _cache.update(clave=clave, lista=lista)
    return lista


def buscar(texto):
    """La entrada de la lista que aparece en el texto, o None."""
    return cargar().buscar(texto)


def registrar(mensaje, palabra):
    """Crea la alerta o suma uno a la que está sin revisar. Devuelve (alerta, creada).

    Solo al crear se avisa, para no llenar el panel. select_for_update evita dos alertas.
    """
    with transaction.atomic():
        Conversacion.objects.select_for_update().get(pk=mensaje.conversacion_id)
        alerta = AlertaChat.objects.filter(
            conversacion_id=mensaje.conversacion_id, revisada=False).first()
        if alerta is not None:
            AlertaChat.objects.filter(pk=alerta.pk).update(
                coincidencias=F('coincidencias') + 1, ultima_en=timezone.now())
            alerta.refresh_from_db()
            return alerta, False
        alerta = AlertaChat.objects.create(
            conversacion_id=mensaje.conversacion_id, mensaje=mensaje, palabra=palabra)
        notificaciones.alerta_de_chat(alerta)
        return alerta, True


def revisar_mensaje(mensaje):
    """Lo que llama el chat al guardar un mensaje. Nunca lanza.

    El punto de guardado deja usable la transacción del chat aunque falle la base.
    """
    try:
        palabra = buscar(mensaje.texto)
        if palabra is None:
            return None
        with transaction.atomic():
            alerta, _ = registrar(mensaje, palabra)
        return alerta
    except Exception:
        logger.exception('No se pudo revisar el mensaje %s con las palabras marcadas',
                         getattr(mensaje, 'pk', None))
        return None
