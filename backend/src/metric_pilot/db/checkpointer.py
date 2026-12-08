"""Async PostgreSQL LangGraph checkpoint saver built over SQLAlchemy + asyncpg."""

from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from sqlalchemy import delete, desc, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import CheckpointModel, CheckpointWriteModel


class PostgresCheckpointSaver(BaseCheckpointSaver[str]):
    """Async PostgreSQL checkpointer reusing MetricPilot's asyncpg connection pool."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        *,
        serde: SerializerProtocol | None = None,
    ) -> None:
        super().__init__(serde=serde)
        self.db_manager = db_manager

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = get_checkpoint_id(config)

        async with self.db_manager.session() as session:
            stmt = select(CheckpointModel).where(
                CheckpointModel.thread_id == thread_id,
                CheckpointModel.checkpoint_ns == checkpoint_ns,
            )
            if checkpoint_id:
                stmt = stmt.where(CheckpointModel.checkpoint_id == checkpoint_id)
            else:
                stmt = stmt.order_by(desc(CheckpointModel.checkpoint_id)).limit(1)

            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return None

            write_rows = (
                await session.execute(
                    select(CheckpointWriteModel)
                    .where(
                        CheckpointWriteModel.thread_id == thread_id,
                        CheckpointWriteModel.checkpoint_ns == checkpoint_ns,
                        CheckpointWriteModel.checkpoint_id == row.checkpoint_id,
                    )
                    .order_by(CheckpointWriteModel.task_id, CheckpointWriteModel.idx)
                )
            ).scalars().all()

        checkpoint: Checkpoint = self.serde.loads_typed(
            (row.checkpoint_type, row.checkpoint_blob)
        )
        metadata: CheckpointMetadata = self.serde.loads_typed(
            (row.metadata_type, row.metadata_blob)
        )
        pending_writes = [
            (
                w.task_id,
                w.channel,
                self.serde.loads_typed((w.value_type, w.value_blob)),
            )
            for w in write_rows
        ]
        parent_config: RunnableConfig | None = (
            {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": row.parent_checkpoint_id,
                }
            }
            if row.parent_checkpoint_id
            else None
        )
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": row.checkpoint_id,
                }
            },
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=pending_writes,
        )

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        del new_versions
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        parent_checkpoint_id = config["configurable"].get("checkpoint_id")
        checkpoint_id = str(checkpoint["id"])

        cp_type, cp_blob = self.serde.dumps_typed(checkpoint)
        meta_type, meta_blob = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )

        stmt = (
            pg_insert(CheckpointModel)
            .values(
                thread_id=thread_id,
                checkpoint_ns=checkpoint_ns,
                checkpoint_id=checkpoint_id,
                parent_checkpoint_id=parent_checkpoint_id,
                checkpoint_type=cp_type,
                checkpoint_blob=cp_blob,
                metadata_type=meta_type,
                metadata_blob=meta_blob,
            )
            .on_conflict_do_update(
                index_elements=["thread_id", "checkpoint_ns", "checkpoint_id"],
                set_={
                    "parent_checkpoint_id": parent_checkpoint_id,
                    "checkpoint_type": cp_type,
                    "checkpoint_blob": cp_blob,
                    "metadata_type": meta_type,
                    "metadata_blob": meta_blob,
                },
            )
        )
        async with self.db_manager.session() as session:
            async with session.begin():
                await session.execute(stmt)

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        del task_path
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = str(config["configurable"]["checkpoint_id"])

        if not writes:
            return

        async with self.db_manager.session() as session:
            async with session.begin():
                for idx, (channel, value) in enumerate(writes):
                    mapped_idx = WRITES_IDX_MAP.get(channel, idx)
                    val_type, val_blob = self.serde.dumps_typed(value)
                    base_stmt = pg_insert(CheckpointWriteModel).values(
                        thread_id=thread_id,
                        checkpoint_ns=checkpoint_ns,
                        checkpoint_id=checkpoint_id,
                        task_id=task_id,
                        idx=mapped_idx,
                        channel=channel,
                        value_type=val_type,
                        value_blob=val_blob,
                    )
                    if mapped_idx >= 0:
                        stmt = base_stmt.on_conflict_do_nothing(
                            index_elements=[
                                "thread_id",
                                "checkpoint_ns",
                                "checkpoint_id",
                                "task_id",
                                "idx",
                            ]
                        )
                    else:
                        stmt = base_stmt.on_conflict_do_update(
                            index_elements=[
                                "thread_id",
                                "checkpoint_ns",
                                "checkpoint_id",
                                "task_id",
                                "idx",
                            ],
                            set_={
                                "channel": channel,
                                "value_type": val_type,
                                "value_blob": val_blob,
                            },
                        )
                    await session.execute(stmt)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        async with self.db_manager.session() as session:
            stmt = select(CheckpointModel).order_by(desc(CheckpointModel.checkpoint_id))
            if config is not None:
                thread_id = str(config["configurable"]["thread_id"])
                stmt = stmt.where(CheckpointModel.thread_id == thread_id)
                if "checkpoint_ns" in config["configurable"]:
                    stmt = stmt.where(
                        CheckpointModel.checkpoint_ns == str(config["configurable"]["checkpoint_ns"])
                    )
                if checkpoint_id := get_checkpoint_id(config):
                    stmt = stmt.where(CheckpointModel.checkpoint_id == checkpoint_id)
            if before is not None:
                if before_id := get_checkpoint_id(before):
                    stmt = stmt.where(CheckpointModel.checkpoint_id < before_id)

            rows = (await session.execute(stmt)).scalars().all()

            yielded = 0
            for row in rows:
                metadata: CheckpointMetadata = self.serde.loads_typed(
                    (row.metadata_type, row.metadata_blob)
                )
                if filter and not all(metadata.get(k) == v for k, v in filter.items()):
                    continue

                write_rows = (
                    await session.execute(
                        select(CheckpointWriteModel)
                        .where(
                            CheckpointWriteModel.thread_id == row.thread_id,
                            CheckpointWriteModel.checkpoint_ns == row.checkpoint_ns,
                            CheckpointWriteModel.checkpoint_id == row.checkpoint_id,
                        )
                        .order_by(CheckpointWriteModel.task_id, CheckpointWriteModel.idx)
                    )
                ).scalars().all()
                checkpoint: Checkpoint = self.serde.loads_typed(
                    (row.checkpoint_type, row.checkpoint_blob)
                )
                pending_writes = [
                    (
                        w.task_id,
                        w.channel,
                        self.serde.loads_typed((w.value_type, w.value_blob)),
                    )
                    for w in write_rows
                ]
                parent_config: RunnableConfig | None = (
                    {
                        "configurable": {
                            "thread_id": row.thread_id,
                            "checkpoint_ns": row.checkpoint_ns,
                            "checkpoint_id": row.parent_checkpoint_id,
                        }
                    }
                    if row.parent_checkpoint_id
                    else None
                )
                yield CheckpointTuple(
                    config={
                        "configurable": {
                            "thread_id": row.thread_id,
                            "checkpoint_ns": row.checkpoint_ns,
                            "checkpoint_id": row.checkpoint_id,
                        }
                    },
                    checkpoint=checkpoint,
                    metadata=metadata,
                    parent_config=parent_config,
                    pending_writes=pending_writes,
                )
                yielded += 1
                if limit is not None and yielded >= limit:
                    break

    async def adelete_thread(self, thread_id: str) -> None:
        async with self.db_manager.session() as session:
            async with session.begin():
                await session.execute(
                    delete(CheckpointWriteModel).where(
                        CheckpointWriteModel.thread_id == thread_id
                    )
                )
                await session.execute(
                    delete(CheckpointModel).where(CheckpointModel.thread_id == thread_id)
                )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        raise NotImplementedError("Use async checkpointer methods")

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        raise NotImplementedError("Use async checkpointer methods")

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        raise NotImplementedError("Use async checkpointer methods")

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        raise NotImplementedError("Use async checkpointer methods")
