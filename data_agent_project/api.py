import os
import uuid
import dataclasses
import pandas as pd
from io import StringIO
from typing import Optional
from fastapi import FastAPI, UploadFile, File, HTTPException
from pydantic import BaseModel
from core.client import gemini_client
from core.context import ContextBuilder
from agents.master_agent import MasterAgent
from core.postgres_memory import PostgresSessionStore
from tools.registry import registry
from tools.db_introspector import format_schema, get_database_context, introspect_schema
app = FastAPI(title="Data Analyst Agent API")
import tools.load_tools


ALLOWED_DBS = {"demo": os.environ["DEMO_PG_DSN"]}
memory_store = PostgresSessionStore(db_url=os.environ["PG_DSN"])
master = MasterAgent(client=gemini_client, registry=registry)


class QueryRequest(BaseModel):
    session_id: str
    user_query: str

class QueryResponse(BaseModel):
    result: Optional[str]
    success: bool
    reason: Optional[str] = None                                    

class SessionResponse(BaseModel):
    session_id: str

class DatabaseUploadRequest(BaseModel):
    db_name: str                                                   


@app.post("/sessions", response_model=SessionResponse)
def create_session():
    sid = str(uuid.uuid4())
    memory_store.get_session(sid)
    return SessionResponse(session_id=sid)


@app.post("/sessions/{session_id}/upload")
async def upload_csv(session_id: str, file: UploadFile = File(...)):
    raw = await file.read()
    try:
        df = pd.read_csv(StringIO(raw.decode("utf-8")))
    except Exception as e:
        raise HTTPException(400, f"Could not parse CSV: {e}")

    memory_store.update_sandbox_state(session_id, "df", df)
    memory_store.clear_history(session_id)                          
    return {"status": "ok", "rows": len(df), "columns": list(df.columns)}


@app.post("/sessions/{session_id}/upload-db")
def upload_db(session_id: str, request: DatabaseUploadRequest):
    if request.db_name not in ALLOWED_DBS:
        raise HTTPException(400, f"Unknown db_name. Allowed: {list(ALLOWED_DBS)}")
    dsn = ALLOWED_DBS[request.db_name]
    try:
        schema_text = format_schema(introspect_schema(dsn))
        ctx_dict = dataclasses.asdict(get_database_context(dsn))
    except Exception as e:
        raise HTTPException(400, f"DB introspection failed: {e}")
    memory_store.update_sandbox_state(session_id, "db_ref", dsn)
    memory_store.update_sandbox_state(session_id, "db_schema_text", schema_text)
    memory_store.update_sandbox_state(session_id, "db_context_dict", ctx_dict)
    return {"status": "ok", "db_name": request.db_name}


@app.post("/query", response_model=QueryResponse)
def query(request: QueryRequest):
    session = memory_store.get_session(request.session_id)
    ctx = ContextBuilder.build(user_query=request.user_query, session=session, registry=registry)
    try:
        result = master.run(context=ctx, session=session, memory=memory_store)
    except RuntimeError as e:
        return QueryResponse(result=None, success=False, reason=str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not result:
        return QueryResponse(result=None, success=False, reason="agent returned empty output")
    return QueryResponse(result=result, success=True)