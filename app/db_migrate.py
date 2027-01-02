"""Idempotent runtime schema migration helper for SQLite and MySQL."""

import os
import secrets
from sqlalchemy import inspect, text
from app import db

DEFAULT_GROQ_API_KEY = os.environ.get('GROQ_API_KEY', '')

# Columns on user (name -> (sqlite_def, mysql_def))
USER_COLUMNS = {
    'role': ("VARCHAR(16) DEFAULT 'USER'", "VARCHAR(16) DEFAULT 'USER'"),
    'is_admin': ('BOOLEAN DEFAULT 0', 'TINYINT(1) DEFAULT 0'),
    'is_active_account': ('BOOLEAN DEFAULT 1', 'TINYINT(1) DEFAULT 1'),
    'approval_status': ("VARCHAR(16) DEFAULT 'APPROVED'", "VARCHAR(16) DEFAULT 'APPROVED'"),
    'approval_note': ("VARCHAR(255) DEFAULT ''", "VARCHAR(255) DEFAULT ''"),
    'approved_at': ('DATETIME', 'DATETIME'),
    'approved_by_id': ('INTEGER', 'INT'),
    'plan': ("VARCHAR(20) DEFAULT 'TRIAL'", "VARCHAR(20) DEFAULT 'TRIAL'"),
    'plan_expires_at': ('DATETIME', 'DATETIME'),
    'paper_thb': ('FLOAT DEFAULT 100000.0', 'DOUBLE DEFAULT 100000.0'),
    'paper_holdings_json': ("TEXT DEFAULT '{}'", 'TEXT'),
    'paper_state_json': ("TEXT DEFAULT '{}'", 'TEXT'),
    'webhook_token': ("VARCHAR(64) DEFAULT ''", "VARCHAR(64) DEFAULT ''"),
    'notify_telegram_token': ("VARCHAR(512) DEFAULT ''", "VARCHAR(512) DEFAULT ''"),
    'notify_telegram_chat_id': ("VARCHAR(64) DEFAULT ''", "VARCHAR(64) DEFAULT ''"),
    'notify_discord_webhook': ("VARCHAR(512) DEFAULT ''", "VARCHAR(512) DEFAULT ''"),
    'line_user_id': ("VARCHAR(64) DEFAULT ''", "VARCHAR(64) DEFAULT ''"),
    'line_link_code': ("VARCHAR(20) DEFAULT ''", "VARCHAR(20) DEFAULT ''"),
    'line_link_expires_at': ('DATETIME', 'DATETIME'),
    'line_notify_trades': ('BOOLEAN DEFAULT 1', 'TINYINT(1) DEFAULT 1'),
    'line_notify_morning': ('BOOLEAN DEFAULT 1', 'TINYINT(1) DEFAULT 1'),
    'line_notify_evening': ('BOOLEAN DEFAULT 1', 'TINYINT(1) DEFAULT 1'),
    'session_version': ('INTEGER DEFAULT 1', 'INT DEFAULT 1'),
    'created_at': ('DATETIME', 'DATETIME'),
    'display_name': ("VARCHAR(80) DEFAULT ''", "VARCHAR(80) DEFAULT ''"),
    'bio': ("VARCHAR(280) DEFAULT ''", "VARCHAR(280) DEFAULT ''"),
    'avatar_color': ("VARCHAR(24) DEFAULT '#1F5FA8'", "VARCHAR(24) DEFAULT '#1F5FA8'"),
    'avatar_url': ("VARCHAR(255) DEFAULT ''", "VARCHAR(255) DEFAULT ''"),
    'cover_theme': ("VARCHAR(32) DEFAULT 'ocean'", "VARCHAR(32) DEFAULT 'ocean'"),
    'cover_url': ("VARCHAR(255) DEFAULT ''", "VARCHAR(255) DEFAULT ''"),
    'trading_style': ("VARCHAR(48) DEFAULT 'Smart DCA'", "VARCHAR(48) DEFAULT 'Smart DCA'"),
    'location': ("VARCHAR(64) DEFAULT ''", "VARCHAR(64) DEFAULT ''"),
    'is_public_profile': ('BOOLEAN DEFAULT 1', 'TINYINT(1) DEFAULT 1'),
    'daily_max_loss_pct': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'referral_code': ("VARCHAR(16) DEFAULT ''", "VARCHAR(16) DEFAULT ''"),
    'referred_by_id': ('INTEGER', 'INT'),
    'email': ("VARCHAR(120) DEFAULT ''", "VARCHAR(120) DEFAULT ''"),
    'email_verified': ('BOOLEAN DEFAULT 1', 'TINYINT(1) DEFAULT 1'),
    'email_verified_at': ('DATETIME', 'DATETIME'),
    'email_otp_hash': ("VARCHAR(256) DEFAULT ''", "VARCHAR(256) DEFAULT ''"),
    'email_otp_expires_at': ('DATETIME', 'DATETIME'),
    'email_otp_sent_at': ('DATETIME', 'DATETIME'),
    'terms_accepted_at': ('DATETIME', 'DATETIME'),
    'credit_balance': ('INTEGER DEFAULT 0', 'INT DEFAULT 0'),
    'monthly_credit_grant_at': ('DATETIME', 'DATETIME'),
}

