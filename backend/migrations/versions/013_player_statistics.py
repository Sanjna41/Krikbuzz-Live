"""Add fictional demo roster identities and delivery player attribution.

Existing deliveries are deliberately left unattributed.  Nullable columns keep
legacy history honest while new demo innings can persist grounded player facts.
"""
from alembic import op
import sqlalchemy as sa


revision = "013_player_statistics"
down_revision = "012_summary_watermark_baseline"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "teams",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False, unique=True),
        sa.Column("is_fictional", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "players",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("team_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("is_fictional", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("team_id", "name", name="uq_players_team_name"),
        sa.UniqueConstraint("team_id", "id", name="uq_players_team_id"),
    )
    op.create_table(
        "match_players",
        sa.Column("id", sa.String(length=96), primary_key=True),
        sa.Column("match_id", sa.String(length=64), nullable=False),
        sa.Column("team_id", sa.String(length=64), nullable=False),
        sa.Column("player_id", sa.String(length=64), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("batting_order", sa.Integer(), nullable=True),
        sa.Column("bowling_order", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["match_id"], ["matches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["team_id", "player_id"], ["players.team_id", "players.id"],
                                name="fk_match_players_team_player"),
        sa.UniqueConstraint("match_id", "player_id", name="uq_match_players_match_player"),
        sa.UniqueConstraint("match_id", "side", "batting_order", name="uq_match_players_batting_order"),
        sa.UniqueConstraint("match_id", "side", "bowling_order", name="uq_match_players_bowling_order"),
        sa.CheckConstraint("side IN ('team_a', 'team_b')", name="ck_match_players_side"),
        sa.CheckConstraint("batting_order IS NULL OR batting_order BETWEEN 1 AND 11",
                           name="ck_match_players_batting_order"),
        sa.CheckConstraint("bowling_order IS NULL OR bowling_order BETWEEN 1 AND 11",
                           name="ck_match_players_bowling_order"),
    )

    # Both teams and all player names explicitly identify themselves as fictional.
    op.execute("""
        INSERT INTO teams (id, name, is_fictional)
        SELECT 'demo-team-a', 'Fictional Demo Royals', true
         WHERE EXISTS (SELECT 1 FROM matches WHERE id = 'demo' AND is_demo = true)
        ON CONFLICT (id) DO NOTHING
    """)
    op.execute("""
        INSERT INTO teams (id, name, is_fictional)
        SELECT 'demo-team-b', 'Fictional Demo Strikers', true
         WHERE EXISTS (SELECT 1 FROM matches WHERE id = 'demo' AND is_demo = true)
        ON CONFLICT (id) DO NOTHING
    """)
    for side, team_id, team_code in (
        ("team_a", "demo-team-a", "royals"),
        ("team_b", "demo-team-b", "strikers"),
    ):
        op.execute(sa.text("""
            INSERT INTO players (id, team_id, name, is_fictional)
            SELECT :team_code || '-player-' || lpad(n::text, 2, '0'), :team_id,
                   'Fictional Demo ' || initcap(:team_code) || ' Player ' || lpad(n::text, 2, '0'), true
              FROM generate_series(1, 11) AS n
             WHERE EXISTS (SELECT 1 FROM matches WHERE id = 'demo' AND is_demo = true)
            ON CONFLICT (id) DO NOTHING
        """).bindparams(team_id=team_id, team_code=team_code))
        op.execute(sa.text("""
            INSERT INTO match_players (id, match_id, team_id, player_id, side, batting_order, bowling_order)
            SELECT 'demo-' || :team_code || '-roster-' || lpad(n::text, 2, '0'),
                   'demo', :team_id,
                   :team_code || '-player-' || lpad(n::text, 2, '0'), :side, n, n
              FROM generate_series(1, 11) AS n
             WHERE EXISTS (SELECT 1 FROM matches WHERE id = 'demo' AND is_demo = true)
            ON CONFLICT (match_id, player_id) DO NOTHING
        """).bindparams(team_id=team_id, team_code=team_code, side=side))

    for name in ("striker_id", "non_striker_id", "bowler_id", "dismissed_player_id"):
        op.add_column("balls", sa.Column(name, sa.String(length=64), nullable=True))
    op.add_column("balls", sa.Column("batter_faced", sa.Boolean(), nullable=True))
    op.add_column("balls", sa.Column("bowler_credited_wicket", sa.Boolean(), nullable=True))
    for name, player_column in (
        ("fk_balls_striker_match_player", "striker_id"),
        ("fk_balls_non_striker_match_player", "non_striker_id"),
        ("fk_balls_bowler_match_player", "bowler_id"),
        ("fk_balls_dismissed_match_player", "dismissed_player_id"),
    ):
        op.create_foreign_key(name, "balls", "match_players", ["match_id", player_column],
                              ["match_id", "player_id"])
    op.create_check_constraint(
        "ck_balls_batting_pair", "balls",
        "(striker_id IS NULL AND non_striker_id IS NULL) OR "
        "(striker_id IS NOT NULL AND non_striker_id IS NOT NULL AND striker_id <> non_striker_id)",
    )
    op.create_check_constraint(
        "ck_balls_batter_faced_attribution", "balls",
        "(striker_id IS NULL AND batter_faced IS NULL) OR "
        "(striker_id IS NOT NULL AND batter_faced IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_balls_bowler_wicket_attribution", "balls",
        "(bowler_id IS NULL AND bowler_credited_wicket IS NULL) OR "
        "(bowler_id IS NOT NULL AND bowler_credited_wicket IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_balls_dismissed_player", "balls",
        "dismissed_player_id IS NULL OR (is_wicket AND striker_id IS NOT NULL "
        "AND non_striker_id IS NOT NULL AND "
        "(dismissed_player_id = striker_id OR dismissed_player_id = non_striker_id))",
    )
    op.create_check_constraint("ck_balls_credited_wicket_is_wicket", "balls",
                               "bowler_credited_wicket IS NOT TRUE OR is_wicket")
    op.create_check_constraint("ck_balls_known_wicket_dismissal", "balls",
                               "striker_id IS NULL OR NOT is_wicket OR dismissed_player_id IS NOT NULL")
    op.create_index("ix_balls_match_innings_striker", "balls", ["match_id", "innings", "striker_id"])
    op.create_index("ix_balls_match_innings_bowler", "balls", ["match_id", "innings", "bowler_id"])


def downgrade():
    op.drop_index("ix_balls_match_innings_bowler", table_name="balls")
    op.drop_index("ix_balls_match_innings_striker", table_name="balls")
    for name in (
        "ck_balls_known_wicket_dismissal", "ck_balls_credited_wicket_is_wicket",
        "ck_balls_dismissed_player", "ck_balls_bowler_wicket_attribution",
        "ck_balls_batter_faced_attribution", "ck_balls_batting_pair",
    ):
        op.drop_constraint(name, "balls", type_="check")
    for name in (
        "fk_balls_dismissed_match_player", "fk_balls_bowler_match_player",
        "fk_balls_non_striker_match_player", "fk_balls_striker_match_player",
    ):
        op.drop_constraint(name, "balls", type_="foreignkey")
    for name in ("bowler_credited_wicket", "batter_faced", "dismissed_player_id",
                 "bowler_id", "non_striker_id", "striker_id"):
        op.drop_column("balls", name)
    op.drop_table("match_players")
    op.drop_table("players")
    op.drop_table("teams")
