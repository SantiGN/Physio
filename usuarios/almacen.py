"""Dónde y cómo se guardan los documentos de verificación (título y cédula).

Son datos sensibles, así que:
- Se guardan en settings.DOCUMENTOS_PRIVADOS_ROOT, una carpeta que NO es pública
  (no está en static/ ni tiene MEDIA_URL) y que está en .gitignore.
- No tienen URL directa: almacen.url() da error a propósito. Para verlos hay que
  pasar por la vista ver_documento, que revisa quién los pide.
- El nombre del archivo es aleatorio (uuid4), nunca el que mandó la persona.

Las fotos del título y la cédula (RNF-04) y las imágenes de las incidencias de Ayuda y de
la evidencia de los reportes de usuario, además, se guardan CIFRADAS en el disco con
Fernet (librería cryptography): AlmacenCifrado. Quien copie la carpeta privada, o un
respaldo de ella, sin la clave solo obtiene bytes ilegibles. Se descifran únicamente al
mostrarlas, y eso solo pasa en las vistas ver_documento e imagen_incidencia, que ya
revisan permisos. Las fotos de perfil NO se cifran: son públicas en el perfil.
La clave es DOCUMENTOS_CLAVE en el .env. Si falta, guardar o abrir un documento da un
error claro (ClaveDocumentosFaltante): NUNCA se guarda sin cifrar.
Para CAMBIAR la clave: DOCUMENTOS_CLAVE_ANTERIOR (la vieja) + DOCUMENTOS_CLAVE (la nueva)
y `python manage.py rotar_clave_documentos` (ver obtener_fernet y docs/seguridad/rotar-clave.md).
Si un archivo no se puede descifrar, queda anotado en el registro de seguridad
(usuarios/registro_seguridad.py) con su nombre aleatorio, nunca con su contenido.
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

# Formatos que aceptamos (lo que Pillow detecta al leer el archivo, no la extensión)
FORMATOS = {'JPEG': 'jpg', 'PNG': 'png'}
# Fotos de celular rondan los 12-50 megapíxeles; más que esto es sospechoso
# (una "bomba de descompresión": archivo chico que ocupa gigas al abrirlo).
# Se revisa con el ENCABEZADO del archivo, antes de descomprimir nada.
MAX_PIXELES = 50_000_000
# Ningún lado puede medir más que esto (una imagen de 1 x 50 000 000 también es una trampa)
MAX_LADO = 10_000
# Ni menos que esto: una "imagen" de 1 x 1 no es una foto de un documento
MIN_LADO = 16
# Lo más grande que se GUARDA: si la foto mide más, se reduce (se lee bien una cédula a
# 3000 px y el archivo ocupa mucho menos). La foto de perfil usa su propio max_lado.
LADO_GUARDADO = 3000

# Segunda red de Pillow: si algo se saltara la revisión de arriba, Pillow lanza
# DecompressionBombError a partir del doble de este número (y aquí la atrapamos).
Image.MAX_IMAGE_PIXELS = MAX_PIXELES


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


# ===== Cifrado de los documentos de verificación (RNF-04) =====

# Todo texto cifrado con Fernet empieza con estos caracteres (versión 0x80 en base64).
# Una foto JPG (empieza con 0xFF 0xD8) o PNG (0x89 "PNG") nunca empieza así, y por eso
# se puede saber si un archivo ya está cifrado sin intentar abrirlo como imagen.
PREFIJO_CIFRADO = b'gAAAA'

COMANDO_PARA_GENERAR_CLAVE = (
    'python -c "from cryptography.fernet import Fernet; '
    'print(Fernet.generate_key().decode())"')


class ClaveDocumentosFaltante(ImproperlyConfigured):
    """No hay una clave válida para cifrar o descifrar los documentos."""


class DocumentoNoDescifrable(Exception):
    """El archivo está cifrado pero esta clave no lo abre (clave equivocada o archivo dañado)."""


def _fernet_de(nombre_ajuste):
    """El Fernet de una clave del .env (DOCUMENTOS_CLAVE o DOCUMENTOS_CLAVE_ANTERIOR).

    None si esa clave está vacía; ClaveDocumentosFaltante si está escrita mal.
    """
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
    """Con qué se cifra y se descifra en la app.

    - Normal: solo DOCUMENTOS_CLAVE.
    - Mientras se cambia la clave (hay DOCUMENTOS_CLAVE_ANTERIOR en el .env): un
      MultiFernet con las dos. CIFRA siempre con la primera (la nueva) y, al DESCIFRAR,
      prueba la nueva y luego la anterior. Así la app sigue mostrando todos los archivos
      mientras `python manage.py rotar_clave_documentos` los pasa a la clave nueva.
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

    - Guardar: primero se revisa la clave; si falta, error y no se escribe NADA. Luego se
      cifra todo el contenido y solo eso llega al disco.
    - Abrir: se lee el archivo y se descifra en memoria; nada descifrado toca el disco.
      Un archivo que todavía no está cifrado (de antes de este cambio) se entrega tal cual,
      para que la app no se rompa mientras se corre `python manage.py cifrar_documentos`.
    Las fotos son de 5 MB como máximo, así que caben en memoria sin problema.
    """

    def _save(self, name, content):
        fernet = obtener_fernet()  # sin clave: error aquí, antes de escribir nada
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
                from .registro_seguridad import registrar  # aquí: evita importar en círculo
                registrar('error_descifrar', logging.ERROR, archivo=name)
                raise
        return ContentFile(datos)


almacen_cifrado = AlmacenCifrado()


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

    Igual que ruta_documento: carpeta PRIVADA, nombre aleatorio y CIFRADA en el disco
    (AlmacenCifrado). Solo las ven Soporte y el administrador con la vista
    imagen_incidencia, que las descifra en memoria.
    """
    extension = 'png' if nombre_original.lower().endswith('.png') else 'jpg'
    return f'incidencias/{uuid.uuid4().hex}.{extension}'


