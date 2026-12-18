from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("alter table usage add column provider text not null default 'sarvam'")
    op.execute("alter table usage drop constraint usage_service_model_provider_id_key")
    op.execute("alter table usage add unique(provider,service,model,provider_id)")


def downgrade():
    op.execute("alter table usage drop column provider")
    op.execute("alter table usage add unique(service,model,provider_id)")
