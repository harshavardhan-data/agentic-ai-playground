from typing import List
from google import genai
from google.genai import types
from models.llm_schemas import CriticVerdict
from core.logger import get_logger
from core.memory import MemoryTurn,SessionState
from prompts.formatter import PromptFormatter
from core.telemetry import log_call,log_token_usage

logger=get_logger(__name__)

class CriticAgent:
    
    def __init__(self,client:genai.Client,model:str="gemini-3.1-flash-lite"):
        self.client=client
        self.model=model
        
    @log_call
    def evaluate_logic(self,query:str,dataset_profile:str,coder_info:str,code:str,output:str,session:SessionState) -> CriticVerdict:
        logger.info("Invoking Critic Agent logic verification audit",extra={"extra_data":{"session_id": session.session_id}})

        history_section=PromptFormatter.format_history(session)
        sandbox_section=PromptFormatter.format_sandbox(session)

        #  (For Example : The coder wrote a code according to the user query and gave an answer thinking its right when it didnt propely handle duplicate rows,
        #           or high null pct in the computed column etc)
        critic_prompt = f"""You are an expert Python code reviewer and data auditor.You are reviewing code generated inside a persistent 
        notebook-style execution environment.
        IMPORTANT ASSESSMENT RULES:
        - Previous successful turns are part of the same execution session,they are in the session history.
        - The execution environment is fresh for each user query; prior variables do not exist.
        - The current user query may intentionally refer to previous computations or conversations.
        - Do NOT penalize the code for recomputing something a prior turn already computed; that is the correct behavior.
        - Session history is provided for context only, not as evidence that variables exist.
        - Reject the code if its intended logic fails to satisfy the curent request.
        - A complete dataset profile would be provided to you with row_counts,null_pct,numerical stats and quality flags for each column,Use them to find if the given
          code misinterpreted any column names or wrote a blunt general code without accounting for the data issues or column stats.
        - Check whether the coder's stated intent in CODER STATED INTENT matches what the code actually does.
          If the stated intent is reasonable but the code doesn't implement it, reject and name the mismatch.
          If the intent itself is wrong (e.g., justifies a NULL-unsafe operation,writing code without accounting the data quality or skewed metrics from the data profile),
          reject on intent.
         
        {PromptFormatter.build_section("CURRENT USER REQUEST", query)}

        {PromptFormatter.build_section("CURRENT EXECUTION STATE", sandbox_section)}

        {PromptFormatter.build_section("DATASET PROFILE", dataset_profile)}
        
        {PromptFormatter.build_section("CODER STATED INTENT", coder_info or "No intent provided.")}

        {PromptFormatter.build_section("GENERATED CODE", code)}

        {PromptFormatter.build_section("PROGRAM OUTPUT", output)}

        {PromptFormatter.build_section("SESSION HISTORY", history_section)}



       
        Determine whether the generated code correctly satisfies the current request within the context of the entire session.
        Return only the required JSON schema."""


        try:
            response=self.client.models.generate_content(
                model=self.model,
                contents=critic_prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=CriticVerdict
                )
            )
            log_token_usage(response=response,agent_name="Critic")
            logger.info("Critic review cycle concluded",extra={"extra_data": {"session_id": session.session_id}})
            return CriticVerdict.model_validate_json(response.text)
        except Exception as e:
             logger.error(f"Critic Evaluation failed: {e}", exc_info=True)
             raise