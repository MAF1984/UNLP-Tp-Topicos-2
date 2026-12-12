## ADDED Requirements

### Requirement: Listado paginado de órdenes propias
El sistema SHALL devolver con 200 en `GET /orders` solo las órdenes del cliente autenticado, de la más reciente a la más antigua, paginadas con `page` (>= 1, por defecto 1) y `page_size` (1 a 100, por defecto 20), con filtro opcional `status` y forma `{items, total, page, page_size}`. Cada elemento SHALL incluir `order_id`, `hold_id`, `event_id`, `status`, `total_minor`, `currency`, `created_at` y `version`, sin tickets, y la respuesta SHALL llevar `Cache-Control: private, no-store`.

#### Scenario: Primera página del cliente
- **GIVEN** un cliente con 25 órdenes y otro cliente con 3
- **WHEN** el primero envía `GET /orders?page=1&page_size=20`
- **THEN** responde 200 con 20 elementos, `total = 25`, `page = 1`, `page_size = 20`, todos propios y del más reciente al más antiguo

#### Scenario: Última página parcial
- **GIVEN** un cliente con 25 órdenes
- **WHEN** envía `GET /orders?page=2&page_size=20`
- **THEN** responde 200 con 5 elementos y `total = 25`

#### Scenario: Filtro por estado
- **GIVEN** un cliente con 2 órdenes `PAID` y 1 `FAILED`
- **WHEN** envía `GET /orders?status=PAID`
- **THEN** responde 200 con 2 elementos y `total = 2`

#### Scenario: Cliente sin órdenes
- **GIVEN** un cliente sin órdenes
- **WHEN** envía `GET /orders`
- **THEN** responde 200 con `items = []` y `total = 0`

#### Scenario: Parámetros de paginación inválidos
- **WHEN** un cliente envía `GET /orders?page=0` o `GET /orders?page_size=101` o `GET /orders?status=INEXISTENTE`
- **THEN** responde 422 con `code = "VALIDATION_ERROR"`

#### Scenario: Sin credenciales o rol incorrecto
- **WHEN** se envía `GET /orders` sin identidad válida, o con un rol distinto de `client`
- **THEN** responde 401 `UNAUTHENTICATED` o 403 `FORBIDDEN` respectivamente
