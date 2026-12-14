# Spec Delta

## MODIFIED Requirements

### Requirement: Renovación del access token con lock por sesión
La web SHALL renovar el access token con `POST /auth/refresh` antes de que venza (margen de 30 segundos) o cuando esté vencido, serializando la renovación con un lock distribuido en Redis por sesión y releyendo la sesión dentro del lock, de modo que dos requests simultáneos de una misma sesión (incluso atendidos por distintos workers) provoquen una sola rotación del refresh token.

#### Scenario: Dos requests concurrentes con el token vencido
- **GIVEN** una sesión con el access token vencido
- **WHEN** llegan dos requests simultáneos de esa sesión
- **THEN** el Gateway recibe una sola llamada a `POST /auth/refresh`
- **AND** ambos requests se atienden con el nuevo access token

#### Scenario: Refresh rechazado
- **GIVEN** una sesión cuyo refresh token es rechazado con 401
- **WHEN** la web intenta renovar
- **THEN** destruye la sesión y redirige al login con el aviso de que la sesión expiró

### Requirement: Navegación según el rol
La web SHALL mostrar en el encabezado el email y el tipo de la cuenta activa y solo los enlaces de su rol: un cliente ve "Mi reserva" y "Mis tickets"; un organizador ve "Mis eventos" y "Nuevo evento"; y un administrador ve el tipo "Administrador" y el enlace "Administración".

#### Scenario: Navegación del organizador
- **GIVEN** un usuario que inició sesión como `event_owner`
- **WHEN** abre el inicio
- **THEN** el encabezado muestra su email con el tipo "Organizador" y los enlaces "Mis eventos" y "Nuevo evento", y no muestra "Mi reserva", "Mis tickets" ni "Administración"

#### Scenario: Navegación del cliente
- **GIVEN** un usuario que inició sesión como `client`
- **WHEN** abre el inicio
- **THEN** el encabezado muestra su email con el tipo "Cliente" y los enlaces "Mi reserva" y "Mis tickets", y no muestra los del organizador ni "Administración"

#### Scenario: Navegación del administrador
- **GIVEN** un usuario que inició sesión como `admin`
- **WHEN** abre el inicio
- **THEN** el encabezado muestra su email con el tipo "Administrador" y el enlace "Administración", y no muestra los enlaces de compra ni de organizador

### Requirement: Acceso por rol en la web
La web SHALL redirigir al login a quien acceda sin sesión a una página protegida, SHALL mostrar un 403 propio al acceder a una página de otro rol y SHALL permitir el inicio de sesión del rol `admin` redirigiendo al panel `/admin` por defecto.

#### Scenario: Página protegida sin sesión
- **GIVEN** un visitante sin sesión
- **WHEN** abre la página de sus tickets o `/admin`
- **THEN** la web redirige al login

#### Scenario: Cliente accede al panel de owner
- **GIVEN** un usuario con rol `client`
- **WHEN** abre el panel de eventos del owner
- **THEN** la web responde 403 con un mensaje claro

#### Scenario: Cliente u organizador accede al panel admin
- **GIVEN** un usuario con rol `client` o `event_owner`
- **WHEN** abre `/admin`
- **THEN** la web responde 403 con un mensaje claro

#### Scenario: Login de un admin
- **GIVEN** credenciales válidas de un usuario `admin`
- **WHEN** envía el formulario de login
- **THEN** la web crea la sesión con rol `admin` sin exponer tokens al navegador y redirige a `/admin`
