import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()
engine = create_engine(os.environ["DEMO_PG_DSN"])
with engine.connect() as conn:
    print("user:", conn.execute(text("SELECT current_user")).scalar())
    print("superuser:", conn.execute(text("SELECT usesuper FROM pg_user WHERE usename = current_user")).scalar())
    print("writable:", conn.execute(text("SELECT has_table_privilege(current_user, 'order_items', 'INSERT,UPDATE,DELETE')")).scalar())