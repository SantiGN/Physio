from django.apps import AppConfig
from django.core import checks


class UsuariosConfig(AppConfig):
    name = 'usuarios'

    def ready(self):
        checks.register(revisar_clave_de_documentos)


def revisar_clave_de_documentos(app_configs, **kwargs):
    """Avisa al arrancar (runserver, check, test) si falta la clave que cifra los
    documentos de verificación (RNF-04). No frena el arranque: el error claro sale al
    guardar o abrir un documento, y nunca se guarda sin cifrar."""
    from .almacen import ClaveDocumentosFaltante, obtener_fernet
    try:
        obtener_fernet()
    except ClaveDocumentosFaltante as error:
        return [checks.Warning(
            'DOCUMENTOS_CLAVE falta o no es válida en el .env.',
            hint=str(error), id='usuarios.W001')]
    return []
