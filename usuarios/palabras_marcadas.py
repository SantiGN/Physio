"""Palabras marcadas en el chat: alerta SILENCIOSA para el administrador.

Cuando alguien envía un mensaje de chat, si contiene una palabra o frase de la lista
(palabras_marcadas.txt, en la carpeta del proyecto), se crea una alerta para el
Administrador. El mensaje se envía normal y ningún usuario ve la marca.

La lista
- Vive en palabras_marcadas.txt (UTF-8), FUERA de static/ y media/ (nunca se sirve).
- Una palabra o frase por línea. Las líneas vacías y las que empiezan con # se ignoran.
- Se vuelve a leer sola cuando el archivo cambia (fecha y tamaño): se edita SIN tocar
  código ni reiniciar el servidor.
- Si el archivo falta, está vacío o no se puede leer, no hay alertas y el chat sigue igual.
- Solo lenguaje sexual explícito u ofensivo. Nada de términos anatómicos o clínicos ni de pagos
  (un paciente habla de su cuerpo y de precios con su especialista).

Cómo se compara
- Palabras COMPLETAS: "puta" no coincide con "computadora". Una frase coincide si sus
  palabras aparecen juntas y en ese orden (los espacios de más no importan).
- Sin distinguir mayúsculas ni acentos ("PÚTA" = "puta"). La eñ sí se distingue de la n.

Alertas (modelo AlertaChat)
- NO se guarda el texto del mensaje: solo la entrada de la lista que coincidió.
- UNA alerta sin revisar por conversación: si llegan más mensajes marcados, solo sube el
  contador y no se repite el aviso del panel. Al marcarla como revisada, el siguiente
  mensaje marcado crea otra.
- Lo llama chat._guardar dentro de la transacción del mensaje. Nunca debe romper el chat:
  cualquier error se anota en el registro y el mensaje se guarda igual.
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
# Tope de entradas y de largo de cada una (una línea gigante no debe frenar el chat)
MAX_ENTRADAS = 5000
MAX_LARGO_ENTRADA = 100


def ruta_del_archivo():
    """La carpeta del proyecto, salvo que settings.PALABRAS_MARCADAS_ARCHIVO diga otra
    (lo usan las pruebas). Nunca viene de un formulario ni de la dirección."""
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
    """Las entradas ya leídas y el patrón que las busca todas a la vez."""

    def __init__(self, entradas=()):
        # frase normalizada (palabras separadas por un espacio) -> entrada como se escribió
        self.entradas = {}
        for entrada in entradas:
            palabras = _palabras(entrada)
            if palabras:
                self.entradas.setdefault(' '.join(palabras), entrada)
        self.patron = None
        if self.entradas:
            # Las más largas primero: así una frase gana sobre una palabra suelta que contiene.
            # (?<!\w) y (?!\w): palabra completa. \W+ entre palabras: cualquier separador.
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
    """Las líneas útiles del archivo: sin vacías ni comentarios (#), sin espacios a los lados."""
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
    """La lista vigente. Vuelve a leer el archivo solo si cambió (fecha o tamaño).

    Archivo que falta o no se puede leer: lista vacía (el chat sigue funcionando).
    """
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
        # utf-8-sig: también acepta el archivo guardado con BOM (el Bloc de notas de Windows)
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
    """Crea la alerta de la conversación o, si ya hay una sin revisar, suma uno.

    Devuelve (alerta, creada). Solo cuando se CREA se avisa a los administradores:
    así una conversación sin revisar no llena el panel de avisos repetidos.
    Aparta la conversación (select_for_update): dos mensajes marcados a la vez no
    crean dos alertas.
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
    """Lo que llama el chat al guardar un mensaje. Devuelve la alerta o None.

    NUNCA lanza: un error aquí (archivo raro, base de datos) se anota y el mensaje, que
    ya se guardó, sigue su camino. El punto de guardado (atomic) deja usable la
    transacción del chat aunque falle la base de datos.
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
