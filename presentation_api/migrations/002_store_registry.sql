CREATE TABLE public.presentation_store_registry (
    root_workspace_id text NOT NULL
        REFERENCES public.presentation_workspaces(workspace_id) ON DELETE CASCADE,
    store_id text NOT NULL CHECK (store_id ~ '^[A-Za-z0-9_-]{1,128}$'),
    workspace_id text NOT NULL
        REFERENCES public.presentation_workspaces(workspace_id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 200),
    PRIMARY KEY (root_workspace_id, store_id),
    -- The public default must always mean the configured root workspace.
    CHECK (store_id <> root_workspace_id OR workspace_id = root_workspace_id)
);

CREATE INDEX presentation_store_registry_target
    ON public.presentation_store_registry (workspace_id);
