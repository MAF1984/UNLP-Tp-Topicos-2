# web-session-auth Specification (Delta)

## Purpose

Define el registro, el inicio y cierre de sesión de la web demo y cómo se conserva la identidad del usuario sin exponer tokens al navegador, incluyendo la renovación segura del access token.

## ADDED Requirements

### Requirement: Registro de usuarios
La web SHALL permitir registrarse como `client` o `event_owner` mediante `POST /auth/register` del Gateway, y MUST NOT ofrecer el rol `admin`. Tras un registro exitoso SHALL llevar al usuario a iniciar sesión.

#### Scenario: Registro exitoso de un cliente
- **GIVEN** el formulario de registro con email válido, contraseña de al menos 10 caracteres y rol `client`
- **WHEN** el usuario lo envía y el Gateway responde 201
- **THEN** la web redirige al login con un aviso de cuenta creada

#### Scenario: Email ya registrado
- **GIVEN** un email existente
- **WHEN** el Gateway responde 409
- **THEN** la web vuelve a mostrar el formulario con el mensaje de que el email ya está registrado

#### Scenario: Contraseña inválida
- **WHEN** el Gateway responde 422 por una contraseña de menos de 10 caracteres
- **THEN** la web vuelve a mostrar el formulario con el error de validación y conserva el email ingresado

### Requirement: Inicio de sesión con sesión de servidor
La web SHALL autenticar con `POST /auth/login`, guardar el par de tokens y el rol (obtenido con `GET /auth/me`) en una sesión de servidor identificada por una cookie opaca `HttpOnly` y `SameSite=Lax`, y MUST NOT enviar al navegador ningún access ni refresh token.

#### Scenario: Login exitoso
- **GIVEN** credenciales válidas de un cliente
- **WHEN** el usuario envía el formulario de login
- **THEN** la web crea la sesión, la cookie de sesión es `HttpOnly` y ninguna respuesta contiene el texto de un JWT ni del refresh token
- **AND** redirige al listado de eventos

#### Scenario: Credenciales inválidas
- **WHEN** el Gateway responde 401 al login
- **THEN** la web muestra un mensaje de credenciales inválidas y no crea sesión

#### Scenario: Cuenta bloqueada
- **WHEN** el Gateway responde 429 con `Retry-After: 60`
- **THEN** la web muestra que la cuenta está bloqueada temporalmente e indica los segundos de espera

### Requirement: Renovación del access token con lock por sesión
La web SHALL renovar el access token con `POST /auth/refresh` antes de que venza (margen de 30 segundos) o cuando esté vencido, serializando la renovación con un lock por sesión y releyendo la sesión dentro del lock, de modo que dos requests simultáneos de una misma sesión provoquen una sola rotación del refresh token.

#### Scenario: Dos requests concurrentes con el token vencido
- **GIVEN** una sesión con el access token vencido
- **WHEN** llegan dos requests simultáneos de esa sesión
- **THEN** el Gateway recibe una sola llamada a `POST /auth/refresh`
- **AND** ambos requests se atienden con el nuevo access token

#### Scenario: Refresh rechazado
- **GIVEN** una sesión cuyo refresh token es rechazado con 401
- **WHEN** la web intenta renovar
- **THEN** destruye la sesión y redirige al login con el aviso de que la sesión expiró

### Requirement: Cierre de sesión
La web SHALL cerrar la sesión llamando a `POST /auth/logout` del Gateway con el refresh token y SHALL destruir la sesión de servidor aunque esa llamada falle.

#### Scenario: Logout con el Gateway disponible
- **GIVEN** un usuario con sesión
- **WHEN** hace logout
- **THEN** la web llama a `POST /auth/logout`, destruye la sesión y redirige al listado público

#### Scenario: Logout con el Gateway caído
- **GIVEN** un usuario con sesión y el Gateway sin respuesta
- **WHEN** hace logout
- **THEN** la sesión de servidor se destruye igualmente y el usuario ve el listado público sin sesión

### Requirement: Acceso por rol en la web
La web SHALL redirigir al login a quien acceda sin sesión a una página protegida, SHALL mostrar un 403 propio al acceder a una página de otro rol y, para un usuario `admin`, SHALL informar que el rol no está soportado en esta demo sin crear sesión.

#### Scenario: Página protegida sin sesión
- **GIVEN** un visitante sin sesión
- **WHEN** abre la página de sus tickets
- **THEN** la web redirige al login

#### Scenario: Cliente accede al panel de owner
- **GIVEN** un usuario con rol `client`
- **WHEN** abre el panel de eventos del owner
- **THEN** la web responde 403 con un mensaje claro

#### Scenario: Login de un admin
- **GIVEN** credenciales válidas de un usuario `admin`
- **WHEN** envía el formulario de login
- **THEN** la web informa que el rol admin no está soportado en esta demo
- **AND** no queda ninguna sesión creada
