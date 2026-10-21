"""Long-lived administrative identity, independent of teaching enrollments."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import TimestampMixin


class Major(TimestampMixin, Base):
    __tablename__ = 'majors'
    __table_args__ = (
        UniqueConstraint('code', name='uq_major_code'),
        CheckConstraint("status IN ('active', 'archived')", name='ck_major_status'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default='active', server_default='active')


class AdministrativeClass(TimestampMixin, Base):
    __tablename__ = 'administrative_classes'
    __table_args__ = (
        UniqueConstraint('code', name='uq_administrative_class_code'),
        CheckConstraint('entry_year BETWEEN 1900 AND 9999', name='ck_administrative_class_year'),
        CheckConstraint("status IN ('active', 'archived')", name='ck_administrative_class_status'),
        Index('ix_administrative_classes_major_year', 'major_id', 'entry_year'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    major_id: Mapped[int] = mapped_column(ForeignKey('majors.id'))
    code: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(160))
    entry_year: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default='active', server_default='active')


class AdministrativeClassMembership(TimestampMixin, Base):
    __tablename__ = 'administrative_class_memberships'
    __table_args__ = (
        UniqueConstraint('active_student_id', name='uq_administrative_active_student'),
        CheckConstraint("status IN ('active', 'removed', 'transferred')", name='ck_administrative_member_status'),
        CheckConstraint(
            "(status = 'active' AND active_student_id IS NOT NULL AND active_student_id = student_id AND left_at IS NULL) "
            "OR (status <> 'active' AND active_student_id IS NULL AND left_at IS NOT NULL)",
            name='ck_administrative_member_active_key',
        ),
        Index('ix_administrative_member_class_status', 'administrative_class_id', 'status'),
        Index('ix_administrative_member_student', 'student_id'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    administrative_class_id: Mapped[int] = mapped_column(ForeignKey('administrative_classes.id'))
    student_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    active_student_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default='active', server_default='active')
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LegacyAdministrativeClassMapping(TimestampMixin, Base):
    __tablename__ = 'legacy_administrative_class_mappings'
    legacy_class_id: Mapped[int] = mapped_column(ForeignKey('teaching_classes.id'), primary_key=True)
    administrative_class_id: Mapped[int] = mapped_column(ForeignKey('administrative_classes.id'), index=True)
    confirmed_by_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    reason: Mapped[str] = mapped_column(String(500))


class AdministrativeMigrationPreview(TimestampMixin, Base):
    __tablename__ = 'administrative_migration_previews'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    selection: Mapped[dict] = mapped_column(JSON)
    snapshot_digest: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
