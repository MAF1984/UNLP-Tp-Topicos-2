# gateway-upstream-pooling Specification

## Purpose

Define cómo el API Gateway reutiliza las conexiones HTTP hacia sus microservicios internos y cómo libera esos recursos al apagarse, para que el proxy no degrade la latencia bajo carga.

## Requirements

### Requirement: Un cliente persistente por upstream
Mientras el Gateway esté en ejecución, cuando reenvíe una solicitud a un upstream, el Gateway SHALL usar un único cliente HTTP persistente de ese upstream, con pool de conexiones y *keep-alive*, en lugar de crear uno por solicitud. Los upstreams SHALL ser independientes entre sí: la saturación o la caída de uno no SHALL consumir conexiones de otro.

#### Scenario: Dos solicitudes al mismo upstream
- **GIVEN** un Gateway recién iniciado sin tráfico
- **WHEN** reenvía dos solicitudes seguidas a `catalog`
- **THEN** ambas usan el mismo cliente HTTP y solo se crea un cliente para `catalog`

#### Scenario: Upstreams distintos
- **WHEN** el Gateway reenvía una solicitud a `catalog` y otra a `ticketing`
- **THEN** cada una usa el cliente de su propio upstream y los dos clientes son distintos

### Requirement: Plazos y errores sin cambios
Cuando el Gateway reenvíe una solicitud, el Gateway SHALL aplicar el plazo propio de cada upstream (5 s por defecto, 10 s para `ticketing`, `RECOMMENDATION_TIMEOUT_S` para `recommendation`). Si el upstream rechaza la conexión, el Gateway SHALL responder HTTP 503 `UPSTREAM_UNAVAILABLE`; si excede el plazo, HTTP 504 `UPSTREAM_TIMEOUT`, sin exponer detalles internos.

#### Scenario: Plazo propio de ticketing
- **WHEN** el Gateway reenvía una solicitud a `ticketing`
- **THEN** el cliente de `ticketing` espera hasta 10 s y el de `catalog`, hasta 5 s

#### Scenario: Upstream caído
- **GIVEN** que el upstream `catalog` rechaza la conexión
- **WHEN** el Gateway reenvía una solicitud a `catalog`
- **THEN** responde HTTP 503 con `error.code = "UPSTREAM_UNAVAILABLE"` y la siguiente solicitud a `catalog` vuelve a intentar la conexión

#### Scenario: Upstream lento
- **GIVEN** que el upstream `catalog` no responde dentro de su plazo
- **WHEN** el Gateway reenvía una solicitud a `catalog`
- **THEN** responde HTTP 504 con `error.code = "UPSTREAM_TIMEOUT"`

### Requirement: Conexiones inactivas no se reutilizan vencidas
El Gateway SHALL descartar una conexión inactiva antes de que el upstream la cierre por su propio *keep-alive*, de modo que una solicitud nunca se envíe por una conexión que el upstream ya cerró.

#### Scenario: Pausa más larga que el keep-alive del upstream
- **GIVEN** una conexión reutilizada a `ticketing` y una pausa sin tráfico mayor que el tiempo de inactividad configurado
- **WHEN** llega la siguiente solicitud a `ticketing`
- **THEN** se abre una conexión nueva y la solicitud responde con normalidad, sin HTTP 503

### Requirement: Cierre de los clientes al apagarse
Cuando el Gateway se apague, el Gateway SHALL cerrar todos los clientes HTTP de sus upstreams y liberar sus conexiones, sin dejar conexiones abiertas ni avisos de recursos sin cerrar.

#### Scenario: Apagado con clientes creados
- **GIVEN** un Gateway que reenvió solicitudes a `catalog` y a `ticketing`
- **WHEN** la aplicación se apaga
- **THEN** los clientes de `catalog` y de `ticketing` quedan cerrados

#### Scenario: Apagado sin tráfico
- **GIVEN** un Gateway que no reenvió ninguna solicitud
- **WHEN** la aplicación se apaga
- **THEN** el apagado termina sin errores

### Requirement: Latencia del proxy bajo la apertura simulada
Mientras 1.000 usuarios virtuales se admiten desde la sala de espera, el Gateway SHALL mantener un p95 de `POST /holds` de un evento sin cola menor a 400 ms, medido con `scripts/e2e_waiting_room.sh`.

#### Scenario: Apertura con 1.000 usuarios
- **GIVEN** un evento con cola y otro sin cola, ambos publicados por el Gateway
- **WHEN** 1.000 usuarios entran a la cola del primero a la vez y se compra en el segundo
- **THEN** el p95 de `POST /holds` del evento sin cola es menor a 400 ms
