from dataclasses import dataclass
from typing import Optional,Any,Dict
import pandas as pd
from enum import Enum


@dataclass 
class PythonExecutionResult:
    success:bool
    result: Optional[str]
    error_message: Optional[str]
    execution_time_ms : float
    candidate_state: Optional[Dict[str, Any]] = None

    @classmethod
    def ok(cls,result:Any,execution_time_ms:float,candidate_state:Dict[str,Any]) ->"PythonExecutionResult" :
        return cls(success=True,result=result,execution_time_ms=execution_time_ms,error_message=None,candidate_state=candidate_state)

    @classmethod
    def failure(cls,error_message: str,execution_time_ms=0.0) ->"PythonExecutionResult" :
        return cls(success=False,result=None,execution_time_ms=execution_time_ms,error_message=error_message,candidate_state=None)

    
        
    

@dataclass
class SqlExecutionResult:
    success: bool
    columns:list[str]
    rows:list[tuple]
    rows_returned:int
    error_message: Optional[str]
    execution_time_ms: float
  


    @classmethod
    def ok(cls, columns:str,rows:list[tuple],rows_returned:int ,execution_time_ms: float) -> "SqlExecutionResult":
        return cls(success=True, columns=columns,rows=rows,rows_returned=rows_returned, error_message=None,
                   execution_time_ms=execution_time_ms)

    @classmethod
    def failure(cls, error_message: str, execution_time_ms: float = 0.0) -> "SqlExecutionResult":
        return cls(success=False,columns=None,rows=None,rows_returned=None, error_message=error_message,
                   execution_time_ms=execution_time_ms)




class ToolStatus(str, Enum):
    SUCCESS = "success"
    VALIDATION_ERROR = "validation_error"
    TIMEOUT = "timeout"
    EXECUTION_ERROR="execution-error"
    INTERNAL_ERROR = "internal_error"
    CONFIGURATION_ERROR="configuration_error"
    RECOVERABLE_ERROR="recoverable_error"
    FATAL_ERROR="fatal_error"

@dataclass
class ToolExecutionResult:
    success: bool
    tool_name: str
    output: Any
    status: ToolStatus
    error_msg: Optional[str]

    @classmethod
    def ok(cls,tool_name:str,output:Any,status:str="Success") -> "ToolExecutionResult":
        return cls(success=True,tool_name=tool_name,output=output,status=status,error_msg=None,)

    @classmethod
    def failure(cls,tool_name:str,error_msg:str,status:str="Execution Failure") -> "ToolExecutionResult":
        return cls(success=False,tool_name=tool_name,status=status,error_msg=error_msg,output=None)


