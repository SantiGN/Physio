from datetime import time

from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.hashers import make_password
from django.contrib.auth.forms import (
    AuthenticationForm, PasswordChangeForm, PasswordResetForm, SetPasswordForm,
)
from django.db import transaction
from django.utils import timezone

from .almacen import limpiar_imagen
from .promociones import FORMATO_CODIGO, especialistas_para_codigos, normalizar_codigo
from .especialidades import ESPECIALIDADES, OTRA
from .models import (
    CAMPOS_NEGOCIABLES, CodigoDescuento, ComentarioResena, HorarioAtencion, PropuestaCodigo, Mensaje, PerfilEspecialista, Resena, SolicitudVerificacion,
    Usuario,
)


USUARIO_MIN = 4
USUARIO_MAX = 30

# Lo mismo que pide AUTH_PASSWORD_VALIDATORS en config/settings.py (MinimumLengthValidator)
AYUDA_CONTRASENA = ('Al menos 10 caracteres. Evita contraseñas comunes, solo con números '
                    'o parecidas a tu nombre o tu usuario.')

# Mismo texto en Crear cuenta y en Mi cuenta. No dice "ya existe una cuenta con este
# correo": así el formulario no confirma tan directo qué correos están registrados.
# Lo que de verdad frena probar correos es el límite de REGISTRO_MAX_POR_HORA por IP.
AVISO_CORREO_NO_DISPONIBLE = ('No puedes usar este correo. Si ya tienes una cuenta, '
                              'inicia sesión o recupera tu contraseña.')

AYUDA_MUNICIPIO = 'En la Ciudad de México, escribe tu alcaldía. Por ejemplo: Zapopan o Coyoacán.'


class EspecialidadMixin:
    """Campo Especialidad como selector: la lista de especialidades.py + "Otra".

    Si elige "Otra", el campo "Escribe tu especialidad" es obligatorio y su texto
    se guarda en el mismo campo especialidad del modelo (no hace falta migración).
    El JavaScript solo muestra u oculta la caja de texto: toda la validación
    se hace aquí, en el servidor, así funciona igual sin JavaScript.

    Se usa en el registro de especialista y en Mi cuenta. Cada formulario
    llama a preparar_especialidad() en su __init__.
    """

    def preparar_especialidad(self):
        selector = forms.ChoiceField(
            label='Especialidad',
            choices=[('', 'Elige tu especialidad')]
                    + [(nombre, nombre) for nombre in ESPECIALIDADES]
                    + [(OTRA, 'Otra')],
            error_messages={
                'required': 'Elige tu especialidad.',
                'invalid_choice': 'Elige una especialidad de la lista u "Otra".',
            },
        )
        texto = forms.CharField(
            label='Escribe tu especialidad', max_length=100, required=False,
            help_text='Solo si elegiste "Otra" arriba.',
        )
        # Rearmamos el diccionario para que "Escribe tu especialidad" quede
        # justo después de "Especialidad" (y no hasta el final del formulario).
        campos = {}
        for nombre, campo in self.fields.items():
            if nombre == 'especialidad':
                campos['especialidad'] = selector
                campos['especialidad_otra'] = texto
            else:
                campos[nombre] = campo
        self.fields = campos
        # El JavaScript usa este atributo para saber qué caja mostrar u ocultar
        selector.widget.attrs['data-especialidad'] = self['especialidad_otra'].auto_id

        # Mi cuenta: si lo guardado no está en la lista, preselecciona "Otra" con su texto
        guardada = self.initial.get('especialidad')
        if guardada and guardada not in ESPECIALIDADES:
            self.initial['especialidad'] = OTRA
            self.initial['especialidad_otra'] = guardada

    def clean(self):
        datos = super().clean()
        if datos.get('especialidad') == OTRA:
            texto = datos.get('especialidad_otra', '')
            if texto:
                datos['especialidad'] = texto  # se guarda tal cual lo escribió
            elif 'especialidad_otra' not in self.errors:
                self.add_error('especialidad_otra', 'Escribe tu especialidad.')
        return datos


