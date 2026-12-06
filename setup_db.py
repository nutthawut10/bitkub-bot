import mysql.connector
from config import Config
from app import create_app, db
from app.models import User

def create_database():
    # Extract params from Config
    # URI: mysql+mysqlconnector://user:pass@host:port/dbname
    uri = Config.SQLALCHEMY_DATABASE_URI
    db_name = uri.split('/')[-1]
    base_uri = uri.rsplit('/', 1)[0]
    
    # Parse for direct connection (simplified parsing)
    # Assumes valid URI
    from sqlalchemy.engine.url import make_url
    url = make_url(uri)
    
    print(f"Connecting to {url.host} to check database '{url.database}'...")
    
    try:
        conn = mysql.connector.connect(
            host=url.host,
            user=url.username,
            password=url.password,
            port=url.port
        )
        cursor = conn.cursor()
        cursor.execute(f"CREATE DATABASE IF NOT EXISTS {url.database}")
        print(f"Database '{url.database}' created or already exists.")
        conn.close()
    except Exception as e:
        print(f"Error creating database: {e}")
        return

    # Now create tables
    app = create_app()
    with app.app_context():
        print("Creating tables...")
        db.create_all()
        print("Tables created.")

if __name__ == "__main__":
    create_database()
