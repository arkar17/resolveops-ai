-- Version 1. Orders, payments and delivery events of a fictional commerce system.
-- The service's role, commerce_app, can only read, and only what its client may see.

CREATE TABLE schema_versions (
    version integer PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

-- Which client may read which organization. A signed token is not enough without a row here.
CREATE TABLE client_organizations (
    client_id text NOT NULL,
    org_id text NOT NULL,
    PRIMARY KEY (client_id, org_id)
);

CREATE TABLE orders (
    org_id text NOT NULL,
    order_id text NOT NULL,
    placed_at timestamptz NOT NULL,
    promised_delivery_date date NOT NULL,
    fulfilment_status text NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (org_id, order_id)
);

CREATE TABLE payments (
    org_id text NOT NULL,
    payment_id text NOT NULL,
    order_id text NOT NULL,
    status text NOT NULL,
    status_reason text,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (org_id, payment_id),
    UNIQUE (org_id, order_id)
);

CREATE TABLE delivery_events (
    org_id text NOT NULL,
    event_id text NOT NULL,
    order_id text NOT NULL,
    type text NOT NULL,
    occurred_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    location text,
    proof_of_delivery_ref text,
    PRIMARY KEY (org_id, event_id)
);
CREATE INDEX delivery_events_order ON delivery_events (org_id, order_id, occurred_at);

ALTER TABLE client_organizations ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_grants ON client_organizations FOR SELECT TO commerce_app
    USING (client_id = current_setting('commerce.client_id', true));

DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['orders', 'payments', 'delivery_events'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', name);
        EXECUTE format(
            'CREATE POLICY own_organization ON %I FOR SELECT TO commerce_app USING ('
            'org_id = current_setting(''commerce.org_id'', true)'
            ' AND org_id IN (SELECT g.org_id FROM client_organizations g))', name);
    END LOOP;
END $$;

GRANT SELECT ON schema_versions, client_organizations, orders, payments, delivery_events
    TO commerce_app;
INSERT INTO schema_versions (version) VALUES (1);
