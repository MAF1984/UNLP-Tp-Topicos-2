# web-security-hardening Specification

## Purpose

Define el endurecimiento de seguridad, concurrencia multi-worker y calidad de ByteTicket Web (ADR 015): protección CSRF por sesión en todas las mutaciones HTTP con rotación en cambios de sesión, cabeceras de seguridad estándar, lock distribuido en Redis para renovación concurrente de tokens y análisis estático con cobertura de `src/frontend/web_app` en SonarCloud.

## Requirements

### Requirement: Protección CSRF en mutaciones HTTP
La web SHALL generar un token CSRF criptográficamente seguro por sesión de servidor y SHALL validarlo en tiempo constante en toda solicitud HTTP que modifica estado (`POST`, `PUT`, `PATCH`, `DELETE`), aceptándolo en el campo de formulario `csrf_token` o en la cabecera `X-CSRF-Token`. Ante ausencia o invalidez del token SHALL rechazar con HTTP 403 (`CSRF_INVALID`) sin invocar al API Gateway. Además, la web SHALL rotar el token CSRF al iniciar sesión y al cerrar sesión.

#### Scenario: Formulario válido incluye token CSRF y procede
- **GIVEN** una sesión con un token CSRF generado y renderizado en un formulario HTML
- **WHEN** el usuario envía el `POST` incluyendo ese `csrf_token`
- **THEN** la web valida el token y ejecuta la acción normalmente

#### Scenario: Mutación sin token CSRF o con token adulterado
- **WHEN** llega una solicitud `POST`, `PUT`, `PATCH` o `DELETE` sin `csrf_token` ni `X-CSRF-Token` válidos
- **THEN** la web responde HTTP 403 con código `CSRF_INVALID` y no invoca al API Gateway

#### Scenario: Petición HTMX con cabecera X-CSRF-Token
- **WHEN** un cliente HTMX envía una mutación (`POST`, `PUT`, `PATCH` o `DELETE`) con la cabecera `X-CSRF-Token` igual al token de la sesión
- **THEN** la web acepta la solicitud y procesa la mutación

#### Scenario: Rotación del token CSRF al iniciar y cerrar sesión
- **GIVEN** una sesión anónima con un token CSRF inicial `T0`
- **WHEN** el usuario inicia sesión exitosamente y posteriormente cierra sesión
- **THEN** el token CSRF de la sesión autenticada `T1` es distinto de `T0`, y el token posterior al logout `T2` es distinto de `T1`
- **AND** una mutación enviada con el token anterior `T0` es rechazada con HTTP 403 `CSRF_INVALID`

### Requirement: Cabeceras de seguridad HTTP en respuestas web
La web SHALL incluir las cabeceras `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY` y `Content-Security-Policy: frame-ancestors 'none'` en sus respuestas HTTP para mitigar *MIME sniffing*, fuga de *referer* y *clickjacking*.

#### Scenario: Página web incluye cabeceras de seguridad estándar
- **WHEN** un visitante o usuario autenticado solicita cualquier página HTML de la web
- **THEN** la respuesta incluye `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY` y `Content-Security-Policy: frame-ancestors 'none'`

### Requirement: Lock distribuido en Redis para renovación multi-worker
La capa de sesiones SHALL serializar la renovación del access token por sesión mediante un lock distribuido en Redis con TTL superior al timeout del Gateway y liberación atómica verificando pertenencia del dueño, evitando dobles rotaciones entre múltiples workers. Si no logra adquirir el lock dentro del tiempo de espera máximo, SHALL responder HTTP 503 sin invocar `POST /auth/refresh`.

#### Scenario: Dos workers concurrentes con la misma sesión y token vencido
- **GIVEN** dos procesos o instancias independientes compartiendo el mismo Redis y una sesión cuyo access token está vencido
- **WHEN** ambos atienden en paralelo un request autenticado de esa sesión
- **THEN** solo uno adquiere el lock y llama a `POST /auth/refresh`, y el segundo relee el nuevo access token desde Redis sin invocar un segundo refresh

#### Scenario: Liberación segura del lock ante expiración previa
- **GIVEN** un worker que perdió la propiedad del lock en Redis porque expiró y fue adquirido por otro worker
- **WHEN** el primer worker finaliza su operación e intenta liberar el lock
- **THEN** la liberación atómica verifica el dueño y no borra el lock perteneciente al segundo worker

#### Scenario: Timeout al esperar el lock de renovación
- **GIVEN** un lock de renovación retenido en Redis para una sesión durante más tiempo que el límite de espera configurado
- **WHEN** llega otro request de esa sesión que requiere renovar el access token
- **THEN** la web responde HTTP 503 con un mensaje claro y el `request_id`, y no llama a `POST /auth/refresh` sin poseer el lock

### Requirement: Análisis estático y cobertura de src/frontend en SonarCloud
El proyecto SHALL incluir `src/frontend/web_app` en el análisis estático de SonarCloud (retirando `src/frontend/**` de `sonar.exclusions` y manteniendo excluidos `src/frontend/tests/**` y `src/frontend/scripts/**`), y el pipeline de CI SHALL generar y adjuntar el reporte de cobertura del frontend con rutas relativas a la raíz del repositorio (`src/frontend/web_app/...`) para su evaluación en el Quality Gate.

#### Scenario: Configuración de SonarCloud incluye el frontend
- **WHEN** se inspecciona `sonar-project.properties`
- **THEN** `src/frontend/**` no figura en `sonar.exclusions`, `src/frontend/web_app` está cubierto en `sonar.sources` y `sonar.python.coverage.reportPaths` incluye el reporte de cobertura del frontend

#### Scenario: Pipeline de CI genera y adjunta cobertura del frontend
- **WHEN** se ejecuta el workflow de CI en un pull request
- **THEN** los tests del frontend generan `coverage-frontend.xml` con rutas relativas a la raíz (`src/frontend/web_app/...`) y el reporte se sube junto con `coverage.xml` para el análisis de SonarCloud
