"""CSS y JS en modo presentación o producción (DEBUG=False).

collectstatic copia los archivos a staticfiles/ con una "huella" en el nombre
(estilos.3f2a1b.css) y anota cada uno en staticfiles/staticfiles.json. Con el almacenamiento
de Django, si alguien agrega un CSS o JS nuevo y NO vuelve a correr collectstatic, el
{% static %} de ese archivo truena y TODA la página da error 500. Así pasó con
css/chat-conversacion.css: la conversación del chat daba 500 y la lista de chats no.

EstaticosConHuella hace dos cosas:
1. Si un archivo falta en staticfiles.json, NO tumba la página: usa el nombre sin huella
   (/static/css/chat-conversacion.css) y avisa en la terminal que hay que correr
   collectstatic. Lo único que se pierde es ese CSS o JS hasta correrlo.
2. revisar_estaticos (un "check" de Django) avisa al arrancar runserver o con
   "python manage.py check" si staticfiles/ está desactualizado.
collectstatic sigue igual: este cambio no esconde errores al juntar los archivos.
"""
import logging

from django.contrib.staticfiles.storage import ManifestStaticFilesStorage
from django.core import checks

logger = logging.getLogger(__name__)
AVISO_COLLECTSTATIC = 'Corre: python manage.py collectstatic --noinput'


class EstaticosConHuella(ManifestStaticFilesStorage):

    def stored_name(self, name):
        try:
            return super().stored_name(name)
        except ValueError:
            logger.warning('Falta %s en staticfiles (collectstatic viejo): se sirve sin huella. %s',
                           name, AVISO_COLLECTSTATIC)
            return name


def archivos_sin_juntar():
    """Archivos de static/ que no están en staticfiles.json (vacío si todo está al día).

    None si la app no usa el almacenamiento con huella (DEBUG=True o pruebas).
    """
    from django.contrib.staticfiles import finders
    from django.contrib.staticfiles.storage import staticfiles_storage
    # staticfiles_storage es "perezoso", pero isinstance ve la clase real de adentro
    if not isinstance(staticfiles_storage, ManifestStaticFilesStorage):
        return None
    juntados = staticfiles_storage.hashed_files
    faltan = []
    for finder in finders.get_finders():
        for ruta, _ in finder.list([]):
            ruta = ruta.replace('\\', '/')
            if staticfiles_storage.hash_key(ruta) not in juntados:
                faltan.append(ruta)
    return sorted(faltan)


def revisar_estaticos(app_configs, **kwargs):
    faltan = archivos_sin_juntar()
    if not faltan:
        return []
    ejemplos = ', '.join(faltan[:3]) + (' ...' if len(faltan) > 3 else '')
    return [checks.Warning(
        f'staticfiles/ está desactualizado: faltan {len(faltan)} archivo(s) ({ejemplos}). '
        'Esas páginas se verán sin ese CSS o JS.',
        hint=AVISO_COLLECTSTATIC, id='usuarios.W003')]
