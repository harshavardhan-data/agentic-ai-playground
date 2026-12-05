import os
import pandas as pd
from contextlib import contextmanager
from typing import Any, Generator
from sqlalchemy import create_engine, select, delete
from sqlalchemy.orm import sessionmaker
from core.memory import BaseSessionStore, MemoryTurn, SessionState
from models.db_models import Base, DBSessionModel, DBTurnModel
from core.logger import get_logger

logger = get_logger(__name__)


class PostgresSessionStore(BaseSessionStore):                         
    def __init__(self, db_url, max_turns: int = 5, storage_dir: str = "./storage"):
        self.engine = create_engine(db_url, pool_pre_ping=True)       
        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        self.max_turns = max_turns
        self.csv_dir = os.path.join(storage_dir, "csvs")
        os.makedirs(self.csv_dir, exist_ok=True)

    @contextmanager
    def _get_db(self) -> Generator:
        db = self.SessionLocal()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise                                                       
        finally:
            db.close()

    def get_session(self, session_id: str) -> SessionState:
        with self._get_db() as db:
            db_session = db.query(DBSessionModel).filter(DBSessionModel.session_id == session_id).first()
            if not db_session:
                db_session = DBSessionModel(session_id=session_id, sandbox_state={})
                db.add(db_session); db.commit(); db.refresh(db_session)

            turns = (db.query(DBTurnModel)                             
                       .filter(DBTurnModel.session_id == session_id)
                       .order_by(DBTurnModel.id.desc())
                       .limit(self.max_turns).all())[::-1]
            history = [MemoryTurn(user_query=t.user_query, successful_code=t.successful_code,
                                  execution_output=t.execution_output, summary=t.summary) for t in turns]

            sandbox_state = dict(db_session.sandbox_state or {})
            if "csv_path" in sandbox_state and os.path.exists(sandbox_state["csv_path"]):
                sandbox_state["df"] = pd.read_csv(sandbox_state["csv_path"])
            return SessionState(session_id=session_id, history=history, sandbox_state=sandbox_state)

    def update_sandbox_state(self, session_id: str, key: str, value: Any) -> None:
        with self._get_db() as db:
            db_session = db.query(DBSessionModel).filter(DBSessionModel.session_id == session_id).first()
            if not db_session:
                db_session = DBSessionModel(session_id=session_id, sandbox_state={}); db.add(db_session)
            current = dict(db_session.sandbox_state or {})
            if key == "df" and isinstance(value, pd.DataFrame):
                path = os.path.join(self.csv_dir, f"{session_id}.csv")
                value.to_csv(path, index=False)
                current["csv_path"] = path
            else:
                current[key] = value
            db_session.sandbox_state = current

    def add_turn(self, session: SessionState, turn: MemoryTurn) -> None:
        session.history.append(turn)
        if len(session.history) > self.max_turns:
            session.history.pop(0)
        with self._get_db() as db:                                       
            db.add(DBTurnModel(session_id=session.session_id, user_query=turn.user_query,
                               successful_code=turn.successful_code,
                               execution_output=turn.execution_output, summary=turn.summary))
            db.flush()
            subq = (select(DBTurnModel.id)
                      .where(DBTurnModel.session_id == session.session_id)
                      .order_by(DBTurnModel.id.desc())
                      .offset(self.max_turns))
            db.execute(delete(DBTurnModel).where(DBTurnModel.id.in_(subq)))

    def clear_history(self, session_id: str) -> None:                    
        with self._get_db() as db:
            db.execute(delete(DBTurnModel).where(DBTurnModel.session_id == session_id))