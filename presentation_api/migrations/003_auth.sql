-- Accounts belong to the presentation root, not individual stores. Roles are
-- display metadata for this local presentation, not a production RBAC policy.
CREATE TABLE public.presentation_auth_users (
    id uuid PRIMARY KEY,
    root_workspace_id text NOT NULL
        REFERENCES public.presentation_workspaces(workspace_id) ON DELETE CASCADE,
    login text NOT NULL CHECK (login ~ '^[a-z0-9_-]{1,128}$'),
    display_name text NOT NULL CHECK (length(btrim(display_name)) BETWEEN 1 AND 200),
    role text NOT NULL CHECK (role IN ('owner', 'admin')),
    password_hash text NOT NULL,
    UNIQUE (root_workspace_id, login),
    UNIQUE (root_workspace_id, id)
);

CREATE TABLE public.presentation_auth_sessions (
    id uuid PRIMARY KEY,
    root_workspace_id text NOT NULL
        REFERENCES public.presentation_workspaces(workspace_id) ON DELETE CASCADE,
    token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[a-f0-9]{64}$'),
    active_user_id uuid,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (root_workspace_id, id),
    FOREIGN KEY (root_workspace_id, active_user_id)
        REFERENCES public.presentation_auth_users(root_workspace_id, id) ON DELETE CASCADE
);

CREATE TABLE public.presentation_auth_accounts (
    root_workspace_id text NOT NULL,
    session_id uuid NOT NULL,
    user_id uuid NOT NULL,
    authenticated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (session_id, user_id),
    FOREIGN KEY (root_workspace_id, session_id)
        REFERENCES public.presentation_auth_sessions(root_workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (root_workspace_id, user_id)
        REFERENCES public.presentation_auth_users(root_workspace_id, id) ON DELETE CASCADE
);

CREATE INDEX presentation_auth_accounts_user
    ON public.presentation_auth_accounts (root_workspace_id, user_id);
CREATE INDEX presentation_auth_sessions_active
    ON public.presentation_auth_sessions (root_workspace_id, active_user_id);
CREATE INDEX presentation_auth_sessions_expiry
    ON public.presentation_auth_sessions (expires_at);
