
from google import genai
from google.genai import types
from models.llm_schemas import CodeResponse
from core.logger import get_logger
from core.memory import MemoryTurn,SessionState
from prompts.formatter import PromptFormatter
from core.telemetry import log_call,log_token_usage

logger=get_logger(__name__)

class CoderAgent:

    def __init__(self,client:genai.Client,model:str="gemini-3.1-flash-lite"):
        self.client=client
        self.model=model
    
    @log_call   
    def generate_code(self,current_task:str,dataset_profile:str,session:SessionState,retry_context:str="") ->CodeResponse:
        # Observability: Log context history depth
        logger.info("Compiling prompt with session conversation history",extra={"extra_data":{"history_depth":len(session.history),"session_id": session.session_id}})

        
        history_section=PromptFormatter.format_history(session)
        sandbox_section=PromptFormatter.format_sandbox(session)

        current_prompt = f"""You are an expert Python data analysis agent. 
        Important Execution Rules :
        - The Python execution environment is fresh for each user query.
        - Variables from previous turns are NOT available; only the `df` DataFrame is loaded.
        - If a prior turn computed something you need, re-run or adapt its code from SESSION HISTORY.
        - Do NOT hardcode numeric values from SESSION HISTORY into the python code. If a value
          from a prior turn is needed for comparison, return your own computed result and let the
          orchestrator combine the two results.
        - Only recompute values when necessary
        - Assume a pandas DataFrame named 'df' is already loaded in the environment
        - Always finish by printing the requested result
        - A complete dataset profile would be provided to you with row_counts,null_pct,numerical stats and quality flags for each column,Use them for making
          better decisions when writing code and proper mention of column names so you dont assume a column name or its stats,refer to the profiles column names and dtypes
          to write robust code
        - In the `info` field, state which profile facts drove your approach
        (e.g., "March has 41% nulls in EU/Accessories, so I filter to non-null rows before aggregating";
        "revenue has negative values in 12 rows, so I excluded them rather than treating as 0").

        {PromptFormatter.build_section("CURRENT TASK",current_task)}

        {PromptFormatter.build_section("DATASET PROFILE",dataset_profile)}
    
        {PromptFormatter.build_section("SESSION HISTORY",history_section)}

        {PromptFormatter.build_section("CURRENT EXECUTION STATE",sandbox_section)}
       
        {PromptFormatter.build_section("ATTEMPTS SO FAR THIS TASK (all failed — do not repeat these mistakes)", retry_context)}
        """


        try:

            logger.info("Invoking Coder Agent generation workflow")
            response=self.client.models.generate_content(
                model=self.model,
                contents=current_prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=CodeResponse
                )
            )
            
            log_token_usage(response=response,agent_name="Coder")

            # SDE Observability: Capture metadata without disrupting streaming flow
            logger.info("Coder generation complete.", extra={"extra_data": {"model": self.model,"session_id": session.session_id}})
            return CodeResponse.model_validate_json(response.text)
        except Exception as e:
            logger.error(f"Coder generation failed: {e}", exc_info=True)
            raise