# Columns on trade_settings (name -> (sqlite_def, mysql_def))
TRADE_SETTINGS_COLUMNS = {
    'dca_amount': ('FLOAT', 'DOUBLE'),
    'dca_interval': ('VARCHAR(20)', 'VARCHAR(20)'),
    'dca_time': ('VARCHAR(20)', 'VARCHAR(20)'),
    'target_percent': ('FLOAT', 'DOUBLE'),
    'rebalance_threshold': ('FLOAT', 'DOUBLE'),
    'budget': ('FLOAT', 'DOUBLE'),
    'rebalance_mode': ("VARCHAR(20) DEFAULT 'percent'", "VARCHAR(20) DEFAULT 'percent'"),
    'rebalance_basket': ("TEXT DEFAULT ''", 'TEXT'),
    'current_asset_qty': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'current_cash_qty': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'timeframe': ("VARCHAR(10) DEFAULT '1D'", "VARCHAR(10) DEFAULT '1D'"),
    'period_1': ('INTEGER', 'INT'),
    'period_2': ('INTEGER', 'INT'),
    'period_3': ('INTEGER', 'INT'),
    'buy_threshold': ('FLOAT', 'DOUBLE'),
    'sell_threshold': ('FLOAT', 'DOUBLE'),
    'risk_level': ("VARCHAR(16) DEFAULT 'LOW'", "VARCHAR(16) DEFAULT 'LOW'"),
    'timeframe_horizon': ("VARCHAR(16) DEFAULT 'LONG'", "VARCHAR(16) DEFAULT 'LONG'"),
    'stop_loss_pct': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'take_profit_pct': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'trailing_stop_pct': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'grid_lower': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'grid_upper': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'grid_levels': ('INTEGER DEFAULT 5', 'INT DEFAULT 5'),
    'paper_mode': ('BOOLEAN DEFAULT 0', 'TINYINT(1) DEFAULT 0'),
    'last_entry_price': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'highest_price_since_entry': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'cooldown_minutes': ('INTEGER DEFAULT 15', 'INT DEFAULT 15'),
    'ai_confidence_min': ('FLOAT DEFAULT 70.0', 'DOUBLE DEFAULT 70.0'),
    'ai_model': ("VARCHAR(64) DEFAULT 'openai/gpt-oss-120b'", "VARCHAR(64) DEFAULT 'openai/gpt-oss-120b'"),
    'last_ai_reason': ("TEXT DEFAULT ''", 'TEXT'),
    'custom_rules_json': ("TEXT DEFAULT ''", 'TEXT'),
    'wallet_id': ('INTEGER', 'INT'),
    'max_allocation_thb': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'used_allocation_thb': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'safety_order_count': ('INTEGER DEFAULT 0', 'INT DEFAULT 0'),
    'safety_order_step_pct': ('FLOAT DEFAULT 2.0', 'DOUBLE DEFAULT 2.0'),
    'safety_order_volume_scale': ('FLOAT DEFAULT 1.5', 'DOUBLE DEFAULT 1.5'),
    'safety_orders_filled': ('INTEGER DEFAULT 0', 'INT DEFAULT 0'),
    'sizing_mode': ("VARCHAR(20) DEFAULT 'FIXED'", "VARCHAR(20) DEFAULT 'FIXED'"),
    'wallet_deploy_pct': ('FLOAT DEFAULT 100.0', 'DOUBLE DEFAULT 100.0'),
    'deploy_topup_in_trend': ('BOOLEAN DEFAULT 1', 'TINYINT(1) DEFAULT 1'),
    'next_run_time': ('DATETIME', 'DATETIME'),
    'last_run': ('DATETIME', 'DATETIME'),
}

