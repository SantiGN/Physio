from django.apps import AppConfig
from django.core import checks

# La clave de cifrado FALSA que config/settings.py usa solo en las pruebas (está en git,
# así que no protege nada). Si alguien la copia a su .env, revisar_clave_de_documentos avisa.
HUELLA_CLAVE_DE_PRUEBAS = 'ikw-lt6J9trH'


class UsuariosConfig(AppConfig):
    name = 'usuarios'

    def ready(self):
        checks.register(revisar_clave_de_documentos)
        # Avisa al arrancar si staticfiles/ está desactualizado (falta collectstatic)
        from .estaticos import revisar_estaticos
        checks.register(revisar_estaticos)
        # Registro de seguridad (registros/seguridad.log): al importarlo se conectan
        # las señales de inicio de sesión y del panel; axes y la auditoría, aquí.
        from . import registro_seguridad
        registro_seguridad.conectar_axes()
        registro_seguridad.conectar_auditoria()


def revisar_clave_de_documentos(app_configs, **kwargs):
    """Avisa al arrancar (runserver, check, test) si falta la clave que cifra los
    documentos de verificación (RNF-04). No frena el arranque: el error claro sale al
    guardar o abrir un documento, y nunca se guarda sin cifrar.

    También avisa si la clave es la de las pruebas: esa está escrita en el repositorio.
    """
    import sys

    from django.conf import settings

    from .almacen import ClaveDocumentosFaltante, obtener_fernet
    try:
        obtener_fernet()
    except ClaveDocumentosFaltante as error:
        return [checks.Warning(
            'DOCUMENTOS_CLAVE falta o no es válida en el .env.',
            hint=str(error), id='usuarios.W001')]
    clave = (settings.DOCUMENTOS_CLAVE or '').strip()
    if clave.startswith(HUELLA_CLAVE_DE_PRUEBAS) and sys.argv[1:2] != ['test']:
        return [checks.Warning(
            'DOCUMENTOS_CLAVE es la clave de las pruebas, que está publicada en el '
            'repositorio: no protege nada.',
            hint='Genera una nueva para tu .env (ver .env.example) ANTES de subir fotos '
                 'reales. Si ya cifraste fotos con ella, pide ayuda para volver a cifrarlas.',
            id='usuarios.W002')]
    if (settings.DOCUMENTOS_CLAVE_ANTERIOR or '').strip():
        # Recordatorio: la clave vieja solo debe quedarse mientras se rota
        return [checks.Warning(
            'DOCUMENTOS_CLAVE_ANTERIOR sigue en el .env: la app lee con las dos claves.',
            hint='Corre "python manage.py rotar_clave_documentos". Cuando diga '
                 '"Con error: 0", borra DOCUMENTOS_CLAVE_ANTERIOR del .env.',
            id='usuarios.W003')]
    return []
