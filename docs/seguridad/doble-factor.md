# Verificación en dos pasos del administrador

Solo para cuentas que pueden entrar al panel interno (staff o superusuario). Pacientes,
especialistas, Soporte y Marketing no cambian.

## Antes de empezar

- Instala en tu celular una app de autenticación: Google Authenticator, Microsoft
  Authenticator o Authy (cualquiera que use códigos de 6 dígitos sirve).
- Tu `.env` debe tener `DOCUMENTOS_CLAVE`: la semilla del código se guarda cifrada con ella.
  Si después cambias esa clave, tendrás que volver a activar el doble factor
  (`python manage.py quitar_doble_factor <usuario>`).
- La hora del celular y de la computadora deben ser automáticas (los códigos cambian cada
  30 segundos).

## Activarlo, paso a paso

1. Trae la rama y prepara el proyecto:
   ```powershell
   venv\Scripts\activate
   pip install -r requirements.txt     # instala pyotp y qrcode
   python manage.py migrate
   python manage.py runserver
   ```
2. Abre `http://127.0.0.1:8000/entrar/` y entra con tu usuario y contraseña de administrador.
3. Physio te manda a **"Activa la verificación en dos pasos"**.
4. En la app del celular: agregar cuenta → escanear código QR → escanea el de la pantalla.
   Si la cámara no lo lee, escribe a mano la clave que aparece debajo del QR.
5. La app muestra "Physio" con un código de 6 dígitos. Escríbelo en la caja **Código** y
   pulsa **Activar**.
6. Aparecen **10 códigos de respaldo**. Guárdalos (impresos o en un gestor de contraseñas).
   **No se vuelven a mostrar.** Pulsa **Ir al panel de administración**.

## Cada vez que entres

1. Usuario y contraseña, como siempre.
2. Al abrir el panel: **"Verificación en dos pasos"** → escribe el código de la app.
3. El código se vuelve a pedir si cierras sesión o si la sesión vence por inactividad (30 min).

## Si algo sale mal

| Problema | Qué hacer |
| --- | --- |
| "El código no es correcto o ya se usó" | Espera el siguiente código (cada código sirve una sola vez). Revisa que la hora del celular sea automática |
| "Hiciste demasiados intentos" | 5 códigos malos bloquean 15 minutos esa cuenta |
| Perdiste el celular | Entra con un código de respaldo. Luego, arriba a la derecha del panel, **Códigos de respaldo → Generar códigos nuevos**, y vuelve a activar la app (paso de abajo) |
| Perdiste el celular **y** los códigos | En la computadora del servidor: `python manage.py quitar_doble_factor <usuario>`. Al entrar al panel te pedirá activarlo de nuevo. Queda anotado en el registro de seguridad |
| Celular nuevo | Corre `quitar_doble_factor` con tu usuario y actívalo de nuevo con el QR nuevo |

## Qué se guarda (y qué no)

- La semilla de los códigos, **cifrada** (tabla `usuarios_doblefactor`).
- El último periodo de 30 s usado, para que un código no sirva dos veces.
- De los códigos de respaldo, solo su huella SHA-256 y si ya se usaron.
- En el registro de seguridad: activación, códigos correctos e incorrectos (sin el código).