def limpiar_imagen(archivo, max_lado=None):
    """Revisa que el archivo sea una foto JPG o PNG real y la vuelve a guardar.

    max_lado (opcional): si la foto es más grande, se reduce para que ningún lado
    pase de esos píxeles (las fotos de perfil no necesitan ser enormes). Si no se da,
    se usa LADO_GUARDADO.

    Pasos:
    1. Tamaño: máximo DOCUMENTO_MAX_BYTES (5 MB).
    2. Pillow la abre por su CONTENIDO (los primeros bytes del archivo): si no es
       imagen, o es otro formato (GIF, PDF, SVG, un .exe renombrado...), error.
       No confiamos en la extensión ni en el tipo que dice el navegador.
    3. Medidas leídas del encabezado, ANTES de descomprimir: máximo MAX_PIXELES en total
       y MAX_LADO por lado (bombas de descompresión), mínimo MIN_LADO.
    4. verify() revisa que el archivo no esté dañado.
    5. Se dibuja en una imagen NUEVA y vacía, y esa es la que se guarda. La nueva solo
       tiene los píxeles: nada de metadatos (EXIF con ubicación GPS, modelo del celular,
       fecha; perfiles de color; textos escondidos en el PNG) ni bytes extra pegados al
       final del archivo (por ejemplo, un ZIP o un script escondido detrás de la foto).
    Devuelve un archivo nuevo (ContentFile) listo para guardar.
    """
    if archivo.size > settings.DOCUMENTO_MAX_BYTES:
        raise ValidationError('La imagen pesa más de 5 MB. Sube una foto más ligera.')

    lado = max_lado or LADO_GUARDADO
    try:
        with warnings.catch_warnings():
            # El aviso de Pillow "posible bomba de descompresión" se vuelve error
            # (y lo atrapa el except de abajo) en vez de solo escribirse en la terminal
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            return _limpiar(archivo, lado)
    except ValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning,
            OSError, ValueError, SyntaxError, MemoryError):
        # Pillow no la pudo leer: no es imagen, está dañada o es una trampa
        raise ValidationError('El archivo no es una imagen JPG o PNG válida.')


def _limpiar(archivo, lado):
    """Los pasos 2 a 5 de limpiar_imagen(). Los errores de Pillow los atrapa ella."""
    archivo.seek(0)
    with Image.open(archivo) as imagen:
        formato = imagen.format
        if formato not in FORMATOS:
            raise ValidationError('Solo se aceptan fotos JPG o PNG.')
        revisar_medidas(*imagen.size)
        imagen.verify()  # revisa que el archivo no esté dañado

    # verify() deja la imagen inservible: hay que abrirla otra vez para dibujarla
    archivo.seek(0)
    with Image.open(archivo) as imagen:
        if formato == 'JPEG':
            # Lee el JPG ya reducido (1/2, 1/4 u 1/8) si es mucho más grande de lo que
            # se va a guardar: usa mucha menos memoria al descomprimir.
            imagen.draft('RGB', (lado, lado))
        imagen.load()
        # La orientación del celular vive en el EXIF que vamos a quitar:
        # primero giramos la imagen para que no quede de lado.
        imagen = ImageOps.exif_transpose(imagen)
        imagen.thumbnail((lado, lado))  # solo reduce, nunca agranda
        if formato == 'JPEG':
            modo = 'RGB'
        else:
            modo = 'RGBA' if imagen.mode in ('RGBA', 'LA', 'P', 'PA') else 'RGB'
        convertida = imagen.convert(modo)
        # Imagen nueva y vacía (sin .info) con solo los píxeles
        limpia = Image.new(modo, convertida.size)
        limpia.paste(convertida)
        salida = io.BytesIO()
        # Al guardar no pasamos exif= ni info: el archivo nuevo sale sin metadatos.
        if formato == 'JPEG':
            limpia.save(salida, 'JPEG', quality=90)
        else:
            limpia.save(salida, 'PNG', optimize=True)

    # El nombre aleatorio final lo pone ruta_documento().
    return ContentFile(salida.getvalue(), name=f'documento.{FORMATOS[formato]}')


def revisar_medidas(ancho, alto):
    """ValidationError si las medidas (del encabezado) son demasiado grandes o chicas."""
    if ancho * alto > MAX_PIXELES or ancho > MAX_LADO or alto > MAX_LADO:
        raise ValidationError('La imagen es demasiado grande. Sube una foto más pequeña.')
    if ancho < MIN_LADO or alto < MIN_LADO:
        raise ValidationError('La imagen es demasiado pequeña. Sube una foto más clara.')


def borrar_archivo(archivo):
    """Borra un archivo del disco si existe (no falla si ya no está)."""
    if archivo and archivo.name:
        archivo.storage.delete(archivo.name)
