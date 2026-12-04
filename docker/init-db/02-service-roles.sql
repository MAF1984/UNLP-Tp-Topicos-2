-- =====================================================================
-- Roles por servicio - Ticketera Virtual (change 03-ticketing-checkout)
-- Database-per-Service lógico (ADR 001): cada rol accede solo a su esquema.
-- Contraseñas de DESARROLLO; en otros entornos se inyectan por secretos.
-- init-db corre solo al crear el volumen; por eso el servicio db-roles de
-- docker-compose.yml vuelve a ejecutar este archivo en cada arranque.
-- Debe seguir siendo idempotente.
-- =====================================================================

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ticketing_svc') THEN
        CREATE ROLE ticketing_svc LOGIN PASSWORD 'ticketing_dev_pw';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'payments_svc') THEN
        CREATE ROLE payments_svc LOGIN PASSWORD 'payments_dev_pw';
    END IF;
END
$$;

-- Ningún rol de servicio usa el esquema público
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- Ticketing: dueño operativo del esquema ticketing
REVOKE ALL ON SCHEMA ticketing FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA ticketing TO ticketing_svc;
ALTER DEFAULT PRIVILEGES FOR ROLE ticketing_svc IN SCHEMA ticketing
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ticketing_svc;
ALTER ROLE ticketing_svc SET search_path = ticketing;

-- Payments: dueño operativo del esquema payments
REVOKE ALL ON SCHEMA payments FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA payments TO payments_svc;
ALTER DEFAULT PRIVILEGES FOR ROLE payments_svc IN SCHEMA payments
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO payments_svc;
ALTER ROLE payments_svc SET search_path = payments;
