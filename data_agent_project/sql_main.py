import time
from core.logger import get_logger
from sandboxes.sql_sandbox import SqlSandbox
from agents.sql_coder import SqlCoderAgent
from agents.sql_critic import SqlCriticAgent
from google import genai
from core.memory import BaseSessionStore,MemoryTurn,SessionState
from prompts.formatter import PromptFormatter
from models.pipeline_errors import PipelineException,PipelineStage
from tools.db_introspector import format_schema,get_database_context,introspect_schema
from models.db_context import DatabaseContext


logger=get_logger(__name__)


def run_sql_healing_pipeline(user_query:str,session:SessionState,
                             memory:BaseSessionStore,max_retries:int=4,client:genai.Client=None):

    pipeline_start=time.perf_counter()
    logger.info("SQL pipeline received user query",extra={"extra_data": {"user_query": user_query}}
    )

    session_id=session.session_id

    # STAGE 1: Context & Schema Extraction
    try:
        dsn = session.sandbox_state["db_ref"]                          # db_ref holds the resolved DSN (endpoint stores it)
        db_schema = session.sandbox_state.get("db_schema_text") or format_schema(introspect_schema(dsn))  # NEW: cache hit
        db_context_raw = session.sandbox_state.get("db_context_dict")
        db_context = DatabaseContext(**db_context_raw) if db_context_raw else get_database_context(dsn) # NEW: cache
        sql_coder = SqlCoderAgent(client=client)
        sql_critic = SqlCriticAgent(client=client)
    except PipelineException:                                          
        raise
    except Exception as e:
        raise PipelineException("Failed initializing database schema or agents",
                                stage=PipelineStage.SCHEMA_EXTRACTION, is_fatal=True) from e
    
    attempts=[]

    for attempt in range(1,max_retries+1):
         attempt_start = time.perf_counter()
         logger.info("Initiating SQL pipeline cycle.", extra={"extra_data": {"attempt": attempt, "session_id": session_id}})

        # STAGE 2: Code Generation
         try:
            agent_response = sql_coder.generate_sql_query(
                current_task=user_query, session=session,               
                db_schema=db_schema, db_context=db_context,
                retry_context=PromptFormatter.format_retry_attempts(attempts),
            )

         except Exception as e:
              logger.error("Code generation failed", extra={"extra_data":{"stage": PipelineStage.CODE_GENERATION, "error": str(e)}},exc_info=True)
              raise PipelineException(f"Code generation failed: {e}",stage=PipelineStage.CODE_GENERATION,is_fatal=True) from e    
    
         logger.info("Coder rationale", extra={"extra_data": {"info": agent_response.info, "session_id": session_id}})
         logger.info("Generated SQL",extra={"extra_data": {"sql": agent_response.sql_query}})

         # STAGE 3: Sandbox Execution
         result= SqlSandbox.execute(agent_response.sql_query, session.sandbox_state["db_ref"])
         attempt_duration_ms = round((time.perf_counter() - attempt_start) * 1000, 2)

         if not result.success:
             logger.warning("SQL execution failed.", extra={"extra_data": {"error":result.error_message,"attempt": attempt,"stage":PipelineStage.SANDBOX_EXECUTION ,"duration_ms": attempt_duration_ms, "session_id": session_id}})
             attempts.append({"code":agent_response.sql_query,"status":"Execution Error","feedback":result.error_message})
             continue

         result_text=PromptFormatter.format_sql_result(result)
         try: 
            verdict=sql_critic.evaluate_logic(query=user_query,db_schema=db_schema,db_context=db_context,coder_info=agent_response.info,
                                              sql_query=agent_response.sql_query,
                                              output=result_text,session=session)
         except Exception as e:
            logger.error(f"Critic Agent Failed :{e}",extra={"extra_data":{"attempts_used":attempt,"stage":PipelineStage.CRITIC_EVALUATION}},exc_info=True)
            raise PipelineException(f"Critic evaluation failed: {e}",
                stage=PipelineStage.CRITIC_EVALUATION, is_fatal=True) from e
         
         if verdict.is_correct:
             total_duration_ms=round((time.perf_counter() - pipeline_start) * 1000, 2)
             logger.info("Pipeline successful. System state approved by internal auditor.",extra={
                                     "extra_data":{"attempts_used":attempt,
                                                   "total_duration_ms":total_duration_ms,
                                                   "last_attempt_duration_ms":attempt_duration_ms,"session_id": session_id}})
             try:
                new_turn=MemoryTurn(user_query=user_query,
                                                successful_code=SqlSandbox.normalize_query(agent_response.sql_query),
                                                execution_output=result_text,
                                                summary=(agent_response.info or "")[:200], )
                memory.add_turn(session,new_turn)
                logger.info("Pipeline successful. Turn committed to session memory state store.")   
             except Exception as e:
                 logger.error("Failed persisting memory state, proceeding to return output", 
                             extra={"stage": PipelineStage.MEMORY_PERSISTENCE, "error": str(e)})    
             return result_text

         else:
             logger.warning(f"Logic failure rejected by auditor. Context loop updated.", 
                                        extra={"extra_data": {"critique": verdict.critique,"duration_ms":attempt_duration_ms,"session_id": session_id}})

             attempts.append({
                         "code": SqlSandbox.normalize_query(agent_response.sql_query),
                         "status": "Rejected by Critic",
                         "feedback": verdict.critique
                         })        

    total_duration_ms = round((time.perf_counter() - pipeline_start) * 1000, 2)  # NEW
    last_feedback = attempts[-1]['feedback'] if attempts else 'n/a'
    last_status = attempts[-1]['status'] if attempts else 'unknown'
    logger.error(
            "Pipeline reached maximum configured loop iteration boundary without analytical resolution.",
            extra={"extra_data": { 
                "attempts_used": max_retries,
                "total_duration_ms": total_duration_ms,
                "final_failure_status": last_status,
                "final_failure_feedback": last_feedback,
                "session_id": session_id
            }}
        )
    trail = "\n".join(f"{i}.) [{a['status']}] {a['feedback'][:120]}" for i, a in enumerate(attempts, start=1))
    raise PipelineException(
        f"SQL pipeline exhausted after {max_retries} attempts. Trail: {trail}",
        stage=PipelineStage.LIMIT_EXHAUSTION,
        is_fatal=True,
        attempts=attempts,
        last_code=attempts[-1]["code"] if attempts else None,
        last_feedback=last_feedback,
        last_status=last_status
    )

