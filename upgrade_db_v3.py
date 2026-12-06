# DCA/upgrade_db_v4.py
from app import create_app, db
from sqlalchemy import text

app = create_app()

with app.app_context():
    try:
        with db.engine.connect() as conn:
            # เพิ่มคอลัมน์เก็บจำนวนเหรียญที่บอทถือครอง (Isolated Asset)
            conn.execute(text("ALTER TABLE trade_settings ADD COLUMN current_asset_qty FLOAT DEFAULT 0.0"))
            # เพิ่มคอลัมน์เก็บจำนวนเงินบาทที่บอทถือครอง (Isolated Cash)
            conn.execute(text("ALTER TABLE trade_settings ADD COLUMN current_cash_qty FLOAT DEFAULT 0.0"))
            
            # Migrate: สำหรับ Strategy เดิมที่มี Budget อยู่แล้ว ให้ถือว่าเงินเริ่มต้นเท่ากับ Budget
            conn.execute(text("UPDATE trade_settings SET current_cash_qty = budget WHERE budget IS NOT NULL AND current_cash_qty = 0"))
            
            conn.commit()
            print("Successfully added isolation columns (current_asset_qty, current_cash_qty).")
    except Exception as e:
        print(f"Error (Columns might already exist): {e}")