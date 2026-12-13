# Design

## Context

`HttpxUpstreamProxy.forward` (`gateway_app/infrastructure/adapters/identity_proxy.py`) hace `async with httpx.AsyncClient(...)` en cada llamada. Cada solicitud paga la construcción del cliente (incluido su contexto SSL, trabajo de CPU en el event loop del Gateway, que es de un solo proceso) y un *handshake* TCP nuevo. Con 1.000 usuarios concurrentes esa sobrecarga se acumula y el p95 de un `POST /holds` de otro evento sube a ~2 s (ver `proposal.md` y el issue #30).

Restricciones de lo que ya existe:
- El proxy es un adaptador de salida detrás de `UpstreamProxyPort` (arquitectura hexagonal); el router solo llama a `forward` y traduce `httpx.TimeoutException` a 504 y `httpx.HTTPError` a 503.
- Los tests construyen `HttpxUpstreamProxy(transports={...})` y `create_gateway_app(proxy=...)` sin ejecutar un `lifespan` real en la mayoría de los casos.
- Todos los upstreams corren `uvicorn` con sus valores por defecto: `timeout_keep_alive` de 5 s.
- Un `httpx.PoolTimeout` es un `httpx.TimeoutException`: si el pool se agota, el Gateway respondería 504.

## Goals / Non-Goals

**Goals:**
- Reutilizar conexiones por upstream y cerrarlas en el apagado.
- No cambiar el comportamiento observable: plazos, 503/504, headers, contrato.
- Dimensionar el pool para que no se agote (y no genere 504 espurios) durante la apertura de 1.000 usuarios.

**Non-Goals:**
- Cambiar `JWKSVerifier` o `InfrastructureChecker` (seguimiento aparte).
- Reintentos, *circuit breaker* o HTTP/2 hacia los upstreams.
- Cambiar el número de procesos o *workers* del Gateway.

## Decisions

**D1. Un `httpx.AsyncClient` por upstream, creado de forma perezosa.** `HttpxUpstreamProxy` guarda un diccionario `upstream → cliente` y crea el cliente en la primera llamada a ese upstream. Crearlo en el constructor obligaría a hacerlo fuera de un event loop en los tests; la creación perezosa no tiene `await` entre la consulta y la asignación, así que no hay carrera dentro de un loop de asyncio.
- *Alternativa descartada: un solo cliente compartido por todos los upstreams.* Mezclaría plazos distintos (5 s, 10 s, 3,5 s) y haría que un upstream lento agotara las conexiones de los demás. Un cliente por upstream aísla pools y deja el plazo como atributo del cliente.

**D2. El plazo de cada upstream se fija en su cliente** (`timeout=timeout_for(upstream)`), igual que hoy. Los *transports* inyectados se pasan al cliente de su upstream, de modo que los tests siguen funcionando sin cambios.

**D3. Límites del pool: `max_connections=200`, `max_keepalive_connections=100`, `keepalive_expiry=4.0` s.**
- 200 conexiones por upstream cubren la concurrencia de la apertura simulada con holgura; el valor por defecto de `httpx` (100) podría encolar solicitudes y convertir la espera en `PoolTimeout`, es decir, en 504.
- `keepalive_expiry` de 4 s es menor que el `timeout_keep_alive` de 5 s de `uvicorn`: el Gateway descarta la conexión antes de que el upstream la cierre y nunca envía por una conexión ya muerta (que se vería como un 503 intermitente).
- Se pueden ajustar con `GATEWAY_POOL_MAX_CONNECTIONS`, `GATEWAY_POOL_MAX_KEEPALIVE` y `GATEWAY_POOL_KEEPALIVE_EXPIRY_S`.

**D4. El cierre pasa por el puerto.** `UpstreamProxyPort` gana un `async def aclose(self) -> None` **no abstracto**, con implementación vacía por defecto, para que los dobles de prueba existentes no tengan que cambiar. `HttpxUpstreamProxy` lo implementa cerrando todos sus clientes. El `lifespan` de `main.py` llama `await upstream_proxy.aclose()` después del `yield`, también cuando el proxy se inyecta desde fuera.
- *Alternativa descartada: guardar los clientes en `app.state` y cerrarlos desde el lifespan.* Sacaría del adaptador la responsabilidad de sus propios recursos y obligaría al lifespan a conocer `httpx`.

**D5. No hay ADR nuevo.** Es un ajuste interno de un adaptador de salida: el Gateway sigue siendo el punto único de entrada (ADR 001), no cambian contextos ni contratos, y el cambio apunta a cumplir el presupuesto de latencia que ya fijan los ADR 003 y 012.

### Flujo sincrónico: reenvío con cliente persistente

```mermaid
sequenceDiagram
    participant C as Cliente
    participant G as Gateway (router)
    participant P as HttpxUpstreamProxy
    participant H as Cliente httpx del upstream
    participant T as Ticketing

    C->>G: POST /holds
    G->>P: forward("ticketing", ...)
    alt primera llamada a ese upstream
        P->>H: crear AsyncClient(timeout, limits)
    end
    P->>H: request(...)
    H->>T: reutiliza una conexión keep-alive del pool
    T-->>H: 201
    H-->>P: respuesta
    P-->>G: ProxyResponse
    G-->>C: 201
```

### Flujo de apagado

```mermaid
sequenceDiagram
    participant U as uvicorn
    participant L as lifespan
    participant P as HttpxUpstreamProxy
    participant H as Clientes httpx (uno por upstream)

    U->>L: shutdown
    L->>P: aclose()
    loop cada cliente creado
        P->>H: aclose()
    end
    P-->>L: listo
    L-->>U: apagado limpio
```

## Risks / Trade-offs

- **[Conexión inactiva cerrada por el upstream]** → `keepalive_expiry` (4 s) menor que el `keep-alive` de `uvicorn` (5 s) y escenario de prueba con pausa mayor que la expiración.
- **[Pool agotado → 504 espurio]** → 200 conexiones por upstream y límites configurables por variable de entorno; la prueba de apertura con 1.000 usuarios lo ejercita.
- **[El cambio no baja el p95 lo esperado]** → la hipótesis (cliente por solicitud) viene de una lectura del código, no de un perfil. Se verifica con la medición de `scripts/e2e_waiting_room.sh` antes de dar el change por bueno; si no baja de 400 ms, se investiga la causa real antes de mergear.
- **[Fuga de conexiones al apagar]** → `aclose()` en el `lifespan` y un test que verifica el cierre de cada cliente.
- **[Clientes creados fuera de un loop en tests]** → creación perezosa (D1).