class RegistroBaseForm(forms.ModelForm):
    """Base del registro (paciente y especialista). La contraseña se pide una sola vez.

    Cada formulario hijo define el rol que se asigna a la cuenta nueva."""

    rol = None

    password = forms.CharField(
        label='Contraseña',
        strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text=AYUDA_CONTRASENA,
    )
    terminos = forms.BooleanField(
        required=True,
        error_messages={
            'required': 'Debes aceptar los Términos y condiciones y la Política de privacidad.'
        },
    )
    # Casilla SEPARADA de la de términos: consentimiento expreso para datos sensibles
    # (artículo 8 de la Ley de datos personales). Se guarda la fecha en que se aceptó.
    datos_sensibles = forms.BooleanField(
        required=True,
        error_messages={
            'required': 'Debes aceptar el tratamiento de tus datos personales sensibles '
                        'para crear tu cuenta.'
        },
    )

    # Orden en que se muestran los campos
    field_order = ['email', 'first_name', 'last_name', 'username', 'password', 'terminos',
                   'datos_sensibles']

    class Meta:
        model = Usuario
        fields = ['email', 'first_name', 'last_name', 'username']
        labels = {
            'email': 'Correo electrónico',
            'first_name': 'Nombre(s)',
            'last_name': 'Apellido(s)',
            'username': 'Usuario',
        }
        help_texts = {
            'username': f'Entre {USUARIO_MIN} y {USUARIO_MAX} caracteres. '
                        'Solo letras, números y @ . + - _',
        }
        widgets = {
            'email': forms.EmailInput(attrs={'autocomplete': 'email'}),
            'first_name': forms.TextInput(attrs={'autocomplete': 'given-name'}),
            'last_name': forms.TextInput(attrs={'autocomplete': 'family-name'}),
            'username': forms.TextInput(attrs={'autocomplete': 'username'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # En el modelo nombre y apellido son opcionales; aquí los hacemos obligatorios.
        self.fields['first_name'].required = True
        self.fields['last_name'].required = True
        # El modelo permite 150 caracteres; en el registro limitamos a 30.
        self.fields['username'].widget.attrs['maxlength'] = USUARIO_MAX

    def clean_email(self):
        email = self.cleaned_data['email'].strip()
        if Usuario.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(AVISO_CORREO_NO_DISPONIBLE)
        return email

    def clean_username(self):
        username = self.cleaned_data['username']
        if not USUARIO_MIN <= len(username) <= USUARIO_MAX:
            raise forms.ValidationError(
                f'El usuario debe tener entre {USUARIO_MIN} y {USUARIO_MAX} caracteres '
                f'(escribiste {len(username)}).'
            )
        if Usuario.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError('Ese nombre de usuario ya está en uso. Elige otro.')
        return username

    def _post_clean(self):
        super()._post_clean()
        # Revisa la contraseña con las reglas de AUTH_PASSWORD_VALIDATORS
        # (largo mínimo, no muy común, no parecida al usuario, etc.).
        password = self.cleaned_data.get('password')
        if password:
            try:
                password_validation.validate_password(password, self.instance)
            except forms.ValidationError as error:
                self.add_error('password', error)
        if 'email' in self.errors or 'username' in self.errors:
            # Crear la cuenta cifra la contraseña (medio segundo, a propósito). Si el
            # correo o el usuario ya existen, se cifra igual y se tira: así la respuesta
            # tarda lo mismo y el tiempo no delata que la cuenta existe.
            make_password(password or '')

    def save(self, commit=True):
        usuario = super().save(commit=False)
        usuario.set_password(self.cleaned_data['password'])  # se guarda cifrada
        usuario.rol = self.rol
        ahora = timezone.now()
        usuario.terminos_aceptados_en = ahora
        usuario.datos_sensibles_aceptados_en = ahora
        if commit:
            usuario.save()
        return usuario


class RegistroPacienteForm(RegistroBaseForm):
    rol = Usuario.Rol.PACIENTE


class RegistroEspecialistaForm(EspecialidadMixin, RegistroBaseForm):
    """Alta de especialistas: crea el usuario (rol doctor) y su perfil en pendiente."""

    rol = Usuario.Rol.DOCTOR

    especialidad = forms.CharField(label='Especialidad')  # preparar_especialidad() lo cambia
    estado = forms.CharField(label='Estado', max_length=100)
    ciudad = forms.CharField(label='Ciudad', max_length=100)
    municipio = forms.CharField(label='Municipio', max_length=100, help_text=AYUDA_MUNICIPIO)
    direccion = forms.CharField(label='Dirección', max_length=255)

    # Ubicación de lo general a lo particular: Estado -> Ciudad -> Municipio
    field_order = [
        'email', 'first_name', 'last_name', 'especialidad', 'estado', 'ciudad', 'municipio',
        'direccion', 'username', 'password', 'telefono', 'terminos', 'datos_sensibles',
    ]

    class Meta(RegistroBaseForm.Meta):
        fields = RegistroBaseForm.Meta.fields + ['telefono']
        labels = {**RegistroBaseForm.Meta.labels, 'telefono': 'Teléfono'}
        widgets = {
            **RegistroBaseForm.Meta.widgets,
            'telefono': forms.TextInput(attrs={'type': 'tel', 'autocomplete': 'tel'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['telefono'].required = True
        self.preparar_especialidad()
        self.fields['estado'].widget.attrs['autocomplete'] = 'address-level1'
        self.fields['ciudad'].widget.attrs['autocomplete'] = 'address-level2'
        self.fields['direccion'].widget.attrs['autocomplete'] = 'street-address'

    def clean_telefono(self):
        telefono = self.cleaned_data['telefono'].strip()
        digitos = [c for c in telefono if c.isdigit()]
        if len(digitos) < 10 or any(not (c.isdigit() or c in '+ -()') for c in telefono):
            raise forms.ValidationError('Escribe un teléfono válido de al menos 10 dígitos.')
        return telefono

    def save(self, commit=True):
        usuario = super().save(commit=False)
        if not commit:
            return usuario
        # Usuario y perfil se guardan juntos: si uno falla, no se guarda ninguno.
        with transaction.atomic():
            usuario.save()
            PerfilEspecialista.objects.create(
                usuario=usuario,
                especialidad=self.cleaned_data['especialidad'],
                ciudad=self.cleaned_data['ciudad'],
                municipio=self.cleaned_data['municipio'],
                estado=self.cleaned_data['estado'],
                direccion=self.cleaned_data['direccion'],
            )
        return usuario


class EntrarForm(AuthenticationForm):
    """Formulario de inicio de sesión de Django con textos propios."""

    error_messages = {
        **AuthenticationForm.error_messages,
        'invalid_login': 'Usuario o contraseña incorrectos.',
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = 'Usuario'
        self.fields['password'].label = 'Contraseña'

        
class RecuperarContrasenaForm(PasswordResetForm):
    """Pide el correo para enviar el enlace de recuperación.

    Django busca las cuentas activas con ese correo y llama a send_mail() por cada una
    (si no hay ninguna, no manda nada y la pantalla dice lo mismo). send_mail() usa
    enviar_correo() (usuarios/correo.py): si el envío falla, la página no se cae.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['email'].label = 'Correo electrónico'

    def send_mail(self, subject_template_name, email_template_name, context, from_email,
                  to_email, html_email_template_name=None):
        from django.template import loader

        from .correo import enviar_correo
        # El asunto en una sola línea (un salto de línea lo rechazaría el correo)
        asunto = ' '.join(loader.render_to_string(subject_template_name, context).split())
        texto = loader.render_to_string(email_template_name, context)
        html = (loader.render_to_string(html_email_template_name, context)
                if html_email_template_name else None)
        enviar_correo(asunto, texto, to_email, html=html, tipo='recuperar_contrasena')


class NuevaContrasenaForm(SetPasswordForm):
    """Contraseña nueva con textos en "tú" (los de Django dicen "Su contraseña")."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['new_password1'].label = 'Contraseña nueva'
        self.fields['new_password1'].help_text = AYUDA_CONTRASENA
        self.fields['new_password2'].label = 'Confirma tu contraseña nueva'
        self.fields['new_password2'].help_text = 'Escríbela otra vez, igual que arriba.'
        

# ===== Mi cuenta (RF-03) =====

class MiCuentaForm(forms.ModelForm):
    """Datos personales. Rol, is_staff y verificación NO están aquí: solo los cambia el admin."""

    class Meta:
        model = Usuario
        fields = ['email', 'first_name', 'last_name', 'telefono', 'mostrar_telefono']
        labels = {
            'email': 'Correo electrónico',
            'first_name': 'Nombre(s)',
            'last_name': 'Apellido(s)',
            'telefono': 'Teléfono',
            'mostrar_telefono': 'Mostrar mi teléfono en mi perfil',
        }
        widgets = {
            'email': forms.EmailInput(attrs={'autocomplete': 'email'}),
            'telefono': forms.TextInput(attrs={'type': 'tel', 'autocomplete': 'tel'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['first_name'].required = True
        self.fields['last_name'].required = True
        es_especialista = self.instance.rol == Usuario.Rol.DOCTOR
        # El especialista necesita teléfono; el paciente no, y no tiene perfil público
        self.fields['telefono'].required = es_especialista
        if not es_especialista:
            del self.fields['mostrar_telefono']

    def clean_email(self):
        email = self.cleaned_data['email'].strip()
        otros = Usuario.objects.filter(email__iexact=email).exclude(pk=self.instance.pk)
        if otros.exists():
            raise forms.ValidationError(AVISO_CORREO_NO_DISPONIBLE)
        return email

    def clean_telefono(self):
        telefono = self.cleaned_data['telefono'].strip()
        if telefono:
            digitos = [c for c in telefono if c.isdigit()]
            if len(digitos) < 10 or any(not (c.isdigit() or c in '+ -()') for c in telefono):
                raise forms.ValidationError('Escribe un teléfono válido de al menos 10 dígitos.')
        return telefono


class PerfilEspecialistaForm(EspecialidadMixin, forms.ModelForm):
    """Datos profesionales del especialista (sin estado_verificacion)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.preparar_especialidad()

    class Meta:
        model = PerfilEspecialista
        fields = [
            'especialidad', 'estado', 'ciudad', 'municipio', 'direccion',
            'precio_min', 'precio_max', 'fecha_nacimiento', 'credenciales', 'trayectoria',
        ]
        labels = {
            'especialidad': 'Especialidad',
            'estado': 'Estado',
            'ciudad': 'Ciudad',
            'municipio': 'Municipio',
            'direccion': 'Dirección del consultorio',
            'precio_min': 'Precio mínimo por sesión (pesos)',
            'precio_max': 'Precio máximo por sesión (pesos)',
            'fecha_nacimiento': 'Fecha de nacimiento',
            'credenciales': 'Credenciales',
            'trayectoria': 'Trayectoria',
        }
        help_texts = {
            'municipio': AYUDA_MUNICIPIO,
            'precio_min': 'Opcional. Solo números, sin signo de pesos.',
            'credenciales': 'Opcional. Por ejemplo: licenciatura, cédula, certificaciones.',
            'trayectoria': 'Opcional. Tu experiencia en pocas líneas.',
        }
        widgets = {
            # type="date" muestra el selector de fecha del navegador.
            # El formato %Y-%m-%d es el que ese selector necesita para mostrar el valor guardado.
            'fecha_nacimiento': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'precio_min': forms.NumberInput(attrs={'min': 1, 'inputmode': 'numeric'}),
            'precio_max': forms.NumberInput(attrs={'min': 1, 'inputmode': 'numeric'}),
            'credenciales': forms.Textarea(attrs={'rows': 3}),
            'trayectoria': forms.Textarea(attrs={'rows': 4}),
        }


class DocumentosVerificacionForm(forms.ModelForm):
    """Número de cédula + fotos del título y de la cédula (RF-04).

    Campos explícitos: el especialista NO puede mandar estado, admin ni fechas.
    Las fotos pasan por limpiar_imagen(): JPG o PNG real, máximo 5 MB y
    re-guardadas sin metadatos.
    """

    TIPOS_ACEPTADOS = 'image/jpeg,image/png'

    class Meta:
        model = SolicitudVerificacion
        fields = ['numero_cedula', 'ruta_titulo', 'ruta_cedula']
        labels = {
            'numero_cedula': 'Número de cédula profesional',
            'ruta_titulo': 'Foto de tu título',
            'ruta_cedula': 'Foto de tu cédula profesional',
        }
        help_texts = {
            'numero_cedula': 'Solo números: 7 u 8 dígitos.',
            'ruta_titulo': 'JPG o PNG, máximo 5 MB.',
            'ruta_cedula': 'JPG o PNG, máximo 5 MB.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['numero_cedula'].widget.attrs.update(
            {'inputmode': 'numeric', 'maxlength': 8, 'autocomplete': 'off'})
        for nombre in ('ruta_titulo', 'ruta_cedula'):
            # accept solo ayuda a elegir el archivo; la revisión real es en el servidor
            self.fields[nombre].widget = forms.FileInput(attrs={'accept': self.TIPOS_ACEPTADOS})
            self.fields[nombre].error_messages['required'] = 'Sube la foto.'

    def clean_numero_cedula(self):
        numero = self.cleaned_data['numero_cedula'].strip()
        # isascii() evita dígitos de otros alfabetos (como "٣") que isdigit() aceptaría
        if not (numero.isascii() and numero.isdigit() and len(numero) in (7, 8)):
            raise forms.ValidationError(
                'El número de cédula debe tener 7 u 8 dígitos, solo números.')
        return numero

    def clean_ruta_titulo(self):
        return limpiar_imagen(self.cleaned_data['ruta_titulo'])

    def clean_ruta_cedula(self):
        return limpiar_imagen(self.cleaned_data['ruta_cedula'])


class FotoPerfilForm(forms.Form):
    """Foto de perfil del especialista: un solo campo, sin nada más que se pueda cambiar.

    Pasa por limpiar_imagen(): JPG o PNG real (Pillow la abre; un SVG o un PDF se
    rechazan aunque se llamen .jpg), máximo 5 MB, redibujada sin metadatos y reducida
    a 800 píxeles por lado. El nombre final lo pone ruta_foto() (aleatorio).
    """

    TIPOS_ACEPTADOS = 'image/jpeg,image/png'
    LADO_MAX = 800

    foto = forms.FileField(
        label='Elige una foto',
        help_text='JPG o PNG, máximo 5 MB. Si no subes foto, se muestran tus iniciales.',
        error_messages={'required': 'Elige una foto.'},
        # accept solo ayuda a elegir el archivo; la revisión real es en el servidor
        widget=forms.FileInput(attrs={'accept': TIPOS_ACEPTADOS}),
    )

    def clean_foto(self):
        return limpiar_imagen(self.cleaned_data['foto'], max_lado=self.LADO_MAX)


# Horas que se pueden elegir en "Mi agenda": horas completas de 6:00 a 22:00.
# value = '09:00' (lo que viaja en el formulario), texto = '9:00' (lo que se ve).
HORAS_AGENDA = [(f'{h:02d}:00', f'{h}:00') for h in range(6, 23)]


def hora_desde_texto(texto):
    """'09:00' -> time(9, 0). Solo recibe valores de HORAS_AGENDA (ya revisados)."""
    return time.fromisoformat(texto)


class HorarioAtencionForm(forms.ModelForm):
    """Agregar o editar un rango en una tarjeta de día de "Mi agenda" (RF-14).

    Campos explícitos: SOLO Desde y Hasta. El especialista no elige de quién es
    el horario ni el día: la vista los pone (request.user y el día de la tarjeta,
    o los del rango que se edita). Si alguien manda dia_semana o especialista en
    el formulario, se ignoran.
    Las horas son una lista cerrada (horas completas): otro valor se rechaza.
    Las reglas (fin después del inicio, sin encimarse) están en HorarioAtencion.clean().
    """

    hora_inicio = forms.TypedChoiceField(
        label='Desde', choices=HORAS_AGENDA, coerce=hora_desde_texto, initial='09:00')
    hora_fin = forms.TypedChoiceField(
        label='Hasta', choices=HORAS_AGENDA, coerce=hora_desde_texto, initial='13:00')

    class Meta:
        model = HorarioAtencion
        fields = ['hora_inicio', 'hora_fin']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            # Al editar, la lista debe marcar las horas actuales del rango.
            # La lista usa textos '09:00', y el rango guarda time(9, 0).
            for nombre in ('hora_inicio', 'hora_fin'):
                self.initial[nombre] = f'{getattr(self.instance, nombre):%H:%M}'


class ResenaForm(forms.ModelForm):
    """Calificar una cita completada (RF-10).

    Campos explícitos: SOLO las estrellas, el comentario y "Publicar sin mi nombre".
    La cita y el paciente los pone la vista; "visible" y el motivo para ocultar
    solo los cambia el administrador.
    Las estrellas son botones de opción (funcionan sin JavaScript) con una
    lista cerrada del 1 al 5: otro valor se rechaza.
    """

    calificacion = forms.TypedChoiceField(
        label='Calificación', coerce=int, widget=forms.RadioSelect,
        choices=[(n, f'{n} de 5') for n in range(1, 6)],
        error_messages={'required': 'Elige de 1 a 5 estrellas.',
                        'invalid_choice': 'Elige de 1 a 5 estrellas.'})
    comentario = forms.CharField(
        label='Comentario (opcional)', required=False, max_length=Resena.MAX_COMENTARIO,
        widget=forms.Textarea(attrs={'rows': 4, 'maxlength': Resena.MAX_COMENTARIO}),
        help_text=f'Máximo {Resena.MAX_COMENTARIO} caracteres. No escribas datos de salud '
                  'ni datos personales de otras personas.')
    anonima = forms.BooleanField(
        label='Publicar sin mi nombre', required=False,
        help_text='Tu reseña aparecerá como "Paciente de Physio". El especialista tampoco '
                  'verá tu nombre.')

    class Meta:
        model = Resena
        fields = ['calificacion', 'comentario', 'anonima']


class ComentarioResenaForm(forms.ModelForm):
    """Comentar una reseña (RF-11). Campo explícito: solo el texto."""

    comentario = forms.CharField(
        label='Tu comentario', max_length=ComentarioResena.MAX_COMENTARIO,
        widget=forms.Textarea(attrs={'rows': 3, 'maxlength': ComentarioResena.MAX_COMENTARIO}),
        help_text=f'Máximo {ComentarioResena.MAX_COMENTARIO} caracteres.',
        error_messages={'required': 'Escribe tu comentario.'})

    class Meta:
        model = ComentarioResena
        fields = ['comentario']


AVISO_CODIGO_REPETIDO = 'Ya existe un código igual. Elige otro.'
MAX_DIAS_VIGENCIA = 366  # "como máximo un año": fin - inicio debe ser menor


def revisar_vigencia(form, datos):
    """Reglas de fechas de un código. Las usan crear un código, la contrapropuesta
    del especialista y la nueva propuesta de Marketing:
    - empieza hoy o después (no hay límite de qué tan lejos),
    - termina el mismo día o después del inicio,
    - dura como máximo un año.
    """
    inicio, fin = datos.get('vigencia_inicio'), datos.get('vigencia_fin')
    if inicio and inicio < timezone.localdate():
        form.add_error('vigencia_inicio', 'La vigencia no puede empezar antes de hoy.')
    if inicio and fin:
        if fin < inicio:
            form.add_error('vigencia_fin', 'La fecha de fin debe ser igual o posterior al inicio.')
        elif (fin - inicio).days >= MAX_DIAS_VIGENCIA:
            form.add_error('vigencia_fin', 'La vigencia puede durar como máximo un año.')


def campo_fecha(etiqueta, ayuda=''):
    return forms.DateField(
        label=etiqueta, help_text=ayuda,
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        error_messages={'required': 'Elige la fecha.', 'invalid': 'Escribe una fecha válida.'})


def campo_beneficio():
    return forms.CharField(
        label='Beneficio', max_length=CodigoDescuento.MAX_BENEFICIO,
        help_text='Lo que recibe el paciente, por ejemplo "15% de descuento en la primera '
                  'consulta". La app no cobra: lo aplica el especialista.',
        error_messages={'required': 'Escribe el beneficio.'})


def campo_dirigido_a():
    return forms.CharField(
        label='Dirigido a (opcional)', max_length=CodigoDescuento.MAX_DIRIGIDO, required=False,
        help_text=f'Máximo {CodigoDescuento.MAX_DIRIGIDO} caracteres. Por ejemplo "Primera '
                  'consulta" o "Adultos mayores".')


class CodigoDescuentoForm(forms.ModelForm):
    """Marketing crea un código de descuento (RF-19).

    Campos explícitos: especialista, código, beneficio, dirigido a y vigencia. El
    estado (siempre "propuesto") y quién lo creó los pone la vista: si alguien
    manda estado=aceptado en el formulario, se ignora.
    Solo se elige un especialista verificado con la cuenta activa.
    """

    especialista = forms.ModelChoiceField(
        label='Especialista', queryset=Usuario.objects.none(), empty_label='Elige un especialista',
        error_messages={'required': 'Elige un especialista.',
                        'invalid_choice': 'Elige un especialista verificado de la lista.'})
    codigo = forms.CharField(
        label='Código', max_length=CodigoDescuento.LARGO_MAX,
        widget=forms.TextInput(attrs={'autocomplete': 'off', 'spellcheck': 'false',
                                      'autocapitalize': 'characters'}),
        help_text=f'De {CodigoDescuento.LARGO_MIN} a {CodigoDescuento.LARGO_MAX} letras, números '
                  'o guiones, sin acentos. Se guarda en mayúsculas. Evita códigos fáciles de '
                  'adivinar.',
        error_messages={'required': 'Escribe el código.'})
    beneficio = campo_beneficio()
    dirigido_a = campo_dirigido_a()
    vigencia_inicio = campo_fecha('Vigente desde')
    vigencia_fin = campo_fecha('Vigente hasta', 'El último día también cuenta.')

    class Meta:
        model = CodigoDescuento
        fields = ['especialista', 'codigo', 'beneficio', 'dirigido_a', 'vigencia_inicio',
                  'vigencia_fin']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        campo = self.fields['especialista']
        campo.queryset = especialistas_para_codigos()
        # "Laura Méndez Ruiz - Fisioterapia deportiva" (nunca el correo ni el usuario)
        campo.label_from_instance = lambda u: (
            f'{u.get_full_name() or "Especialista"} - {u.perfil_especialista.especialidad}')

    def clean_codigo(self):
        codigo = normalizar_codigo(self.cleaned_data['codigo'])
        if len(codigo) < CodigoDescuento.LARGO_MIN or not FORMATO_CODIGO.match(codigo):
            raise forms.ValidationError(
                f'Usa de {CodigoDescuento.LARGO_MIN} a {CodigoDescuento.LARGO_MAX} letras sin '
                'acentos, números o guiones.')
        # La tabla también lo impide (unique=True); aquí damos un aviso claro
        if CodigoDescuento.objects.filter(codigo=codigo).exists():
            raise forms.ValidationError(AVISO_CODIGO_REPETIDO)
        return codigo

    def clean(self):
        datos = super().clean()
        revisar_vigencia(self, datos)
        return datos


class PropuestaForm(forms.Form):
    """"Proponer cambios" (especialista) y "Enviar otra propuesta" (Marketing).

    Campos explícitos: beneficio, dirigido a, vigencia y una nota. El código, el
    estado y quién lo propone los pone el servidor (promociones.py). Las fechas
    siguen las mismas reglas que al crear (revisar_vigencia).
    base: los términos que se están contestando. Si no cambia ninguno, da error
    (para aceptarlos tal cual está el botón Aceptar).
    """

    beneficio = campo_beneficio()
    dirigido_a = campo_dirigido_a()
    vigencia_inicio = campo_fecha('Vigente desde')
    vigencia_fin = campo_fecha('Vigente hasta', 'El último día también cuenta.')
    nota = forms.CharField(
        label='Nota (opcional)', required=False, max_length=PropuestaCodigo.MAX_NOTA,
        widget=forms.Textarea(attrs={'rows': 3, 'maxlength': PropuestaCodigo.MAX_NOTA}),
        help_text=f'Máximo {PropuestaCodigo.MAX_NOTA} caracteres. Explica por qué propones '
                  'el cambio. No escribas datos de pacientes.',
        error_messages={'max_length': f'La nota puede tener hasta {PropuestaCodigo.MAX_NOTA} '
                                      'caracteres.'})

    AVISO_SIN_CAMBIOS = ('No cambiaste nada. Si estás de acuerdo con la propuesta, '
                         'usa el botón Aceptar.')

    def __init__(self, *args, base=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.base = base or {}

    def clean(self):
        datos = super().clean()
        revisar_vigencia(self, datos)
        if not self.errors and all(datos.get(campo) == self.base.get(campo)
                                   for campo in CAMPOS_NEGOCIABLES):
            raise forms.ValidationError(self.AVISO_SIN_CAMBIOS)
        return datos

    def terminos(self):
        return {campo: self.cleaned_data[campo] for campo in CAMPOS_NEGOCIABLES}


class CodigoCitaForm(forms.Form):
    """Campo opcional "Código de descuento" de Confirmar cita (RF-20).

    Solo limpia el texto (sin espacios y en mayúsculas). Si el código vale o no lo
    revisa promociones.revisar_codigo, que también cuenta los intentos fallidos.
    """

    codigo = forms.CharField(
        label='Código de descuento (opcional)', required=False,
        widget=forms.TextInput(attrs={'autocomplete': 'off', 'spellcheck': 'false',
                                      'autocapitalize': 'characters',
                                      'maxlength': CodigoDescuento.LARGO_MAX}),
        help_text='Si el especialista tiene una promoción, escribe su código. La app no '
                  'cobra: el beneficio lo aplica el especialista en tu consulta.')

    def clean_codigo(self):
        return normalizar_codigo(self.cleaned_data['codigo'])


class MensajeForm(forms.Form):
    """Caja de texto del chat (RF-09). Un solo campo: el texto.

    Quién escribe y en qué conversación NUNCA vienen del formulario: los pone la
    vista con request.user y la conversación de la dirección (ya revisada).
    CharField quita los espacios de los lados (strip): un mensaje vacío o de
    solo espacios queda vacío y da el error "Escribe un mensaje.".
    """

    texto = forms.CharField(
        label='Mensaje', max_length=Mensaje.MAX_TEXTO,
        # aria-describedby: el lector de pantalla lee el contador "0 / 1000 caracteres"
        widget=forms.Textarea(attrs={'rows': 2, 'maxlength': Mensaje.MAX_TEXTO,
                                     'placeholder': 'Escribe un mensaje',
                                     'aria-describedby': 'contador-mensaje'}),
        error_messages={
            'required': 'Escribe un mensaje.',
            'max_length': f'El mensaje puede tener hasta {Mensaje.MAX_TEXTO} caracteres.',
        })


class CambiarContrasenaForm(PasswordChangeForm):
    """Cambiar contraseña con sesión iniciada, con textos en "tú"."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['old_password'].label = 'Contraseña actual'
        self.fields['new_password1'].label = 'Contraseña nueva'
        self.fields['new_password1'].help_text = AYUDA_CONTRASENA
        self.fields['new_password2'].label = 'Confirma tu contraseña nueva'
        self.fields['new_password2'].help_text = 'Escríbela otra vez, igual que arriba.'


class EliminarCuentaForm(forms.Form):
    """Pide la contraseña antes de borrar, por si alguien dejó la sesión abierta."""

    password = forms.CharField(
        label='Escribe tu contraseña para confirmar',
        strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
    )

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario

    def clean_password(self):
        password = self.cleaned_data['password']
        if not self.usuario.check_password(password):
            raise forms.ValidationError('La contraseña no es correcta.')
        return password