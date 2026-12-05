from dataclasses import dataclass

@dataclass
class DatabaseContext:
    dialect: str
    database_name: str
    views: list[str]
    max_rows: int

    