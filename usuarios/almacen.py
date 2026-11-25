"""Dónde y cómo se guardan los documentos de verificación (título y cédula).

Son datos sensibles, así que:
- Se guardan en settings.DOCUMENTOS_PRIVADOS_ROOT, una carpeta que NO es pública
  (no está en static/ ni tiene MEDIA_URL) y que está en .gitignore.
- No tienen URL directa: almacen.url() da error a propósito. Para verlos hay que
  pasar por la vista ver_documento, que revisa quién los pide.
- El nombre del archivo es aleatorio (uuid4), nunca el que mandó la persona.
"""
import io
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from PIL import Image, ImageOps, UnidentifiedImageError

# Formatos que aceptamos (lo que Pillow detecta al leer el archivo, no la extensión)
FORMATOS = {'JPEG': 'jpg', 'PNG': 'png'}
# Fotos de celular rondan los 12-50 megapíxeles; más que esto es sospechoso
# (una "bomba de descompresión": archivo chico que ocupa gigas al abrirlo).
MAX_PIXELES = 60_000_000


class AlmacenDocumentos(FileSystemStorage):
    """Como el almacén normal de Django, pero en la carpeta privada.

    La carpeta se lee de settings cada vez (y no una sola vez al arrancar):
    así las pruebas pueden usar una carpeta temporal con override_settings.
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


def ruta_documento(instancia, nombre_original):
    """Nombre aleatorio dentro de verificacion/. Ignora el nombre que mandó la persona.

    Solo conservamos la extensión, que ya pusimos nosotros en limpiar_imagen().
    """
    extension = 'png' if nombre_original.lower().endswith('.png') else 'jpg'
    return f'verificacion/{uuid.uuid4().hex}.{extension}'


def ruta_foto(instancia, nombre_original):
    """Nombre aleatorio dentro de fotos/ (foto de perfil del especialista).

    Igual que ruta_documento: ignora el nombre que mandó la persona y deja la
    foto en la carpeta PRIVADA. Se sirve con la vista foto_perfil, que revisa permisos.
    """
    extension = 'png' if nombre_original.lower().endswith('.png') else 'jpg'
    return f'fotos/{uuid.uuid4().hex}.{extension}'


def ruta_incidencia(instancia, nombre_original):
    """Nombre aleatorio dentro de incidencias/ (imágenes de un reporte de Ayuda).

    Igual que ruta_documento: carpeta PRIVADA y nombre aleatorio. Solo las ven
    Soporte y el administrador con la vista imagen_incidencia.
    """
    extension = 'png' if nombre_original.lower().endswith('.png') else 'jpg'
    return f'incidencias/{uuid.uuid4().hex}.{extension}'


def limpiar_imagen(archivo, max_lado=None):
    """Revisa que el archivo sea una foto JPG o PNG real y la vuelve a guardar.

    max_lado (opcional): si la foto es más grande, se reduce para que ningún lado
    pase de esos píxeles (las fotos de perfil no necesitan ser enormes).

    Pasos:
    1. Tamaño: máximo DOCUMENTO_MAX_BYTES (5 MB).
    2. Pillow la abre: si no es imagen, o es otro formato (GIF, PDF...), error.
       No confiamos en la extensión ni en el tipo que dice el navegador.
    3. Se "redibuja" en un archivo nuevo. Así se quitan los metadatos (EXIF:
       ubicación GPS, modelo del celular...) y cualquier cosa escondida.
    Devuelve un archivo nuevo (ContentFile) listo para guardar.
    """
    if archivo.size > settings.DOCUMENTO_MAX_BYTES:
        raise ValidationError('La imagen pesa más de 5 MB. Sube una foto más ligera.')

    try:
        archivo.seek(0)
        with Image.open(archivo) as imagen:
            formato = imagen.format
            if formato not in FORMATOS:
                raise ValidationError('Solo se aceptan fotos JPG o PNG.')
            ancho, alto = imagen.size
            if ancho * alto > MAX_PIXELES:
                raise ValidationError('La imagen es demasiado grande. Sube una foto más pequeña.')
            imagen.verify()  # revisa que el archivo no esté dañado

        # verify() deja la imagen inservible: hay que abrirla otra vez para dibujarla
        archivo.seek(0)
        with Image.open(archivo) as imagen:
            imagen.load()
            # La orientación del celular vive en el EXIF que vamos a quitar:
            # primero giramos la imagen para que no quede de lado.
            imagen = ImageOps.exif_transpose(imagen)
            if max_lado:
                imagen.thumbnail((max_lado, max_lado))  # solo reduce, nunca agranda
            salida = io.BytesIO()
            if formato == 'JPEG':
                imagen.convert('RGB').save(salida, 'JPEG', quality=90)
            else:
                modo = 'RGBA' if imagen.mode in ('RGBA', 'LA', 'P') else 'RGB'
                imagen.convert(modo).save(salida, 'PNG', optimize=True)
    except ValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError,
            SyntaxError):
        # Pillow no la pudo leer: no es imagen o está dañada
        raise ValidationError('El archivo no es una imagen JPG o PNG válida.')

    # Al guardar no pasamos exif= ni info: el archivo nuevo sale sin metadatos.
    # El nombre aleatorio final lo pone ruta_documento().
    return ContentFile(salida.getvalue(), name=f'documento.{FORMATOS[formato]}')


def borrar_archivo(archivo):
    """Borra un archivo del disco si existe (no falla si ya no está)."""
    if archivo and archivo.name:
        archivo.storage.delete(archivo.name)
