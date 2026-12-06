"""Guardado de documentos de verificación, fotos e imágenes privadas.

- Carpeta privada (DOCUMENTOS_PRIVADOS_ROOT), sin URL directa: almacen.url() falla a
propósito y solo se ven por vistas que revisan permisos.
- Nombre aleatorio (uuid4), nunca el que mandó la persona.
- Título, cédula (RNF-04), imágenes de incidencias y evidencia de reportes se cifran con
Fernet (AlmacenCifrado) y solo se descifran en memoria al mostrarlos. Las fotos de
perfil no se cifran porque son públicas.
- Sin DOCUMENTOS_CLAVE se lanza ClaveDocumentosFaltante: nunca se guarda sin cifrar.
- Cambio de clave: DOCUMENTOS_CLAVE_ANTERIOR + rotar_clave_documentos
(docs/seguridad/rotar-clave.md).
"""
import io
import logging
import uuid
import warnings

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from PIL import Image, ImageOps, UnidentifiedImageError

# Lo que Pillow detecta por el contenido, no por la extensión.
FORMATOS = {'JPEG': 'jpg', 'PNG': 'png'}
# Más que esto es sospechoso (bomba de descompresión). Se revisa con el encabezado,
# antes de descomprimir.
MAX_PIXELES = 50_000_000
# Una imagen de 1 x 50 000 000 también es una trampa.
MAX_LADO = 10_000
MIN_LADO = 16
# Las fotos más grandes se reducen; una cédula se lee bien a 3000 px.
LADO_GUARDADO = 3000

# Segunda red: Pillow lanza DecompressionBombError a partir del doble de esto.
Image.MAX_IMAGE_PIXELS = MAX_PIXELES


class AlmacenDocumentos(FileSystemStorage):
    """Almacén de Django en la carpeta privada.

    La carpeta se lee de settings cada vez para que las pruebas usen override_settings.
    """

    @property
    def base_location(self):
        return str(settings.DOCUMENTOS_PRIVADOS_ROOT)

    @property
    def location(self):
        return str(settings.DOCUMENTOS_PRIVADOS_ROOT)

    def url(self, name):
        raise NotImplementedError(
            'Los documentos no tienen URL pública: usa la vista ver_documento.')


almacen_documentos = AlmacenDocumentos()


# Cifrado de los documentos de verificación (RNF-04)

# Todo texto Fernet empieza así; un JPG o PNG nunca. Así se sabe si ya está cifrado.
PREFIJO_CIFRADO = b'gAAAA'

COMANDO_PARA_GENERAR_CLAVE = (
    'python -c "from cryptography.fernet import Fernet; '
    'print(Fernet.generate_key().decode())"')


class ClaveDocumentosFaltante(ImproperlyConfigured):
    """No hay una clave válida para cifrar o descifrar los documentos."""


class DocumentoNoDescifrable(Exception):
    """El archivo está cifrado pero esta clave no lo abre (clave equivocada o archivo dañado)."""


def _fernet_de(nombre_ajuste):
    """Fernet de una clave del .env; None si está vacía, ClaveDocumentosFaltante si es inválida."""
    clave = (getattr(settings, nombre_ajuste, '') or '').strip()
    if not clave:
        return None
    try:
        return Fernet(clave.encode())
    except (ValueError, TypeError):
        raise ClaveDocumentosFaltante(
            f'{nombre_ajuste} del archivo .env no es una clave válida (deben ser 44 '
            f'caracteres generados por Fernet). Genera una con: {COMANDO_PARA_GENERAR_CLAVE}')


def fernet_nuevo():
    """Solo la clave actual (DOCUMENTOS_CLAVE). Error claro si falta o es inválida."""
    fernet = _fernet_de('DOCUMENTOS_CLAVE')
    if fernet is None:
        raise ClaveDocumentosFaltante(
            'Falta DOCUMENTOS_CLAVE en el archivo .env: sin ella no se pueden guardar ni '
            'abrir las fotos del título y la cédula (nunca se guardan sin cifrar). '
            f'Genera una con: {COMANDO_PARA_GENERAR_CLAVE}')
    return fernet


def fernet_anterior():
    """Solo la clave vieja (DOCUMENTOS_CLAVE_ANTERIOR), o None si no hay."""
    return _fernet_de('DOCUMENTOS_CLAVE_ANTERIOR')


def obtener_fernet():
    """Fernet con el que trabaja la app.

    Mientras se rota la clave es un MultiFernet: cifra con la nueva y descifra probando la
    nueva y luego la anterior, para seguir mostrando todo mientras corre rotar_clave_documentos.
    """
    nuevo = fernet_nuevo()
    anterior = fernet_anterior()
    if anterior is None:
        return nuevo
    return MultiFernet([nuevo, anterior])


def esta_cifrado(datos):
    """True si estos bytes son un texto cifrado con Fernet (y no una foto)."""
    return datos.startswith(PREFIJO_CIFRADO)


def cifrar(datos):
    return obtener_fernet().encrypt(datos)


def descifrar(datos):
    """Los bytes originales. DocumentoNoDescifrable si la clave no corresponde."""
    try:
        return obtener_fernet().decrypt(datos)
    except InvalidToken:
        raise DocumentoNoDescifrable(
            'No se pudo descifrar el documento: ni DOCUMENTOS_CLAVE ni '
            'DOCUMENTOS_CLAVE_ANTERIOR (si la hay) son la clave con la que se cifró, o el '
            'archivo está dañado.')


