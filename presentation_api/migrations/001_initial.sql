CREATE TABLE public.presentation_workspaces (
    workspace_id text PRIMARY KEY,
    schema_version integer NOT NULL DEFAULT 1 CHECK (schema_version = 1),
    revision bigint NOT NULL CHECK (revision >= 1),
    read_models jsonb NOT NULL CHECK (jsonb_typeof(read_models) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE public.presentation_modules (
    workspace_id text NOT NULL REFERENCES public.presentation_workspaces ON DELETE CASCADE,
    module_name text NOT NULL CHECK (module_name IN (
        'manual', 'planning', 'settings', 'marketing', 'inventory', 'unit',
        'finance', 'organization', 'ai', 'imports', 'exports'
    )),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    revision bigint NOT NULL CHECK (revision >= 1),
    PRIMARY KEY (workspace_id, module_name)
);

CREATE TABLE public.presentation_mutations (
    workspace_id text NOT NULL REFERENCES public.presentation_workspaces ON DELETE CASCADE,
    mutation_id uuid NOT NULL,
    payload_hash text NOT NULL,
    revision bigint NOT NULL CHECK (revision >= 1),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, mutation_id)
);

-- Workspace identity replaces the legacy ClientAccount/worksheet ownership boundary.
CREATE TABLE public.presentation_cabinets (
    workspace_id text NOT NULL REFERENCES public.presentation_workspaces ON DELETE CASCADE,
    cabinet_id text NOT NULL,
    PRIMARY KEY (workspace_id, cabinet_id)
);

CREATE TABLE public.presentation_products (
    workspace_id text NOT NULL,
    product_id text NOT NULL,
    cabinet_id text NOT NULL,
    nm_id text NOT NULL,
    seller_article text NOT NULL,
    title text NOT NULL,
    active boolean,
    PRIMARY KEY (workspace_id, product_id),
    FOREIGN KEY (workspace_id, cabinet_id)
        REFERENCES public.presentation_cabinets ON DELETE CASCADE
);

CREATE TABLE public.presentation_variants (
    workspace_id text NOT NULL,
    variant_id text NOT NULL,
    product_id text NOT NULL,
    chrt_id text,
    size text,
    active boolean NOT NULL,
    cost numeric CHECK (cost >= 0 AND cost <> 'NaN'::numeric),
    cost_status text NOT NULL CHECK (cost_status IN ('available', 'restricted')),
    barcodes jsonb NOT NULL CHECK (jsonb_typeof(barcodes) = 'array'),
    PRIMARY KEY (workspace_id, variant_id),
    FOREIGN KEY (workspace_id, product_id)
        REFERENCES public.presentation_products ON DELETE CASCADE,
    CHECK (cost_status <> 'restricted' OR cost IS NULL)
);

-- Audit has only a workspace FK: deleting a variant/product cannot erase its history.
-- NUMERIC and nullable costs preserve the distinction between unknown and zero.
CREATE TABLE public.presentation_cost_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id text NOT NULL REFERENCES public.presentation_workspaces ON DELETE CASCADE,
    variant_id text NOT NULL,
    product_id text NOT NULL,
    cabinet_id text NOT NULL,
    nm_id text NOT NULL,
    chrt_id text,
    previous_cost numeric CHECK (previous_cost >= 0 AND previous_cost <> 'NaN'::numeric),
    cost numeric CHECK (cost >= 0 AND cost <> 'NaN'::numeric),
    event text NOT NULL CHECK (event IN ('created', 'changed', 'deleted')),
    revision bigint NOT NULL,
    mutation_id uuid,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (workspace_id, variant_id, revision)
);

CREATE INDEX presentation_variants_product ON public.presentation_variants (workspace_id, product_id);
CREATE INDEX presentation_history_variant ON public.presentation_cost_history (workspace_id, variant_id, revision);
