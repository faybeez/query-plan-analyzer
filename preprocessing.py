from contextlib import closing
import psycopg2
import httpx
from psycopg2.extensions import connection
from psycopg2.extras import RealDictCursor
import json
from pydantic import BaseModel, Field
import os
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
import sqlparse

from classes import DatabaseConfiguration, PlanNode, PlanResult, UserFacingError

load_dotenv()


class FlatPlanNode(BaseModel):
    id: int = Field(description="Unique node ID, starting from 1")
    parent_id: int | None = Field(
        default=None, description="ID of the parent node, or None for the root"
    )
    node_type: str = Field(
        description="e.g. Aggregate, Hash Join, Seq Scan, Index Scan"
    )
    relation_name: str | None = Field(
        default=None, description="Table name, e.g. lineitem, part"
    )
    condition: str | None = Field(default=None, description="Join or filter predicate")
    index_name: str | None = Field(default=None)
    join_type: str | None = Field(default=None)
    cost: float | None = Field(default=None)
    rows: int | None = Field(default=None)
    output_columns: list[str] | None = None


class AIPlanResponse(BaseModel):
    plan: list[FlatPlanNode]


def flat_nodes_to_plan_tree(flat_nodes: list[FlatPlanNode]) -> PlanNode:
    # 1. Instantiate PlanNodes
    nodes = {
        n.id: PlanNode(
            node_type=n.node_type,
            relation_name=n.relation_name,
            cost=n.cost,
            rows=n.rows,
            condition=n.condition,
            index_name=n.index_name,
            join_type=n.join_type,
            output_columns=n.output_columns,
            children=[],
        )
        for n in flat_nodes
    }

    # 2. Wire children into their parents
    root = None
    for n in flat_nodes:
        if n.parent_id is None:
            root = nodes[n.id]
        elif n.parent_id in nodes:
            nodes[n.parent_id].children.append(nodes[n.id])

    return root or PlanNode(node_type="Unknown")


def validate_query(query: str) -> str:
    """Permit a single read-only query; never run EXPLAIN ANALYZE."""
    statements = sqlparse.parse(query.strip())

    if len(statements) != 1 or statements[0].get_type() != "SELECT":
        raise ValueError("Enter one SELECT or WITH ... SELECT query only.")

    cleaned = query.strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("Enter a SQL query first.")
    return cleaned


def parse_postgres_node(raw_node: dict) -> PlanNode:
    """
    Recursively parses a raw PostgreSQL plan node dictionary into a PlanNode object.
    """
    node_type = raw_node.get("Node Type", "Unknown")
    relation_name = raw_node.get("Relation Name")
    cost = raw_node.get("Total Cost")
    rows = raw_node.get("Plan Rows")
    children = [parse_postgres_node(child) for child in raw_node.get("Plans", [])]

    condition = (
        raw_node.get("Join Filter")
        or raw_node.get("Index Cond")
        or raw_node.get("Filter")
        or raw_node.get("Hash Cond")
    )  # we may need to change this later to separate conditions for different node types
    index_name = raw_node.get("Index Name")
    join_type = raw_node.get("Join Type")

    return PlanNode(
        node_type=node_type,
        relation_name=relation_name,
        cost=cost,
        rows=rows,
        condition=condition,
        children=children,
        index_name=index_name,
        join_type=join_type,
        output_columns=raw_node.get("Output"),
    )


def get_schema_context(conn: connection, query: str | None = None) -> dict:
    """
    Get the Schema_context from the PostgreSQL database. This function retrieves the list of table names, column names, column names from
    the 8 public tables.
    We also want to get data from the indexes that exist such as the tablename, indexname, and indexdef.
    """

    schema_context = {}
    print("Retrieving Schema_context")
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            table_query = """
            SELECT table_name,column_name,data_type
            FROM information_schema.columns
            WHERE table_schema = 'public'
            ORDER BY table_name, ordinal_position
            """
            cursor.execute(table_query)
            all_columns = cursor.fetchall()

            index_query = """
            SELECT tablename, indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public'
            ORDER BY tablename, indexname
            """

            cursor.execute(index_query)
            all_indexes = cursor.fetchall()

            # 3. Filter by tables mentioned in the query (if query provided)
            if query:
                # Find which known table names appear in the SQL query text
                all_table_names = {row["table_name"] for row in all_columns}
                mentioned_tables = {
                    t for t in all_table_names if t.lower() in query.lower()
                }

                # print_json(data=mentioned_tables)
                # If matches found, filter; otherwise keep all tables as fallback
                if mentioned_tables:
                    filtered_columns = [
                        row
                        for row in all_columns
                        if row["table_name"] in mentioned_tables
                    ]
                    filtered_indexes = [
                        row
                        for row in all_indexes
                        if row["tablename"] in mentioned_tables
                    ]
                    schema_context["tables"] = filtered_columns
                    schema_context["indexes"] = filtered_indexes
                    # print_json(data=filtered_columns)
                    # print_json(data=filtered_indexes)
                    return schema_context
            # Default: return all tables
            schema_context["tables"] = all_columns
            schema_context["indexes"] = all_indexes

    except (psycopg2.InterfaceError, psycopg2.OperationalError) as error:
        raise UserFacingError(
            "The PostgreSQL connection failed. Reconnect and try again."
        ) from error
    except psycopg2.Error as error:
        raise UserFacingError(
            "Could not read the PostgreSQL schema. Check your database permissions."
        ) from error
    # print(schema_context)
    return schema_context