class AlmacenCifrado(AlmacenDocumentos):
    """Carpeta privada donde cada archivo se guarda cifrado con Fernet.

    Guardar revisa la clave antes de escribir nada. Abrir descifra en memoria: nada
    descifrado toca el disco. Un archivo viejo sin cifrar se entrega tal cual hasta que se
    corra cifrar_documentos.
    """

    def _save(self, name, content):
        fernet = obtener_fernet()  # antes de escribir nada
        if hasattr(content, 'seek'):
            content.seek(0)
        datos = b''.join(content.chunks())
        return super()._save(name, ContentFile(fernet.encrypt(datos)))

    def _open(self, name, mode='rb'):
        if mode != 'rb':
            raise ValueError('Los documentos cifrados solo se abren para leer (modo "rb").')
        with super()._open(name, 'rb') as archivo:
            datos = archivo.read()
        if esta_cifrado(datos):
            try:
                datos = descifrar(datos)
            except DocumentoNoDescifrable:
                from .registro_seguridad import registrar  # evita importar en círculo
                registrar('error_descifrar', logging.ERROR, archivo=name)
                raise
        return ContentFile(datos)


almacen_cifrado = AlmacenCifrado()


def ruta_documento(instancia, nombre_original):
    """Nombre aleatorio en verificacion/; se ignora el nombre que mandó la persona."""
    extension = 'png' if nombre_original.lower().endswith('.png') else 'jpg'
    return f'verificacion/{uuid.uuid4().hex}.{extension}'


def ruta_foto(instancia, nombre_original):
    """Nombre aleatorio en fotos/ (carpeta privada, servida por la vista foto_perfil)."""
    extension = 'png' if nombre_original.lower().endswith('.png') else 'jpg'
    return f'fotos/{uuid.uuid4().hex}.{extension}'


def ruta_incidencia(instancia, nombre_original):
    """Nombre aleatorio en incidencias/ (carpeta privada y cifrada)."""
    extension = 'png' if nombre_original.lower().endswith('.png') else 'jpg'
    return f'incidencias/{uuid.uuid4().hex}.{extension}'


def limpiar_imagen(archivo, max_lado=None):
    """Revisa que sea un JPG o PNG real y lo vuelve a guardar limpio.

    - Máximo DOCUMENTO_MAX_BYTES.
    - Pillow lo identifica por su contenido: no se confía en la extensión ni en el navegador.
    - Medidas leídas del encabezado antes de descomprimir (bombas de descompresión).
    - Se dibuja en una imagen nueva: sin EXIF (GPS, celular), perfiles ni bytes extra
    pegados al final (un ZIP o script escondido).
    max_lado: reduce la foto; si no se da, se usa LADO_GUARDADO.
    """
    if archivo.size > settings.DOCUMENTO_MAX_BYTES:
        raise ValidationError('La imagen pesa más de 5 MB. Sube una foto más ligera.')

    lado = max_lado or LADO_GUARDADO
    try:
        with warnings.catch_warnings():
            # El aviso de bomba de descompresión se vuelve error para que lo atrape el except.
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            return _limpiar(archivo, lado)
    except ValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning,
            OSError, ValueError, SyntaxError, MemoryError):
        raise ValidationError('El archivo no es una imagen JPG o PNG válida.')


def _limpiar(archivo, lado):
    """Pasos 2 a 5 de limpiar_imagen(). Los errores de Pillow los atrapa ella."""
    archivo.seek(0)
    with Image.open(archivo) as imagen:
        formato = imagen.format
        if formato not in FORMATOS:
            raise ValidationError('Solo se aceptan fotos JPG o PNG.')
        revisar_medidas(*imagen.size)
        imagen.verify()

    # verify() deja la imagen inservible: hay que abrirla otra vez.
    archivo.seek(0)
    with Image.open(archivo) as imagen:
        if formato == 'JPEG':
            # Lee el JPG ya reducido para gastar menos memoria al descomprimir.
            imagen.draft('RGB', (lado, lado))
        imagen.load()
        # La orientación vive en el EXIF que se va a quitar: primero se gira.
        imagen = ImageOps.exif_transpose(imagen)
        imagen.thumbnail((lado, lado))
        if formato == 'JPEG':
            modo = 'RGB'
        else:
            modo = 'RGBA' if imagen.mode in ('RGBA', 'LA', 'P', 'PA') else 'RGB'
        convertida = imagen.convert(modo)
        limpia = Image.new(modo, convertida.size)
        limpia.paste(convertida)
        salida = io.BytesIO()
        # Sin exif= ni info: el archivo nuevo sale sin metadatos.
        if formato == 'JPEG':
            limpia.save(salida, 'JPEG', quality=90)
        else:
            limpia.save(salida, 'PNG', optimize=True)

    return ContentFile(salida.getvalue(), name=f'documento.{FORMATOS[formato]}')


def revisar_medidas(ancho, alto):
    """ValidationError si las medidas del encabezado son demasiado grandes o chicas."""
    if ancho * alto > MAX_PIXELES or ancho > MAX_LADO or alto > MAX_LADO:
        raise ValidationError('La imagen es demasiado grande. Sube una foto más pequeña.')
    if ancho < MIN_LADO or alto < MIN_LADO:
        raise ValidationError('La imagen es demasiado pequeña. Sube una foto más clara.')


def borrar_archivo(archivo):
    """Borra un archivo del disco si existe."""
    if archivo and archivo.name:
        archivo.storage.delete(archivo.name)
