from app import create_app, db
from sqlalchemy import text

app = create_app()

with app.app_context():
    # Attempt to add the column. If it fails (exists), it will throw an error we can catch or ignore.
    try:
        # Check if column exists first (MySQL specific syntax or generic)
        # Using raw SQL for MySQL
        with db.engine.connect() as conn:
            conn.execute(text("ALTER TABLE trade_settings ADD COLUMN dca_time VARCHAR(20) NULL"))
            conn.commit()
            print("Successfully added dca_time column.")
    except Exception as e:
        print(f"Column might already exist or error: {e}")
