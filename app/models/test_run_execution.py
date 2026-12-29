#
# Copyright (c) 2023-2026 Project CHIP Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, Enum, ForeignKey, func, select
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.ext.orderinglist import ordering_list
from sqlalchemy.orm import Mapped, mapped_column, relationship, with_parent

from app.db.base_class import Base
from app.schemas.pics import PICS

from . import TestStateEnum
from .test_run_log_entry import TestRunLogEntry
from .test_suite_execution import TestSuiteExecution

if TYPE_CHECKING:
    from .operator import Operator  # noqa: F401
    from .project import Project  # noqa: F401
    from .test_run_config import TestRunConfig  # noqa: F401


class TestRunExecution(Base):
    __test__ = False  # Needed to indicate to PyTest that this is not a "test"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    state: Mapped[TestStateEnum] = mapped_column(
        Enum(TestStateEnum), nullable=False, default=TestStateEnum.PENDING
    )
    title: Mapped[str] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=datetime.now, nullable=False)
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    archived_at: Mapped[datetime | None]
    imported_at: Mapped[datetime | None]
    certification_mode: Mapped[bool] = mapped_column(default=False, nullable=False)

    description: Mapped[str | None] = mapped_column(default=None, nullable=True)

    # Execution-specific config (temporary, not persisted to project)
    execution_config: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True, default=None
    )

    # Execution-specific PICS (temporary, not persisted to project)
    execution_pics: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True, default=None
    )

    test_run_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("testrunconfig.id"), nullable=True
    )
    test_run_config: Mapped["TestRunConfig"] = relationship(
        "TestRunConfig", back_populates="test_run_executions"
    )
    log: Mapped[list["TestRunLogEntry"]] = relationship(
        TestRunLogEntry,
        back_populates="test_run_execution",
        order_by="TestRunLogEntry.seq",
        collection_class=ordering_list("seq"),
        cascade="all, delete-orphan",
        # A run can have hundreds of thousands of entries; let the foreign
        # key's ON DELETE CASCADE remove them in one statement instead of
        # loading the whole collection to issue a DELETE per row.
        passive_deletes=True,
    )

    test_suite_executions: Mapped[list["TestSuiteExecution"]] = relationship(
        TestSuiteExecution,
        back_populates="test_run_execution",
        uselist=True,
        order_by="TestSuiteExecution.execution_index",
        collection_class=ordering_list("execution_index"),
        cascade="all, delete-orphan",
    )
    operator_id: Mapped[int | None] = mapped_column(
        ForeignKey("operator.id"), nullable=True
    )
    operator: Mapped["Operator"] = relationship(
        "Operator", back_populates="test_run_executions"
    )
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), nullable=False)
    project: Mapped["Project"] = relationship(
        "Project", back_populates="test_run_executions"
    )

    def append_to_log(self, log_record: "TestRunLogEntry") -> None:
        self.log.append(log_record)

    @property
    def effective_pics(self) -> PICS:
        """PICS that were actually in effect for this execution.

        execution_pics is snapshotted from the project's PICS at creation
        time (see CRUDTestRunExecution.create), unless a temporary
        per-execution override was explicitly provided instead. Either way,
        this reflects what was configured when the run was created, not
        whatever the project's PICS happen to be now.

        The fallback to project.pics below only applies to executions
        created before this snapshotting was introduced (execution_pics
        left as None).
        """
        if self.execution_pics is not None:
            return PICS.parse_obj(self.execution_pics)
        return self.project.pics

    def test_suite_execution_by_public_id(
        self, public_id: str
    ) -> TestSuiteExecution | None:
        return self.obj_session().scalar(
            select(TestSuiteExecution)
            .where(with_parent(self, TestSuiteExecution.test_run_execution))
            .filter_by(public_id=public_id)
            .limit(1)
        )

    @hybrid_property
    def test_suite_execution_count(self) -> int:
        return (
            self.obj_session().scalar(
                select(func.count())
                .select_from(TestSuiteExecution)
                .filter(TestSuiteExecution.test_run_execution == self)
            )
            or 0
        )
