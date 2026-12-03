# Cambiar (rotar) la clave de cifrado `DOCUMENTOS_CLAVE`

`DOCUMENTOS_CLAVE` cifra en el disco las fotos del título y la cédula, las imágenes de
incidencias y reportes, y en la base la semilla del doble factor. Cámbiala si crees que
alguien la vio (se subió por error, se compartió por chat, se perdió una USB con el
`.env`) o cuando el equipo decida renovarla.

## Cómo funciona, en sencillo

1. En el `.env` pones **dos** claves: la vieja en `DOCUMENTOS_CLAVE_ANTERIOR` y una nueva en
   `DOCUMENTOS_CLAVE`.
2. Mientras estén las dos, la app **lee con cualquiera** de las dos y **guarda siempre con
   la nueva** (`MultiFernet` en `usuarios/almacen.py`). Nada deja de verse.
3. `python manage.py rotar_clave_documentos` abre cada cosa con la clave vieja, la cifra con
   la nueva y comprueba que la nueva la abre igual antes de reemplazarla.
4. Cuando el comando dice `Con error: 0`, ya nada depende de la clave vieja: se borra del `.env`.

Si se corta a la mitad no se pierde nada: cada archivo se escribe primero en un temporal
(`nombre.rotando`) y se cambia por el original de un solo paso; las semillas se cambian
todas juntas en una transacción. Basta con volver a correr el comando: lo que ya tiene la
clave nueva se salta.

## Pasos exactos (Windows, PowerShell, en la carpeta del proyecto)

1. **Detén el servidor** (Ctrl + C en la terminal de `runserver` o `servir`). Así nadie sube
   ni abre archivos mientras cambias el `.env`.

2. **Activa el entorno virtual:**

   ```powershell
   venv\Scripts\activate
   ```

3. **Haz un respaldo** (por si acaso; queda cifrado con la clave vieja):

   ```powershell
   python manage.py respaldar
   ```

4. **Genera la clave nueva** y cópiala:

   ```powershell
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

5. **Edita el `.env`** (con el Bloc de notas o VS Code; no lo subas ni lo compartas):
   - Agrega una línea `DOCUMENTOS_CLAVE_ANTERIOR=` y pega ahí **la clave que tenías** en
     `DOCUMENTOS_CLAVE`.
   - En `DOCUMENTOS_CLAVE=` pega **la clave nueva** del paso 4.
   - Guarda el archivo.

   Guarda también una copia de las dos claves en tu gestor de contraseñas.

6. **Simulacro** (no cambia nada, solo cuenta):

   ```powershell
   python manage.py rotar_clave_documentos --simulacro
   ```

   Debe terminar con `Con error: 0`. Si hay errores, **no sigas**: lee los mensajes (casi
   siempre es que `DOCUMENTOS_CLAVE_ANTERIOR` no es la clave correcta).

7. **Rotación de verdad:**

   ```powershell
   python manage.py rotar_clave_documentos
   ```

   Al final dice cuántos rotó y cuántos fallaron, por ejemplo:
   `TOTAL. Rotados: 12. Ya tenían la clave nueva: 0. Sin cifrar: 0. Con error: 0.`
   Si se cortó o hubo errores, corrígelos y **vuelve a correr el mismo comando**.

8. **Comprueba:** corre el comando otra vez. Debe decir `Rotados: 0` y `Con error: 0`
   (todo tiene ya la clave nueva).

9. **Quita la clave anterior del `.env`:** borra la línea `DOCUMENTOS_CLAVE_ANTERIOR=...` y
   guarda.

10. **Arranca el servidor** y abre, como administrador, un documento de verificación y una
    imagen de incidencia. Entra al panel con tu código del doble factor. Si todo se ve,
    terminaste. `python manage.py check` ya no muestra el aviso `usuarios.W003`.

## Cuándo quitar la clave anterior

- **Del `.env`:** en cuanto `rotar_clave_documentos` (sin `--simulacro`) termine con
  `Con error: 0` (paso 9). Mientras siga ahí, `python manage.py check` y `runserver`
  muestran el aviso `usuarios.W003` para recordártelo. Dejarla más tiempo no rompe nada,
  pero quien vea el `.env` tendría también la clave vieja.
- **Si hubo errores:** **no** la quites. Lo que no se rotó sigue cifrado con la vieja y,
  sin ella, no se podría abrir.
- **De tu gestor de contraseñas:** guárdala hasta que se borren los respaldos hechos
  antes del cambio (14 días con la configuración normal de `respaldar`). Esos respaldos
  siguen cifrados con la clave vieja; para restaurar uno, pon la clave vieja en
  `DOCUMENTOS_CLAVE` (ver `respaldos.md`).

## Qué pasa si...

- **"no abre con ninguna de las dos claves":** el archivo está cifrado con una tercera clave
  o está dañado. No se tocó. Revisa si tienes otra clave guardada. Si es una foto de
  verificación, el especialista puede volver a enviarla.
- **Una semilla del doble factor da error:** esa cuenta no podrá entrar al panel con su
  app. `python manage.py quitar_doble_factor <usuario>` y que la vuelva a activar.
- **"Sin cifrar":** son archivos de antes de que existiera el cifrado. Corre
  `python manage.py cifrar_documentos`; se cifran con la clave nueva.