# Columns on trade_history (name -> (sqlite_def, mysql_def))
TRADE_HISTORY_COLUMNS = {
    'strategy_id': ('INTEGER', 'INT'),
    'is_paper': ('BOOLEAN DEFAULT 0', 'TINYINT(1) DEFAULT 0'),
    'ai_reason': ("TEXT DEFAULT ''", 'TEXT'),
    'gross_cost': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'net_cost': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'fee_thb': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'realized_pnl_thb': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
}

# Columns on wallet_account (name -> (sqlite_def, mysql_def))
WALLET_ACCOUNT_COLUMNS = {
    'strategy_id': ('INTEGER', 'INT'),
    'held_symbol': ("VARCHAR(20) DEFAULT ''", "VARCHAR(20) DEFAULT ''"),
    'held_qty': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'holdings_json': ("TEXT DEFAULT '{}'", 'TEXT'),
    'cost_basis_thb': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'total_deposited_thb': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'total_fees_thb': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
    'realized_pnl_thb': ('FLOAT DEFAULT 0.0', 'DOUBLE DEFAULT 0.0'),
}

# Columns on social_notification (name -> (sqlite_def, mysql_def))
SOCIAL_NOTIFICATION_COLUMNS = {
    'target_url': ("VARCHAR(180) DEFAULT ''", "VARCHAR(180) DEFAULT ''"),
}

# Columns on social_post (name -> (sqlite_def, mysql_def))
SOCIAL_POST_COLUMNS = {
    'image_url': ("VARCHAR(255) DEFAULT NULL", "VARCHAR(255) DEFAULT NULL"),
    'is_pinned': ('BOOLEAN DEFAULT 0', 'TINYINT(1) DEFAULT 0'),
    'shared_strategy_json': ("TEXT DEFAULT ''", 'TEXT'),
    'edited_at': ('DATETIME', 'DATETIME'),
}

# MySQL column widenings needed for encrypted keys & [PAPER] labels
MYSQL_WIDEN_COLUMNS = [
    ('user', 'bitkub_api_key', 512, 'VARCHAR(512)'),
    ('user', 'bitkub_api_secret', 512, 'VARCHAR(512)'),
    ('user', 'notify_telegram_token', 512, 'VARCHAR(512)'),
    ('trade_settings', 'strategy_type', 32, 'VARCHAR(32) NOT NULL'),
    ('trade_history', 'strategy_label', 64, 'VARCHAR(64)'),
]


def _add_missing_columns(app, inspector, existing_tables, table_name, columns_map, is_mysql):
    if table_name not in existing_tables:
        return
    existing_cols = {c['name'] for c in inspector.get_columns(table_name)}
    table_ident = f'`{table_name}`' if is_mysql else table_name
    with db.engine.begin() as conn:
        for col_name, (sqlite_def, mysql_def) in columns_map.items():
            if col_name not in existing_cols:
                col_def = mysql_def if is_mysql else sqlite_def
                try:
                    conn.execute(text(f'ALTER TABLE {table_ident} ADD COLUMN {col_name} {col_def}'))
                    app.logger.info(f'Added column {table_name}.{col_name}')
                except Exception as exc:
                    app.logger.warning(f'Could not add {table_name}.{col_name}: {exc}')


