# Spec Delta

## ADDED Requirements

### Requirement: Opciones de filtro a partir de todos los eventos publicados
Los desplegables de ciudad y categoría de la Home SHALL incluir los valores de todos los eventos publicados, con independencia de la página y de los filtros aplicados.

#### Scenario: Ciudad que solo aparece en la segunda página
- **GIVEN** más de 20 eventos publicados y `Salta` presente solo a partir de la segunda página
- **WHEN** un visitante abre `/`
- **THEN** la web responde 200 y el desplegable de ciudad incluye `Salta`

#### Scenario: Filtro aplicado
- **WHEN** el visitante filtra por una ciudad
- **THEN** los desplegables siguen ofreciendo las demás ciudades y categorías publicadas

#### Scenario: Catálogo no disponible para las opciones
- **WHEN** falla la consulta con la que se arman las opciones
- **THEN** la Home responde 200 con las opciones por defecto y las de los eventos mostrados
