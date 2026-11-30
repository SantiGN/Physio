"""Formularios de Ayuda (incidencias, Olvidé mi usuario) y del panel de Soporte.

Todos tienen campos explícitos: quien reporta NO puede mandar estado, folio,
atendida_por ni nada más. La vista pone el tipo (según la opción del menú)
y el reportante (request.user, si tiene sesión).
"""
from django import forms

from .almacen import limpiar_imagen
from .models import ImagenIncidencia, Incidencia

TIPOS_ACEPTADOS = 'image/jpeg,image/png'


class VariasImagenesInput(forms.FileInput):
    """<input type="file" multiple>: deja elegir varias fotos a la vez."""

    allow_multiple_selected = True


class VariasImagenesField(forms.FileField):
    """Campo que recibe una lista de archivos (puede venir vacía)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', VariasImagenesInput(
            # accept solo ayuda a elegir el archivo; la revisión real es en el servidor
            attrs={'accept': TIPOS_ACEPTADOS, 'multiple': True}))
        kwargs.setdefault('required', False)
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        revisar_uno = super().clean
        if isinstance(data, (list, tuple)):
            return [revisar_uno(archivo, initial) for archivo in data if archivo]
        return [revisar_uno(data, initial)] if data else []


class ImagenesLimpiasField(VariasImagenesField):
    """Hasta ImagenIncidencia.MAX_POR_INCIDENCIA fotos, cada una revisada con limpiar_imagen().

    Es la misma revisión para las fotos de una incidencia de Ayuda y para la evidencia de un
    reporte de usuario: JPG o PNG real, máximo 5 MB, re-guardada sin metadatos (EXIF, GPS).
    Devuelve archivos nuevos listos para guardar en ImagenIncidencia (carpeta privada).
    """

    def clean(self, data, initial=None):
        archivos = super().clean(data, initial)
        maximo = ImagenIncidencia.MAX_POR_INCIDENCIA
        # Primero contamos: así no abrimos con Pillow más fotos de las permitidas
        if len(archivos) > maximo:
            raise forms.ValidationError(f'Puedes adjuntar hasta {maximo} fotos.')
        return [limpiar_imagen(archivo) for archivo in archivos]


class SeguimientoForm(forms.Form):
    """Consulta pública del estado de un reporte: folio + correo de contacto."""

    folio = forms.CharField(
        label='Folio del reporte', max_length=20,
        widget=forms.TextInput(attrs={'placeholder': 'INC-2026-000123', 'autocomplete': 'off'}),
        error_messages={'required': 'Escribe el folio de tu reporte.'})
    correo = forms.EmailField(
        label='Correo de contacto',
        widget=forms.EmailInput(attrs={'placeholder': 'tucorreo@ejemplo.com'}),
        error_messages={'required': 'Escribe el correo que usaste en el reporte.',
                        'invalid': 'Escribe un correo válido.'})


class IncidenciaForm(forms.ModelForm):
    """"Cuéntanos qué pasó": descripción, hasta 3 fotos y correo para responder.

    - Sin sesión el correo es obligatorio.
    - Con sesión es opcional: si lo deja vacío, usamos el correo de su cuenta.
    - Las fotos pasan por limpiar_imagen(): JPG o PNG real, máximo 5 MB cada una,
      re-guardadas sin metadatos (EXIF, GPS).
    """

    imagenes = ImagenesLimpiasField(
        label=f'Adjuntar fotos (hasta {ImagenIncidencia.MAX_POR_INCIDENCIA}, 5 MB c/u)')

    class Meta:
        model = Incidencia
        fields = ['descripcion', 'correo_contacto']
        labels = {
            'descripcion': 'Descripción del problema',
            'correo_contacto': 'Correo para responderte',
        }
        widgets = {
            'descripcion': forms.Textarea(attrs={
                'rows': 6, 'placeholder': 'Describe qué intentabas hacer y qué ocurrió.',
                # El lector de pantalla lee el contador "0 / 500" junto con la caja
                'aria-describedby': 'contador-descripcion'}),
            'correo_contacto': forms.EmailInput(attrs={
                'placeholder': 'tucorreo@ejemplo.com', 'autocomplete': 'email'}),
        }
        error_messages = {
            'descripcion': {'required': 'Cuéntanos qué pasó.'},
            'correo_contacto': {'required': 'Escribe un correo para poder responderte.'},
        }

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario if usuario is not None and usuario.is_authenticated else None
        if self.usuario:
            correo = self.fields['correo_contacto']
            correo.required = False
            correo.initial = self.usuario.email
            correo.help_text = 'Si lo dejas vacío, te respondemos al correo de tu cuenta.'

    def clean_descripcion(self):
        texto = self.cleaned_data['descripcion'].strip()
        if not texto:
            raise forms.ValidationError('Cuéntanos qué pasó.')
        return texto

    def clean_correo_contacto(self):
        correo = self.cleaned_data.get('correo_contacto', '')
        if not correo and self.usuario:
            return self.usuario.email
        return correo


class ReporteUsuarioForm(forms.Form):
    """Reportar a un usuario (RF-18): motivo de una lista cerrada, descripción y, si quiere,
    hasta 3 fotos de evidencia (las mismas reglas que las fotos de una incidencia de Ayuda).

    Solo esos tres campos. A quién se reporta, quién reporta y la conversación
    NUNCA vienen del formulario: los pone la vista (con la dirección ya revisada
    y request.user). Un motivo que no está en la lista da error.
    """

    motivo = forms.ChoiceField(
        label='Motivo', choices=Incidencia.MotivoReporte.choices, widget=forms.RadioSelect,
        error_messages={'required': 'Elige el motivo del reporte.',
                        'invalid_choice': 'Elige un motivo de la lista.'})
    descripcion = forms.CharField(
        label='¿Qué pasó?', max_length=Incidencia.MAX_DESCRIPCION,
        widget=forms.Textarea(attrs={
            'rows': 6, 'maxlength': Incidencia.MAX_DESCRIPCION,
            'placeholder': 'Cuéntanos qué pasó y cuándo.',
            'aria-describedby': 'contador-descripcion'}),
        error_messages={
            'required': 'Cuéntanos qué pasó.',
            'max_length': f'Escribe hasta {Incidencia.MAX_DESCRIPCION} caracteres.',
        })
    imagenes = ImagenesLimpiasField(
        label=f'Adjuntar evidencia (opcional, hasta {ImagenIncidencia.MAX_POR_INCIDENCIA} '
              'fotos, 5 MB c/u)')


class OlvideUsuarioForm(forms.Form):
    email = forms.EmailField(
        label='Correo electrónico',
        error_messages={'required': 'Escribe tu correo.'},
        widget=forms.EmailInput(attrs={'autocomplete': 'email'}),
    )


class NotaField(forms.CharField):
    """Nota de Soporte: texto corto (máximo 500 caracteres)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('max_length', 500)
        kwargs.setdefault('widget', forms.Textarea(attrs={'rows': 3}))
        super().__init__(*args, **kwargs)


class CambiarEstadoForm(forms.Form):
    """Soporte cambia el estado (en atención o resuelta) con una nota opcional.

    "Escalada" no está aquí: tiene su propio botón (EscalarForm).
    """

    estado = forms.ChoiceField(
        label='Nuevo estado',
        choices=[(Incidencia.Estado.EN_ATENCION, Incidencia.Estado.EN_ATENCION.label),
                 (Incidencia.Estado.RESUELTA, Incidencia.Estado.RESUELTA.label)],
    )
    nota = NotaField(label='Nota (opcional)', required=False)


class EscalarForm(forms.Form):
    """"Escalar al administrador": pide el motivo para que el administrador lo lea."""

    nota = NotaField(
        label='¿Por qué la escalas?',
        error_messages={'required': 'Escribe por qué la escalas al administrador.'},
    )
