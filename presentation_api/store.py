import hashlib
import json

from presentation_api.backup import validate_backup_path, write_bootstrap_backup
from presentation_api.errors import PresentationError
from presentation_api.models import MAX_REVISION, CommitRequest, SeedDocument, canonical_json
from presentation_api.projections import project_manual


def not_seeded():
    return PresentationError(503, "workspace_not_seeded", "Seed this workspace with the local CLI before use.")


class PresentationStore:
    def __init__(self, pool, workspace_id: str):
        self.pool = pool
        self.workspace_id = workspace_id

    async def bootstrap(self):
        async with self.pool.acquire() as connection:
            # One MVCC snapshot prevents mixing the old revision and new module rows.
            async with connection.transaction(isolation="repeatable_read", readonly=True):
                row = await connection.fetchrow("""
                    SELECT schema_version, revision, read_models
                    FROM public.presentation_workspaces WHERE workspace_id=$1
                """, self.workspace_id)
                if row is None:
                    raise not_seeded()
                modules = await connection.fetch("""
                    SELECT module_name, document FROM public.presentation_modules
                    WHERE workspace_id=$1 ORDER BY module_name
                """, self.workspace_id)
                return {
                    "schema_version": row["schema_version"], "revision": row["revision"],
                    "modules": {item["module_name"]: json.loads(item["document"]) for item in modules},
                    "read_models": json.loads(row["read_models"]),
                }

    async def _write_modules(self, connection, modules, revision):
        await connection.executemany("""
            INSERT INTO public.presentation_modules(workspace_id,module_name,document,revision)
            VALUES ($1,$2,$3::jsonb,$4)
            ON CONFLICT (workspace_id,module_name)
            DO UPDATE SET document=EXCLUDED.document, revision=EXCLUDED.revision
        """, [(self.workspace_id, key, canonical_json(value), revision) for key, value in modules.items()])

    async def seed(self, document: SeedDocument):
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow("""
                    INSERT INTO public.presentation_workspaces(workspace_id,revision,read_models)
                    VALUES ($1,1,$2::jsonb) ON CONFLICT DO NOTHING RETURNING revision
                """, self.workspace_id, canonical_json(document.read_models))
                if row is None:
                    revision = await connection.fetchval(
                        "SELECT revision FROM public.presentation_workspaces WHERE workspace_id=$1",
                        self.workspace_id,
                    )
                    return {"inserted": False, "revision": revision}
                await self._write_modules(connection, document.modules, 1)
                await project_manual(connection, self.workspace_id, document.modules["manual"], 1, None)
                return {"inserted": True, "revision": 1}

    async def refresh_read_models(self, document: SeedDocument, expected_revision: int, backup_file, *, apply_modules=False):
        if type(expected_revision) is not int or not 0 <= expected_revision < MAX_REVISION:
            raise ValueError("Expected revision must be a nonnegative safe integer below the limit")
        backup_file = validate_backup_path(backup_file)
        models = canonical_json(document.read_models)
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow("""
                    SELECT schema_version, revision, read_models, read_models=$2::jsonb AS unchanged
                    FROM public.presentation_workspaces WHERE workspace_id=$1 FOR UPDATE
                """, self.workspace_id, models)
                if row is None:
                    raise not_seeded()
                if row["revision"] != expected_revision:
                    raise PresentationError(409, "revision_conflict", "Workspace changed; reload before saving again.")
                modules = await connection.fetch("""
                    SELECT module_name, document FROM public.presentation_modules
                    WHERE workspace_id=$1 ORDER BY module_name
                """, self.workspace_id)
                snapshot = {
                    "schema_version": row["schema_version"], "revision": row["revision"],
                    "modules": {item["module_name"]: json.loads(item["document"]) for item in modules},
                    "read_models": json.loads(row["read_models"]),
                }
                changed_modules = {
                    key: value for key, value in document.modules.items()
                    if apply_modules and canonical_json(value) != canonical_json(snapshot["modules"].get(key))
                }
                # Hold the same lock as commit until the backup is durable and the
                # replacement commits. A backup failure must precede any DB update.
                write_bootstrap_backup(backup_file, snapshot)
                if row["unchanged"] and not changed_modules:
                    return {"changed": False, "revision": row["revision"]}
                revision = row["revision"] + 1
                if changed_modules:
                    await self._write_modules(connection, changed_modules, revision)
                    if "manual" in changed_modules:
                        await project_manual(connection, self.workspace_id, changed_modules["manual"], revision, None)
                await connection.execute("""
                    UPDATE public.presentation_workspaces
                    SET read_models=$2::jsonb, revision=$3, updated_at=clock_timestamp()
                    WHERE workspace_id=$1
                """, self.workspace_id, models, revision)
                return {"changed": True, "revision": revision}

    async def commit(self, request: CommitRequest):
        payload_hash = hashlib.sha256(canonical_json({
            "expected_revision": request.expected_revision, "modules": request.modules,
        }).encode("utf-8")).hexdigest()
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                current = await connection.fetchval("""
                    SELECT revision FROM public.presentation_workspaces
                    WHERE workspace_id=$1 FOR UPDATE
                """, self.workspace_id)
                if current is None:
                    raise not_seeded()
                previous = await connection.fetchrow("""
                    SELECT payload_hash,revision FROM public.presentation_mutations
                    WHERE workspace_id=$1 AND mutation_id=$2
                """, self.workspace_id, request.mutation_id)
                if previous is not None:
                    if previous["payload_hash"] != payload_hash:
                        raise PresentationError(409, "mutation_id_reused", "Mutation ID was already used with a different payload.")
                    return {"revision": previous["revision"]}
                if current != request.expected_revision:
                    raise PresentationError(409, "revision_conflict", "Workspace changed; reload before saving again.")
                revision = current + 1
                await self._write_modules(connection, request.modules, revision)
                if "manual" in request.modules:
                    await project_manual(connection, self.workspace_id, request.modules["manual"], revision, request.mutation_id)
                await connection.execute("""
                    UPDATE public.presentation_workspaces
                    SET revision=$2, updated_at=clock_timestamp() WHERE workspace_id=$1
                """, self.workspace_id, revision)
                await connection.execute("""
                    INSERT INTO public.presentation_mutations(workspace_id,mutation_id,payload_hash,revision)
                    VALUES ($1,$2,$3,$4)
                """, self.workspace_id, request.mutation_id, payload_hash, revision)
                return {"revision": revision}
