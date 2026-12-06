"""Almacenamiento con huella que no tumba la página si falta collectstatic.

Con el de Django, un CSS nuevo sin collectstatic daba error 500 en toda la página.
Aquí se sirve sin huella y se avisa en la terminal; revisar_estaticos avisa al arrancar.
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
    """Archivos de static/ que faltan en staticfiles.json. None si no se usa la huella."""
    from django.contrib.staticfiles import finders
    from django.contrib.staticfiles.storage import staticfiles_storage
    # staticfiles_storage es perezoso, pero isinstance ve la clase real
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