def ensure_schema(app):
    """Ensure all tables, newly added columns, admin bootstrap, and default settings exist."""
    with app.app_context():
        try:
            db.create_all()
        except Exception as exc:
            app.logger.warning(f'db.create_all warning: {exc}')

        try:
            inspector = inspect(db.engine)
            dialect = db.engine.dialect.name.lower()
            is_mysql = 'mysql' in dialect or 'mariadb' in dialect
            existing_tables = set(inspector.get_table_names())
            pre_user_cols = {c['name'] for c in inspector.get_columns('user')} if 'user' in existing_tables else set()
            credit_col_just_added = 'user' in existing_tables and 'credit_balance' not in pre_user_cols

            _add_missing_columns(app, inspector, existing_tables, 'user', USER_COLUMNS, is_mysql)
            _add_missing_columns(app, inspector, existing_tables, 'trade_settings', TRADE_SETTINGS_COLUMNS, is_mysql)
            _add_missing_columns(app, inspector, existing_tables, 'trade_history', TRADE_HISTORY_COLUMNS, is_mysql)
            _add_missing_columns(app, inspector, existing_tables, 'wallet_account', WALLET_ACCOUNT_COLUMNS, is_mysql)
            _add_missing_columns(app, inspector, existing_tables, 'social_post', SOCIAL_POST_COLUMNS, is_mysql)
            _add_missing_columns(app, inspector, existing_tables, 'social_notification', SOCIAL_NOTIFICATION_COLUMNS, is_mysql)

            if is_mysql:
                with db.engine.begin() as conn:
                    for table_name, col_name, min_len, mysql_type in MYSQL_WIDEN_COLUMNS:
                        if table_name not in existing_tables:
                            continue
                        cols = {c['name']: c for c in inspector.get_columns(table_name)}
                        col_info = cols.get(col_name)
                        if not col_info:
                            continue
                        current_len = getattr(col_info.get('type'), 'length', None)
                        if current_len is not None and current_len < min_len:
                            try:
                                conn.execute(
                                    text(f'ALTER TABLE `{table_name}` MODIFY COLUMN `{col_name}` {mysql_type}')
                                )
                                app.logger.info(f'Widened {table_name}.{col_name} to {mysql_type}')
                            except Exception as exc:
                                app.logger.warning(f'Could not widen {table_name}.{col_name}: {exc}')

                    # Ensure every MySQL/MariaDB table uses utf8mb4_unicode_ci (prevents DataError 1366 on Thai/emoji)
                    try:
                        bad_tables = conn.execute(
                            text(
                                "SELECT TABLE_NAME FROM information_schema.TABLES "
                                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE' "
                                "AND (TABLE_COLLATION IS NULL OR TABLE_COLLATION NOT LIKE 'utf8mb4%')"
                            )
                        ).fetchall()
                        for (tbl_name,) in bad_tables:
                            if tbl_name not in existing_tables:
                                continue
                            try:
                                conn.execute(
                                    text(
                                        f'ALTER TABLE `{tbl_name}` CONVERT TO CHARACTER SET utf8mb4 '
                                        'COLLATE utf8mb4_unicode_ci'
                                    )
                                )
                                app.logger.info(f'Converted {tbl_name} to utf8mb4_unicode_ci')
                            except Exception as exc:
                                app.logger.warning(f'Could not convert {tbl_name} to utf8mb4: {exc}')
                    except Exception as exc:
                        app.logger.warning(f'utf8mb4 audit skipped: {exc}')

            # Ensure high-impact composite indexes on hot multi-tenant tables
            composite_indexes = [
                ('trade_settings', 'ix_trade_settings_user_active', ['user_id', 'is_active']),
                ('trade_settings', 'ix_trade_settings_active', ['is_active']),
                ('trade_history', 'ix_trade_history_user_ts', ['user_id', 'timestamp']),
                ('trade_history', 'ix_trade_history_user_sym_ts', ['user_id', 'symbol', 'timestamp']),
                ('transaction_history', 'ix_tx_history_user_ts', ['user_id', 'timestamp']),
                ('portfolio_log', 'ix_portfolio_log_user_ts', ['user_id', 'timestamp']),
                ('social_notification', 'ix_social_notif_user_read', ['user_id', 'is_read']),
                ('social_post', 'ix_social_post_sym_created', ['symbol_tag', 'created_at']),
                ('social_post', 'ix_social_post_sent_created', ['sentiment', 'created_at']),
                ('user', 'ix_user_webhook_token', ['webhook_token']),
                ('credit_transaction', 'ix_credit_tx_user_created', ['user_id', 'created_at']),
            ]
            with db.engine.begin() as conn:
                for tbl, idx_name, cols_list in composite_indexes:
                    if tbl not in existing_tables:
                        continue
                    try:
                        existing_idx = {ix['name'] for ix in inspector.get_indexes(tbl)}
                        if idx_name in existing_idx:
                            continue
                        q = '`' if is_mysql else '"'
                        col_sql = ', '.join(f'{q}{c}{q}' for c in cols_list)
                        conn.execute(text(f'CREATE INDEX {q}{idx_name}{q} ON {q}{tbl}{q} ({col_sql})'))
                        app.logger.info(f'Created index {idx_name} on {tbl}')
                    except Exception as exc:
                        app.logger.debug(f'Index {idx_name} skipped: {exc}')
        except Exception as exc:
            credit_col_just_added = False
            app.logger.warning(f'ensure_schema DDL skipped or partial: {exc}')

        # Bootstrap admin, backfill user defaults, and seed encrypted platform settings
        try:
            from app.models import PlatformSetting, User, set_platform_setting

            # Backfill legacy users with NULL defaults
            users_updated = False
            seen_webhook_tokens = set()
            for u in User.query.all():
                if u.is_active_account is None:
                    u.is_active_account = True
                    users_updated = True
                status = (getattr(u, 'approval_status', None) or '').strip().upper()
                if status not in ('PENDING', 'APPROVED', 'REJECTED'):
                    u.approval_status = 'APPROVED'
                    users_updated = True
                if getattr(u, 'approval_note', None) is None:
                    u.approval_note = ''
                    users_updated = True
                if u.paper_thb is None:
                    u.paper_thb = 100000.0
                    users_updated = True
                if u.paper_holdings_json is None or u.paper_holdings_json == '':
                    u.paper_holdings_json = '{}'
                    users_updated = True
                if not u.plan:
                    u.plan = 'TRIAL'
                    users_updated = True
                if u.display_name is None:
                    u.display_name = ''
                    users_updated = True
                if u.bio is None:
                    u.bio = ''
                    users_updated = True
                if not u.avatar_color:
                    u.avatar_color = '#1F5FA8'
                    users_updated = True
                if not u.cover_theme:
                    u.cover_theme = 'ocean'
                    users_updated = True
                if not u.trading_style:
                    u.trading_style = 'Smart DCA'
                    users_updated = True
                if u.location is None:
                    u.location = ''
                    users_updated = True
                if u.is_public_profile is None:
                    u.is_public_profile = True
                    users_updated = True
                if u.daily_max_loss_pct is None:
                    u.daily_max_loss_pct = 0.0
                    users_updated = True
                if not getattr(u, 'referral_code', None):
                    u.referral_code = f'KB{u.id}{secrets.token_hex(3).upper()}'
                    users_updated = True
                if u.line_notify_trades is None:
                    u.line_notify_trades = True
                    users_updated = True
                if u.line_notify_morning is None:
                    u.line_notify_morning = True
                    users_updated = True
                if u.line_notify_evening is None:
                    u.line_notify_evening = True
                    users_updated = True
                if not getattr(u, 'session_version', None):
                    u.session_version = 1
                    users_updated = True
                if u.email is None:
                    u.email = ''
                    users_updated = True
                if u.email_verified is None:
                    u.email_verified = True
                    users_updated = True
                if u.credit_balance is None:
                    u.credit_balance = 0
                    users_updated = True
                tok = str(getattr(u, 'webhook_token', None) or '').strip()
                valid_tok = tok.startswith('tv_') and len(tok) >= 20 and tok not in seen_webhook_tokens
                if not valid_tok:
                    for _ in range(8):
                        candidate = 'tv_' + secrets.token_hex(16)
                        if candidate not in seen_webhook_tokens:
                            u.webhook_token = candidate
                            tok = candidate
                            users_updated = True
                            break
                seen_webhook_tokens.add(tok)

            # Promote user id=1 to admin + LIFETIME if no admin exists yet
            has_admin = User.query.filter_by(is_admin=True).first() is not None
            if not has_admin:
                owner = db.session.get(User, 1)
                if owner is not None:
                    owner.is_admin = True
                    owner.role = 'ADMIN'
                    owner.plan = 'LIFETIME'
                    owner.plan_expires_at = None
                    users_updated = True
                    app.logger.info('Promoted user id=1 to admin (LIFETIME)')

            # Keep explicit role column synced with legacy is_admin flag
            for u in User.query.all():
                expected_role = 'ADMIN' if bool(getattr(u, 'is_admin', False)) else 'USER'
                if (getattr(u, 'role', '') or '').strip().upper() != expected_role:
                    u.role = expected_role
                    users_updated = True

            if users_updated:
                db.session.commit()

            try:
                inspector = inspect(db.engine)
                if 'user' in inspector.get_table_names():
                    existing_idx = {ix['name'] for ix in inspector.get_indexes('user')}
                    unique_names = {uq.get('name') for uq in inspector.get_unique_constraints('user')}
                    if 'uq_user_webhook_token' not in existing_idx and 'uq_user_webhook_token' not in unique_names:
                        dialect = db.engine.dialect.name.lower()
                        is_mysql = 'mysql' in dialect or 'mariadb' in dialect
                        with db.engine.begin() as conn:
                            if is_mysql:
                                conn.execute(text('CREATE UNIQUE INDEX `uq_user_webhook_token` ON `user` (`webhook_token`)'))
                            else:
                                conn.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS "uq_user_webhook_token" ON "user" ("webhook_token")'))
                        app.logger.info('Created unique index uq_user_webhook_token')
            except Exception as exc:
                app.logger.warning(f'Unique webhook_token index skipped: {exc}')

            # Normalize empty SocialPost.image_url to NULL and enforce DB-level uniqueness
            try:
                inspector = inspect(db.engine)
                if 'social_post' in inspector.get_table_names():
                    dialect = db.engine.dialect.name.lower()
                    is_mysql = 'mysql' in dialect or 'mariadb' in dialect
                    with db.engine.begin() as conn:
                        if is_mysql:
                            col_info = next((c for c in inspector.get_columns('social_post') if c.get('name') == 'image_url'), None)
                            if col_info and not col_info.get('nullable', True):
                                conn.execute(text('ALTER TABLE `social_post` MODIFY `image_url` VARCHAR(255) NULL DEFAULT NULL'))
                            conn.execute(text("UPDATE `social_post` SET `image_url` = NULL WHERE `image_url` = ''"))
                        else:
                            conn.execute(text("UPDATE \"social_post\" SET \"image_url\" = NULL WHERE \"image_url\" = ''"))
                    existing_idx = {ix['name'] for ix in inspector.get_indexes('social_post')}
                    unique_names = {uq.get('name') for uq in inspector.get_unique_constraints('social_post')}
                    if 'uq_social_post_image_url' not in existing_idx and 'uq_social_post_image_url' not in unique_names:
                        with db.engine.begin() as conn:
                            if is_mysql:
                                conn.execute(text('CREATE UNIQUE INDEX `uq_social_post_image_url` ON `social_post` (`image_url`)'))
                            else:
                                conn.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS "uq_social_post_image_url" ON "social_post" ("image_url")'))
                        app.logger.info('Created unique index uq_social_post_image_url')
            except Exception as exc:
                app.logger.warning(f'Unique social_post.image_url index skipped: {exc}')

            # Seed encrypted default Groq API key if not already set
            if db.session.get(PlatformSetting, 'groq_api_key') is None:
                set_platform_setting('groq_api_key', DEFAULT_GROQ_API_KEY, is_secret=True, commit=True)

            # Seed default PromptPay ID & webhook secret if not already set
            if db.session.get(PlatformSetting, 'promptpay_id') is None:
                set_platform_setting('promptpay_id', '0812345678', is_secret=False, commit=True)
            if db.session.get(PlatformSetting, 'payment_webhook_secret') is None:
                set_platform_setting('payment_webhook_secret', secrets.token_hex(24), is_secret=True, commit=True)
        except Exception as exc:
            db.session.rollback()
            app.logger.warning(f'ensure_schema bootstrap warning: {exc}')
