from app import create_app, db
from sqlalchemy import text

app = create_app()

def upgrade():
    with app.app_context():
        print("Upgrading database schema...")
        engine = db.engine
        with engine.connect() as conn:
            # Check and Add 'period_1'
            try:
                conn.execute(text("ALTER TABLE trade_settings ADD COLUMN period_1 INTEGER"))
                print("Added period_1")
            except: pass
            
            try:
                conn.execute(text("ALTER TABLE trade_settings ADD COLUMN period_2 INTEGER"))
                print("Added period_2")
            except: pass

            try:
                conn.execute(text("ALTER TABLE trade_settings ADD COLUMN period_3 INTEGER"))
                print("Added period_3")
            except: pass
            
            try:
                conn.execute(text("ALTER TABLE trade_settings ADD COLUMN buy_threshold FLOAT"))
                print("Added buy_threshold")
            except: pass
            
            try:
                conn.execute(text("ALTER TABLE trade_settings ADD COLUMN sell_threshold FLOAT"))
                print("Added sell_threshold")
            except: pass
            
            try:
                conn.execute(text("ALTER TABLE trade_settings ADD COLUMN timeframe VARCHAR(10)"))
                print("Added timeframe")
            except: pass

            conn.commit()
        print("Database upgrade complete!")

if __name__ == "__main__":
    upgrade()