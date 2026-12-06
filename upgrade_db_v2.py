from app import create_app, db
from sqlalchemy import text

app = create_app()

with app.app_context():
    try:
        with db.engine.connect() as conn:
            conn.execute(text("ALTER TABLE trade_settings ADD COLUMN timeframe VARCHAR(10) DEFAULT '1D'"))
            conn.commit()
            print("Successfully added timeframe column.")
    except Exception as e:
        print(f"Column might already exist or error: {e}")
