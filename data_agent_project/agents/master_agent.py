from core.logger import get_logger
from google import genai
from google.genai import types
from typing import List
from core.scoping import scope_view
from core.context import OrchestratorContext
from core.memory import SessionState,BaseSessionStore
from prompts.master_prompt import MasterPrompt
from models.execution_results import ToolExecutionResult,ToolStatus
from models.tool_context import ToolContext


logger = get_logger(__name__)



class MasterAgent:

    def __init__(self,client:genai.Client,model:str="gemini-3.1-flash-lite",registry=None,max_turns:int=5):
        self.client=client
        self.model=model
        self.registry=registry
        self.max_turns=max_turns

    

    def run(self,context:OrchestratorContext,session:SessionState,memory:BaseSessionStore) -> str :

        logger.info("MasterAgent started.")

        prompt= MasterPrompt.build(context)

        chat=self._create_chat(context)

        response=chat.send_message(prompt)

        logger.info("MasterAgent produced initial response.")

        turns=0

        while response.function_calls:
            logger.info("Entered into the Main Loop")

            turns+=1
            has_recoverable_error=False
            recovery_nudge=None
            if turns>self.max_turns:
                raise RuntimeError("MasterAgent exceeded planning limit.")
            

            tool_results=self._execute_tool_calls(response.function_calls,session,memory,)
            for result in tool_results:
                if result.status == ToolStatus.FATAL_ERROR:
                    logger.error(f"Fatal tool failure: {result.tool_name} {result.error_msg}", exc_info=True)
                    raise RuntimeError(f"Fatal tool failure : {result.tool_name}  \nWith : {result.error_msg}")

                elif result.status == ToolStatus.RECOVERABLE_ERROR:
                    has_recoverable_error=True
                    logger.warning(f"Tool '{result.tool_name}' failed with recoverable error. Formatting output for LLM recovery.")

                elif result.status == ToolStatus.SUCCESS:
                    logger.info(f"Tool '{result.tool_name}' executed successfully.")

            if has_recoverable_error:
                recovery_nudge = ("[SYSTEM DIRECTIVE]: One or more tool calls failed in the step above. "  
                                "Do NOT repeat the exact same tool call parameters. "
                                "Re-evaluate your reasoning before generating the next step.Only retry if appropriate"
                                )

            response=self._send_tool_results(chat,tool_results,recovery_nudge)
            
            
        logger.info("Planning Completed")

        return response.text



    def _create_chat(self,context:OrchestratorContext):

        tools=self.registry.get_tools_for_scope(context.available_scopes)

        config=types.GenerateContentConfig(tools=tools,temperature=0.2,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))

        return self.client.chats.create( 
            model=self.model,
            config=config
        )
        


    def _execute_tool_calls(self,function_calls,session:SessionState,memory:BaseSessionStore) -> List[ToolExecutionResult]:

        results=[]

        for call in function_calls:

            tool_name=call.name
            model_args=call.args or {}

            spec=self.registry.tool_specs.get(call.name)
            scope=spec.scope if spec else "shared"

            scoped_session=SessionState(
                session_id=session.session_id,
                history=session.history,
                sandbox_state=scope_view(session.sandbox_state,scope),
            )


            logger.info(f"Passed Scope : SCOPE:{scope} : Vars:{scoped_session.sandbox_state.keys()}")

            logger.info(
                f"Gemini proposed tool '{tool_name}' "
                f"with args: {model_args}"
    )       
            

            logger.info(
                f"Application will execute '{tool_name}' "
                f"with args: {model_args}"
            )

            tool_context = ToolContext(
                session=scoped_session,
                memory=memory,
                client=self.client  # <--- Injected directly from the Master
            )
            result=self.registry.execute_tool(
                tool_name=tool_name,
                arguments=model_args,
                tool_context=tool_context
            )

            if result.success:
                session.sandbox_state.update(scoped_session.sandbox_state)

            results.append(result)

        return results


    def _send_tool_results(self,chat,results:list[ToolExecutionResult],recovery_nudge=None):
        parts=[]

        for result in results:
            parts.append(
                types.Part.from_function_response(
                    name=result.tool_name,
                    response={
                        "success":result.success,
                        "tool_name":result.tool_name,
                        "output":result.output,
                        "error":result.error_msg,
                        "status":result.status.value if isinstance(result.status,ToolStatus) else result.status,
                    },
                )
            )
        if recovery_nudge:
            parts.append(recovery_nudge)
        return chat.send_message(parts)
    

   










