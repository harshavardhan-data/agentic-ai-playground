from google import genai
from google.genai import types
from models.llm_schemas import SqlResponse
from core.memory import SessionState
from core.logger import get_logger
from core.telemetry import log_call, log_token_usage
from prompts.formatter import PromptFormatter
from models.db_context import DatabaseContext


logger=get_logger(__name__)




class SqlCoderAgent:

    def __init__(self,client:genai.Client,model:str="gemini-3.1-flash-lite"):
        self.client=client
        self.model=model


    @log_call
    def generate_sql_query(self,current_task:str,session:SessionState,db_schema:str,db_context:DatabaseContext,retry_context:str="") -> SqlResponse:

        history_section = PromptFormatter.format_history(session)

        current_prompt=f"""
            You are an expert SQL query generation agent.

            Important Execution Rules:
            - Generate exactly ONE executable SQL query.
            - Generate only read-only SQL: SELECT statements and WITH/CTEs. The execution layer will reject anything else..
            - Never generate PRAGMA,ATTACH,DETACH or other data-modifying statements.
            - Use only the tables and columns provided in the supplied schema. Never invent table or column names.
            - String comparisons using '=' can be case-sensitive.
            - Text equality can be case-sensitive depending on dialect and collation. When filtering text from user 
              input where case is not explicitly part of the request, use case-insensitive comparison (LOWER(column) = LOWER(`value)).
            - Do not use SELECT * unless the user explicitly requests every column.
            - Use explicit JOIN syntax and qualify column names whenever ambiguity is possible.
            - Prefer the simplest correct query over unnecessarily complex solutions.
            - Respect the provided SQL dialect.
            - Return only executable SQL. Do not wrap it in markdown or include explanations.
            - Assume the generated query will be validated and executed by a separate SQL execution environment.
            - Do NOT hardcode numeric values from SESSION HISTORY into the SQL query. If a value
             from a prior turn is needed for comparison, return your own query's result and let the
             orchestrator combine the two results.
            - Never assume a numeric column is fully populated. Before writing any arithmetic or aggregation on a 
            numeric column, explicitly consider whether NULLs could be present and what should happen to them.
            - Aggregates (SUM/AVG/COUNT) already skip NULLs by default — that's usually fine on its own. Row-level 
            arithmetic (e.g. amount * (1 - discount/100)) does NOT protect itself — a NULL anywhere in the expression 
            poisons the whole row silently.
            - Where a default is safe — because "missing" and the default value mean the same real-world thing 
            (e.g. missing discount → 0% discount) — use COALESCE. Where defaulting would invent a fact that wasn't 
            there — because "missing" and the default value mean different things (e.g. missing price/amount → 0 
            would falsely claim the transaction was worthless) — filter with WHERE column IS NOT NULL instead, and 
            note how many rows were excluded.
            - In the `info` field, state which schema/context facts drove your query shape
            (e.g., "orders.amount is nullable, so I filtered NULLs instead of COALESCE to 0";
            "revenue is TEXT in schema, so I cast to REAL before aggregating").

            {PromptFormatter.build_section("CURRENT TASK", current_task)}

            {PromptFormatter.build_section("DATABASE SCHEMA",db_schema)}

            {PromptFormatter.build_section("DATABASE CONTEXT", PromptFormatter.format_db_context(db_context))}

            {PromptFormatter.build_section(
                "ATTEMPTS SO FAR THIS TASK (all failed — do not repeat these mistakes)",
                retry_context or "No previous attempts."
            )}

            {PromptFormatter.build_section("SESSION HISTORY", history_section)}

        """

        try:
            response=self.client.models.generate_content(
                model=self.model,
                contents=current_prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json",response_schema=SqlResponse)
            )
            log_token_usage(response,"sql_coder")
            logger.info("Coder generation complete.", extra={"extra_data": {"model": self.model,"session_id": session.session_id}})
            return SqlResponse.model_validate_json(response.text)
        except Exception as e:
            logger.error(f"Coder generation failed: {e}", exc_info=True)
            raise