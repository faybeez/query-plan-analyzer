import os
from dotenv import load_dotenv
import psycopg2
import json

from rich import print_json

load_dotenv()

try:
    conn = psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=os.getenv("PG_PORT", 5432),
        database=os.getenv("PG_DATABASE", "postgres"),
        user=os.getenv("PG_USER", "postgres"),
        password=os.getenv("PG_PASSWORD"),
    )
    cursor = conn.cursor()
    basic_query = "EXPLAIN (FORMAT JSON, COSTS, VERBOSE) SELECT * FROM pg_class WHERE relname = 'test';"
    multi_level_query = """
    EXPLAIN (FORMAT JSON, COSTS, VERBOSE)
    SELECT *
    FROM pg_class c
    JOIN pg_namespace n ON c.relnamespace = n.oid
    WHERE c.relname = 'test'


    """

    cursor.execute(multi_level_query)
    plan = cursor.fetchone()
    print("✅ Connected to PostgreSQL successfully!")
    # print(json.dumps(plan, indent=2))
    print_json(data=plan)
    plan_json = plan[0][0]  # Extract the JSON object from the tuple
    print_json(data=plan_json)  # Print the JSON representation of the plan
    plan_dict = plan_json.get("Plan")  # Assuming plan_json is already a dictionary
    print_json(data=plan_dict)  # Print the JSON representation of the plan dictionary

    cursor.close()
    conn.close()
except Exception as e:
    print("❌ Connection failed:", e)
