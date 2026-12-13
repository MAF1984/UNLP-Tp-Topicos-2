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
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'reco_svc') THEN
        CREATE ROLE reco_svc LOGIN PASSWORD 'reco_svc_pass';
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

-- Recommendation: dueño operativo del esquema reco (ADR 001 / ADR 007)
REVOKE ALL ON SCHEMA reco FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA reco TO reco_svc;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA reco TO reco_svc;
ALTER DEFAULT PRIVILEGES IN SCHEMA reco
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO reco_svc;
ALTER DEFAULT PRIVILEGES FOR ROLE reco_svc IN SCHEMA reco
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO reco_svc;
ALTER ROLE reco_svc SET search_path = reco;
