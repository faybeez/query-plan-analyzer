import psycopg2
from psycopg2.extensions import connection
from pydantic import BaseModel, Field, field_validator


class UserFacingError(RuntimeError):
    """An error whose message can be displayed in the interface."""


class DatabaseConfiguration:
    def __init__(self, host: str, port: int, database: str, user: str, password: str):
        self.host = host
        self.port = port
        self.selected_database = database
        self.user = user
        self.password = password
        self.connection: connection | None = None
        try:
            self.databases = self.get_databases()
        except UserFacingError:
            self.databases = []
        finally:
            self.close_connection()

    # set credentials, only those with parameters will be updated, others will remain the same
    def set_credentials(self, host = None, port: int = None, database: str = None, user: str = None, password: str = None):
        self.host = self.host if host == None else host
        self.port = self.port if port == None else port
        self.selected_database = self.selected_database if database is None else database
        self.user = self.user if user == None else user
        self.password = self.password if password == None else password

    def connection_parameters(self) -> dict:
        return {
            "host": self.host,
            "port": self.port,
            "database": self.selected_database,
            "user": self.user,
            "password": self.password,
        }

    def get_databases(self) -> list[str]:
        query = "SELECT datname FROM pg_database WHERE datistemplate = false ORDER BY datname"
        try:
            discovery_connection = psycopg2.connect(**self.connection_parameters())
            try:
                with discovery_connection.cursor() as cursor:
                    cursor.execute(query)
                    return [name for (name,) in cursor.fetchall()]
            finally:
                discovery_connection.close()
        except psycopg2.Error as error:
            raise UserFacingError(
                "Could not list PostgreSQL databases. Check the connection settings and permissions."
            ) from error

    def try_connect(self) -> connection:
        try:
            port = int(self.port)
            if not 1 <= port <= 65535:
                raise ValueError
        except (TypeError, ValueError) as error:
            raise UserFacingError("Enter a PostgreSQL port between 1 and 65535.") from error

        self.close_connection()
        try:
            self.connection = psycopg2.connect(**self.connection_parameters())
            self.connection.autocommit = True
            return self.connection
        except psycopg2.Error as error:
            self.close_connection()
            raise UserFacingError(
                "Could not connect to PostgreSQL. Check the host, port, database, username, and password."
            ) from error

    def get_connection(self) -> connection:
        if self.connection is None:
            return self.try_connect()
        return self.connection

    def close_connection(self) -> None:
        current_connection = self.connection
        self.connection = None
        if current_connection is not None:
            current_connection.close()

    def print_config(self):
        print(f"Database Configuration: host={self.host}, port={self.port}, database={self.selected_database}, user={self.user}")


class PlanNode(BaseModel):
    node_type: str
    relation_name: str | None = Field(
        default=None,
        description="The name of the relation (table) involved in this plan node, if applicable.",
    )
    cost: float | None = Field(
        default=None, description="The total cost of this plan node."
    )

    rows: int | None = Field(
        default=None,
        description="The estimated number of rows produced by this plan node.",
    )
    condition: str | None = Field(
        default=None,
        description="The condition or filter applied at this plan node, if applicable.",
    )
    index_name: str | None = Field(
        default=None,
        description="The name of the index used in this plan node, if applicable.",
    )
    join_type: str | None = Field(
        default=None,
        description="The type of join used in this plan node, if applicable.",
    )
    output_columns: list[str] | None = None
    children: list["PlanNode"] = Field(default_factory=list)

    @field_validator("children", mode="before")
    @classmethod
    def remove_null_children(cls, v):
        if isinstance(v, list):
            return [
                child
                for child in v
                if isinstance(child, (dict, PlanNode)) or isinstance(child, BaseModel)
            ]
        return v or []

# Plan Result class, includes the raw JSON alongside the processed plan node struct
class PlanResult(BaseModel):
    plan: PlanNode
    raw_json: str
