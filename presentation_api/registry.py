"""Root-scoped public store bindings; workspace existence alone grants no access."""

import re

from presentation_api.errors import PresentationError

IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")


def store_not_found():
    return PresentationError(404, "store_not_found", "Store is not registered for this presentation.")


class StoreRegistry:
    def __init__(self, pool, root_workspace_id: str):
        if not IDENTIFIER.fullmatch(root_workspace_id):
            raise ValueError("Invalid presentation root identifier")
        self.pool = pool
        self.root_workspace_id = root_workspace_id

    async def list_stores(self):
        rows = await self.pool.fetch("""
            SELECT store_id, name FROM public.presentation_store_registry
            WHERE root_workspace_id=$1 ORDER BY store_id
        """, self.root_workspace_id)
        root = {"id": self.root_workspace_id, "name": self.root_workspace_id}
        additional = []
        for row in rows:
            item = {"id": row["store_id"], "name": row["name"]}
            if row["store_id"] == self.root_workspace_id:
                root = item
            else:
                additional.append(item)
        return {"default_id": self.root_workspace_id, "items": [root, *additional]}

    async def resolve(self, store_id: str | None):
        if store_id is None or store_id == self.root_workspace_id:
            return self.root_workspace_id
        if not IDENTIFIER.fullmatch(store_id):
            raise store_not_found()
        workspace = await self.pool.fetchval("""
            SELECT workspace_id FROM public.presentation_store_registry
            WHERE root_workspace_id=$1 AND store_id=$2
        """, self.root_workspace_id, store_id)
        if workspace is None:
            raise store_not_found()
        return workspace

    async def register(self, store_id: str, workspace_id: str, name: str):
        if not IDENTIFIER.fullmatch(store_id) or not IDENTIFIER.fullmatch(workspace_id):
            raise ValueError("Invalid presentation store or workspace identifier")
        name = name.strip()
        if not 1 <= len(name) <= 200 or "\x00" in name:
            raise ValueError("Store name must contain 1 to 200 characters")
        name.encode("utf-8")
        if store_id == self.root_workspace_id and workspace_id != self.root_workspace_id:
            raise ValueError("The root store cannot reference another workspace")
        # The conditional upsert serializes competing registrations without ever
        # replacing a binding. A same-binding retry may update the display name.
        registered = await self.pool.fetchval("""
            INSERT INTO public.presentation_store_registry AS existing
                (root_workspace_id,store_id,workspace_id,name)
            VALUES ($1,$2,$3,$4)
            ON CONFLICT (root_workspace_id,store_id) DO UPDATE SET name=EXCLUDED.name
            WHERE existing.workspace_id=EXCLUDED.workspace_id
            RETURNING store_id
        """, self.root_workspace_id, store_id, workspace_id, name)
        if registered is None:
            raise PresentationError(409, "store_binding_conflict", "Store is already bound to another workspace.")
        return {"registered": True, "id": registered}