def get_postgres_plan(query: str, conn: connection) -> PlanResult:
    """Return the parsed execution plan and PostgreSQL's full EXPLAIN JSON."""
    try:
        with conn.cursor() as cursor:
            explain_query = f"EXPLAIN (FORMAT JSON, COSTS, VERBOSE) {query}"
            cursor.execute(explain_query)
            raw_plan = cursor.fetchone()[0]
            return PlanResult(
                plan=parse_postgres_node(raw_plan[0]["Plan"]),
                raw_json=json.dumps(raw_plan, indent=2),
            )
    except psycopg2.errors.QueryCanceled as error:
        raise UserFacingError(
            "PostgreSQL canceled the query or reached its time limit."
        ) from error
    except (psycopg2.InterfaceError, psycopg2.OperationalError) as error:
        raise UserFacingError(
            "The PostgreSQL connection failed. Reconnect and try again."
        ) from error
    except psycopg2.Error as error:
        detail = (
            error.diag.message_primary or "Check the SQL and your database permissions."
        )
        raise UserFacingError(
            f"PostgreSQL could not explain the query. {detail}"
        ) from error
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        raise UserFacingError(
            "PostgreSQL returned an unreadable execution plan."
        ) from error


def get_ai_plan(query: str, conn: connection, model_name: str) -> PlanResult:
    """Fetch the query's schema context and generate an execution plan with Gemini."""
    schema_context = get_schema_context(conn, query)
    if not schema_context:
        raise UserFacingError("Could not retrieve the database schema.")

    try:
        client = genai.Client(http_options=types.HttpOptions(timeout=30000))
    except ValueError as error:
        raise UserFacingError(
            "Gemini is not configured. Check your Gemini API credentials."
        ) from error

    # Construct the prompt for the AI model
    prompt = f"""
    You are an expert PostgreSQL query optimizer.
    Analyze this SQL query and determine the most efficient physical execution plan tree based on relational algebra and the available schema/indexes.

    SQL Query:
    {query}

    Available Schema & Indexes:
    {json.dumps(schema_context, indent=2)}

    Instructions:
    1. Break down the query into physical execution operators (e.g., Aggregate, Sort, Hash Join, Merge Join, Nested Loop, Seq Scan, Index Scan).
    2. For each node, provide:
    - id: Unique integer (root is 1)
    - parent_id: The id of the operator above it (null for the root)
    - node_type: The physical operator name
    - relation_name: Target table name (only for table scans)
    - condition: Filter or join predicate (if applicable)
    - index_name: Name of the index used (only if Index Scan)
    - output_columns: List of columns or expressions emitted by the operator, if available
    3. Ensure every table accessed in the query has a corresponding scan node at the bottom of the tree.

    """

    for attempt in range(5):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_schema": AIPlanResponse,
                    "temperature": 0.0,  # Use deterministic output for plan generation
                },
            )
            break
        except errors.APIError as error:
            if error.code in (401, 403) or (
                error.code == 400 and "API_KEY_INVALID" in str(error)
            ):
                raise UserFacingError(
                    "Gemini rejected access. Check your API key and permissions."
                ) from error
            if error.code == 404:
                raise UserFacingError(
                    "Gemini could not find the selected model."
                ) from error
            if error.code == 429:
                raise UserFacingError(
                    "Gemini's rate limit or quota was reached. Try again later."
                ) from error
            if isinstance(error, errors.ClientError):
                raise UserFacingError(
                    "Gemini rejected the plan request. Check the selected model and query."
                ) from error
            if attempt == 4:
                raise UserFacingError(
                    "Gemini is temporarily unavailable. Try again later."
                ) from error
        except (TimeoutError, httpx.TimeoutException) as error:
            if attempt == 4:
                raise UserFacingError(
                    "Gemini took too long to respond. Try again."
                ) from error
        except httpx.TransportError as error:
            if attempt == 4:
                raise UserFacingError(
                    "Could not reach Gemini. Check your network connection."
                ) from error

    try:
        raw_json = response.text
        ai_response = AIPlanResponse.model_validate_json(raw_json)
        plan = flat_nodes_to_plan_tree(ai_response.plan)
        if plan.node_type == "Unknown":
            raise ValueError("Missing plan root")
        return PlanResult(
            plan=plan,
            raw_json=raw_json["plan"]
            if isinstance(raw_json, dict) and "plan" in raw_json
            else raw_json,
        )
    except (AttributeError, TypeError, ValueError) as error:
        raise UserFacingError(
            "Gemini returned an unreadable execution plan. Try again."
        ) from error


