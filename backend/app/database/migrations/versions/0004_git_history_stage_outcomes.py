"""Add Git history statistics and enrichment stage outcomes."""

import sqlalchemy as sa
from alembic import op

revision = "0004_git_history"
down_revision = "0003_analysis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "git_file_stats",
        sa.Column("file_id", sa.Integer(), nullable=False),
        sa.Column("commit_count", sa.Integer(), nullable=False),
        sa.Column("lines_added", sa.Integer(), nullable=False),
        sa.Column("lines_removed", sa.Integer(), nullable=False),
        sa.Column("contributors", sa.Integer(), nullable=False),
        sa.Column("recent_commits", sa.Integer(), nullable=False),
        sa.Column("modification_frequency", sa.Float(), nullable=False),
        sa.Column("first_commit_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "commit_count >= 0 AND lines_added >= 0 AND lines_removed >= 0 "
            "AND contributors >= 0 AND recent_commits >= 0",
            name="ck_git_file_stats_nonnegative_counts",
        ),
        sa.CheckConstraint(
            "modification_frequency >= 0",
            name="ck_git_file_stats_modification_frequency",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files.id"],
            name="fk_git_file_stats_file_id_files",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("file_id"),
    )
    op.create_table(
        "repository_git_stats",
        sa.Column("analysis_id", sa.Integer(), nullable=False),
        sa.Column("commits_processed", sa.Integer(), nullable=False),
        sa.Column("commits_available", sa.Integer(), nullable=False),
        sa.Column("contributors", sa.Integer(), nullable=False),
        sa.Column("files_changed", sa.Integer(), nullable=False),
        sa.Column("history_truncated", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "commits_processed >= 0 AND commits_available >= 0 "
            "AND contributors >= 0 AND files_changed >= 0",
            name="ck_repository_git_stats_nonnegative_counts",
        ),
        sa.CheckConstraint(
            "commits_available >= commits_processed",
            name="ck_repository_git_stats_commits_available",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["analysis_runs.id"],
            name="fk_repository_git_stats_analysis_id_analysis_runs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("analysis_id"),
    )
    op.create_table(
        "repository_git_months",
        sa.Column("analysis_id", sa.Integer(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.SmallInteger(), nullable=False),
        sa.Column("commit_count", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "month >= 1 AND month <= 12",
            name="ck_repository_git_months_month",
        ),
        sa.CheckConstraint(
            "commit_count > 0",
            name="ck_repository_git_months_commit_count",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["repository_git_stats.analysis_id"],
            name="fk_repository_git_months_analysis_id_repository_git_stats",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("analysis_id", "year", "month"),
    )
    op.create_table(
        "stage_outcomes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("analysis_id", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.CheckConstraint(
            "stage IN ('git_history', 'dependencies', 'coverage')",
            name="ck_stage_outcomes_stage",
        ),
        sa.CheckConstraint(
            "outcome IN ('completed', 'failed')",
            name="ck_stage_outcomes_outcome",
        ),
        sa.CheckConstraint(
            "(outcome = 'completed' AND error_code IS NULL) OR "
            "(outcome = 'failed' AND error_code IS NOT NULL)",
            name="ck_stage_outcomes_error_code",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["analysis_runs.id"],
            name="fk_stage_outcomes_analysis_id_analysis_runs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "analysis_id",
            "stage",
            name="uq_stage_outcomes_analysis_id_stage",
        ),
    )


def downgrade() -> None:
    op.drop_table("stage_outcomes")
    op.drop_table("repository_git_months")
    op.drop_table("repository_git_stats")
    op.drop_table("git_file_stats")