if __name__ == "__main__":
    db_config = {
        "host": os.getenv("PG_HOST", "localhost"),
        "port": os.getenv("PG_PORT", "5432"),
        "database": os.getenv("PG_DATABASE", "postgres"),
        "user": os.getenv("PG_USER", "postgres"),
        "password": os.getenv("PG_PASSWORD"),
    }

    # postgres_query = """
    #     SELECT 100.00 * sum(case when p_type like 'PROMO%' then l_extendedprice * (1 - l_discount) else 0 end) / sum(l_extendedprice * (1 - l_discount)) as promo_revenue FROM lineitem, part WHERE l_partkey = p_partkey AND l_shipdate >= date '1993-11-01' AND l_shipdate < date '1993-11-01' + interval '1' month
    #     """
    #     postgres_query = """
    #         SELECT
    #     c.c_mktsegment,
    #     p.p_brand,
    #     SUM(l.l_extendedprice * (1 - l.l_discount)) AS total_revenue
    # FROM customer c
    # INNER JOIN orders o
    #     ON c.c_custkey = o.o_custkey
    # INNER JOIN lineitem l
    #     ON o.o_orderkey = l.l_orderkey
    # INNER JOIN part p
    #     ON l.l_partkey = p.p_partkey
    # WHERE
    #     o.o_orderdate >= DATE '1993-01-01'
    #     AND o.o_orderdate < DATE '1994-01-01'
    #     AND l.l_shipdate < DATE '1994-01-01'
    #     AND p.p_brand <> 'Brand#12'
    # GROUP BY
    #     c.c_mktsegment,
    #     p.p_brand
    # ORDER BY
    #     total_revenue DESC;
    #         """
    postgres_query = """
    SELECT
        n.n_name,
        SUM(l.l_extendedprice * (1 - l.l_discount)) AS revenue
    FROM
        customer c,
        orders o,
        lineitem l,
        supplier s,
        nation n,
        region r
    WHERE
        c.c_custkey = o.o_custkey
        AND l.l_orderkey = o.o_orderkey
        AND l.l_suppkey = s.s_suppkey
        AND c.c_nationkey = s.s_nationkey
        AND s.s_nationkey = n.n_nationkey
        AND n.n_regionkey = r.r_regionkey
        AND r.r_name = 'ASIA'
        AND o.o_orderdate >= DATE '1994-01-01'
        AND o.o_orderdate < DATE '1994-01-01' + INTERVAL '1' year
    GROUP BY
        n.n_name
    ORDER BY
        revenue DESC;
    """

    configuration = DatabaseConfiguration(**db_config)
    try:
        conn = configuration.get_connection()
    except UserFacingError as error:
        raise SystemExit(str(error)) from error

    with closing(conn):
        try:
            print(f"Retrieving postgresql execution plan for query: {postgres_query}")
            postgres_result = get_postgres_plan(postgres_query, conn)

            print(postgres_result.plan.model_dump_json(indent=2, exclude_none=True))
        except Exception as e:
            print(f"An error occurred while retrieving the execution plan: {e}")

        try:
            print("Retrieving AI execution plan for the query...")
            ai_result = get_ai_plan(
                postgres_query,
                conn,
                "gemini-3.6-flash",
            )

            print(ai_result.plan.model_dump_json(indent=2, exclude_none=True))

        except Exception as e:
            print(f"An error occurred while retrieving the AI execution plan: {e}")
